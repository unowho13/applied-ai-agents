"""Azure Functions entry point for the agents chat endpoint (Python, Flex Consumption).

All decisions live in chat_core.py (unit tested). This file only wires in Azure:
Table storage counters, Cloudflare Turnstile, the Foundry agent and the output guard.
Signs in with the Function app's managed identity: no keys or connection strings.
Logs status codes, cost and timing only, never what a visitor typed.
"""
import json
import logging
import os
import sys
import time
import urllib.parse
import urllib.request

import azure.functions as func

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "scripts"))  # local runs; the deploy copies output_guard.py in
import chat_core  # noqa: E402
import output_guard  # noqa: E402
import site_search  # noqa: E402

app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)
_cache = {}


def _credential():
    if "cred" not in _cache:
        from azure.identity import DefaultAzureCredential
        _cache["cred"] = DefaultAzureCredential()
    return _cache["cred"]


class TableStore:
    """Counters in Azure Table storage with optimistic concurrency (ETag), so parallel requests can't
    both slip under a cap. Tables 'spend' and 'limits' are created on first use."""
    def __init__(self, endpoint):
        from azure.data.tables import TableServiceClient
        self.svc = TableServiceClient(endpoint=endpoint, credential=_credential())
        self.tables = {}

    def _t(self, name):
        if name not in self.tables:
            self.tables[name] = self.svc.create_table_if_not_exists(name)
        return self.tables[name]

    def get(self, table, pk, rk):
        from azure.core.exceptions import ResourceNotFoundError
        try:
            return float(self._t(table).get_entity(pk, rk)["value"])
        except ResourceNotFoundError:
            return 0.0

    def add(self, table, pk, rk, amount):
        from azure.core import MatchConditions
        from azure.core.exceptions import ResourceExistsError, ResourceModifiedError, ResourceNotFoundError
        from azure.data.tables import UpdateMode
        t = self._t(table)
        for _ in range(8):
            try:
                e = t.get_entity(pk, rk)
            except ResourceNotFoundError:
                try:
                    t.create_entity({"PartitionKey": pk, "RowKey": rk, "value": float(amount)})
                    return float(amount)
                except ResourceExistsError:
                    continue
            new = float(e["value"]) + amount
            e["value"] = new
            try:
                t.update_entity(e, mode=UpdateMode.REPLACE, etag=e.metadata["etag"],
                                match_condition=MatchConditions.IfNotModified)
                return new
            except ResourceModifiedError:
                continue
        raise RuntimeError("counter busy")


def turnstile(token, ip):
    data = urllib.parse.urlencode({"secret": os.environ["TURNSTILE_SECRET"], "response": token,
                                   "remoteip": ip or ""}).encode()
    try:
        with urllib.request.urlopen("https://challenges.cloudflare.com/turnstile/v0/siteverify", data, timeout=5) as r:
            res = json.loads(r.read())
        if not res.get("success"):
            # Cloudflare's error codes only (e.g. invalid-input-secret, timeout-or-duplicate); no token, no IP.
            logging.warning("turnstile failed: %s token=%s", ",".join(res.get("error-codes", [])), "present" if token else "empty")
        return bool(res.get("success"))
    except Exception as ex:
        logging.warning("turnstile check error: %s", type(ex).__name__)
        return False  # fail closed


def _search():
    """(index, embed, results) when this deploy searches the site, or None when the agent holds the whole pack.
    The deploy ships index.json only in search mode; SEARCH_REQUIRED makes a missing file an error, not a quiet switch."""
    if "search" not in _cache:
        path = os.path.join(HERE, "index.json")
        if not os.path.exists(path):
            if os.environ.get("SEARCH_REQUIRED") == "true":
                raise RuntimeError("search is on but index.json is missing")
            _cache["search"] = None
        else:
            index = site_search.Index.load(path)
            embed = None
            if index.vectors:
                many = site_search.embedder(os.environ["PROJECT_ENDPOINT"], os.environ["EMBEDDING_MODEL"], index.dimensions,
                                            _credential(), timeout=4, retries=1)
                embed = lambda text: many([text])[0]  # noqa: E731
            _cache["search"] = (index, embed, int(os.environ.get("SEARCH_RESULTS", "12")))
    return _cache["search"]


def agent(question):
    if "client" not in _cache:
        from azure.ai.projects import AIProjectClient
        project = AIProjectClient(endpoint=os.environ["PROJECT_ENDPOINT"], credential=_credential())
        _cache["client"] = project.get_openai_client(agent_name=os.environ["AGENT_NAME"]).with_options(max_retries=2)
    found, how = _search(), ""
    if found:
        index, embed, results = found
        passages, how = index.find(question, results, embed)
        if how == "keywords" and embed:
            logging.warning("search fell back to keywords only: the embedding model did not answer")
        question = site_search.model_input(question, passages, _template())
    try:
        # store=False: Foundry keeps no copy of the question, context or answer (nothing visitors send is stored).
        r = _cache["client"].responses.create(input=question, store=False,
                                              max_output_tokens=int(os.environ.get("MAX_OUTPUT_TOKENS", "400")))
    except Exception as e:
        if getattr(e, "status_code", None) == 400 and any(w in str(e).lower() for w in ("content_filter", "content management", "jailbreak", "filtered")):
            raise chat_core.GuardrailBlock() from None
        raise
    u = r.usage
    cached = getattr(getattr(u, "input_tokens_details", None), "cached_tokens", 0) or 0
    return r.output_text or "", {"input_tokens": u.input_tokens, "cached_input_tokens": cached,
                                 "output_tokens": u.output_tokens, "search": how}


def _template():
    if "template" not in _cache:
        with open(os.path.join(HERE, "instructions.md"), encoding="utf-8") as f:
            _cache["template"] = f.read()
    return _cache["template"]


def _guard():
    if "guard" not in _cache:
        tpl = _template()
        hosts = [h.strip() for h in os.environ.get("ALLOWED_LINK_HOSTS", "applied-ai-center.com").split(",")]
        _cache["guard"] = output_guard.OutputGuard(tpl, link_hosts=hosts, pages=output_guard.known_pages(_pack()))
    return _cache["guard"].apply


def _pack():
    """The full knowledge pack, shipped in both modes: what the reply's prices and links are checked against."""
    if "pack" not in _cache:
        path = os.path.join(HERE, "knowledge.md")
        text = ""
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                text = f.read()
        _cache["pack"] = text
    return _cache["pack"]


def _known_dollars():
    """Dollar figures in the built instructions (model prices in the knowledge pack): a scenario answer may quote them."""
    if "known" not in _cache:
        import scenario
        _cache["known"] = tuple(scenario.known_dollars(_pack()))
    return _cache["known"]


def _client_ip(req):
    fwd = req.headers.get("x-forwarded-for", "") or req.headers.get("x-client-ip", "")
    ip = fwd.split(",")[0].strip()
    return ip.rsplit(":", 1)[0] if ip.count(":") == 1 else ip  # drop the port from IPv4:port, keep IPv6


@app.route(route="chat", methods=["POST"])
def chat(req: func.HttpRequest) -> func.HttpResponse:
    t0 = time.perf_counter()
    if "store" not in _cache:
        _cache["store"] = TableStore(os.environ["TABLE_ENDPOINT"])
    cfg = chat_core.Config(os.environ)
    status, reply = chat_core.handle(
        cfg, {"content_type": req.headers.get("content-type"), "body": req.get_body() or b"",
              "origin": req.headers.get("origin"), "ip": _client_ip(req)},
        _cache["store"], turnstile, agent, _guard(), known_dollars=_known_dollars())
    code = reply.pop("_code", "")
    blocked = reply.pop("_blocked", False)
    metrics = reply.pop("_metrics", {})
    ms = int((time.perf_counter() - t0) * 1000)
    logging.info("chat status=%s code=%s outputGuard=%s ms=%d", status, code, blocked, ms)
    # One JSON line per question for the usage report (tokens, cost, topic). No question text, no IP.
    logging.info("chat_metrics %s", json.dumps({"agent": cfg.agent, "env": cfg.env_name, "status": status,
                                                 "code": code, "ms": ms, "guard": blocked, **metrics}))
    return func.HttpResponse(json.dumps(reply), status_code=status, mimetype="application/json",
                             headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


def _probe_table():
    if "store" not in _cache:
        _cache["store"] = TableStore(os.environ["TABLE_ENDPOINT"])
    _cache["store"].get("spend", "health", "probe")


def _probe_search():
    found = _search()
    return "off" if not found else bool(found[0].texts)


def _probe_agent():
    from azure.ai.projects import AIProjectClient
    project = AIProjectClient(endpoint=os.environ["PROJECT_ENDPOINT"], credential=_credential())
    get = getattr(project.agents, "get", None)
    if get is None:
        return "skipped"  # SDK without agents.get: don't block deploys on it
    get(agent_name=os.environ["AGENT_NAME"])


@app.route(route="health", methods=["GET"])
def health(req: func.HttpRequest) -> func.HttpResponse:
    now = time.time()
    hit = _cache.get("health")
    if not hit or now - hit[0] > 60:  # at most one real check a minute per instance
        hit = (now, chat_core.health_checks(os.environ, _probe_table, _probe_agent, _probe_search))
        _cache["health"] = hit
    body = hit[1]
    return func.HttpResponse(json.dumps(body), status_code=200 if body["status"] != "fail" else 503,
                             mimetype="application/json", headers={"Cache-Control": "no-store"})
