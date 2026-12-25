"""AWS Lambda entry point for Site Q&A (AWS), behind a Lambda function URL.

The checks and their order (origin, kill switch, spending caps, Turnstile, limits, output guard) are the site
assistant's own code, endpoints/chat/chat_core.py, copied in at build time. This file only wires in AWS:
DynamoDB counters, the Turnstile secret from Parameter Store, and Bedrock.
Logs status codes, cost and timing only, never what a visitor typed.
"""
import base64
import json
import logging
import os
import time
import urllib.parse
import urllib.request
from decimal import Decimal

import chat_core
import output_guard
import rag
import scenario

HERE = os.path.dirname(os.path.abspath(__file__))
log = logging.getLogger()
log.setLevel(logging.INFO)
_cache = {}
REQUIRED = ("AGENT_NAME", "KNOWLEDGE_BASE_ID", "TABLE_NAME", "TURNSTILE_PARAM", "MODEL", "GUARDRAIL_ID",
            "GUARDRAIL_VERSION", "DAILY_CAP_USD", "MONTHLY_CAP_USD", "PRICE_IN", "PRICE_OUT", "ALLOWED_ORIGINS")


def _once(key, make):
    if key not in _cache:
        _cache[key] = make()
    return _cache[key]


def _client(name, read_timeout=25):
    def make():
        import boto3
        from botocore.config import Config
        return boto3.client(name, config=Config(connect_timeout=5, read_timeout=read_timeout,
                                                retries={"max_attempts": 2, "mode": "standard"}))
    return _once(f"client-{name}", make)


def _read(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


class DynamoStore:
    """Counters in one DynamoDB table. ADD is atomic, so parallel requests can't overwrite each other's count."""
    KEEP_DAYS = {"limits": 2, "spend": 62}

    def __init__(self, client, table, now=time.time):
        self.client, self.table, self.now = client, table, now

    @staticmethod
    def _key(table, pk, rk):
        return {"pk": {"S": f"{table}#{pk}"}, "sk": {"S": rk}}

    def get(self, table, pk, rk):
        item = self.client.get_item(TableName=self.table, Key=self._key(table, pk, rk), ConsistentRead=True).get("Item")
        return float(item["value"]["N"]) if item else 0.0

    def add(self, table, pk, rk, amount):
        expires = int(self.now()) + self.KEEP_DAYS[table] * 86400
        r = self.client.update_item(
            TableName=self.table, Key=self._key(table, pk, rk), UpdateExpression="ADD #v :a SET #e = :e",
            ExpressionAttributeNames={"#v": "value", "#e": "expires"},
            ExpressionAttributeValues={":a": {"N": format(Decimal(repr(float(amount))), "f")}, ":e": {"N": str(expires)}},
            ReturnValues="UPDATED_NEW")
        return float(r["Attributes"]["value"]["N"])


def _secret():
    return _once("secret", lambda: _client("ssm").get_parameter(
        Name=os.environ["TURNSTILE_PARAM"], WithDecryption=True)["Parameter"]["Value"])


def turnstile(token, ip):
    try:
        data = urllib.parse.urlencode({"secret": _secret(), "response": token, "remoteip": ip or ""}).encode()
        with urllib.request.urlopen("https://challenges.cloudflare.com/turnstile/v0/siteverify", data, timeout=5) as r:
            res = json.loads(r.read())
        if not res.get("success"):
            log.warning("turnstile failed: %s", ",".join(res.get("error-codes", [])))
        return bool(res.get("success"))
    except Exception as ex:  # noqa: BLE001
        log.warning("turnstile check error: %s", type(ex).__name__)
        return False  # fail closed


def _site_qa():
    def make():
        env = os.environ
        return rag.SiteQA(
            _client("bedrock-runtime", 45), _client("bedrock-agent-runtime"), kb_id=env["KNOWLEDGE_BASE_ID"],
            model=json.loads(env["MODEL"]), template=_read("instructions.md"), pages=_read("pages.md"),
            schema=json.loads(_read("schema.json")), results=int(env.get("SEARCH_RESULTS", "8")),
            max_tokens=int(env.get("MAX_OUTPUT_TOKENS", "500")),
            guardrail={"id": env["GUARDRAIL_ID"], "version": env["GUARDRAIL_VERSION"]},
            guardrail_usd_per_unit=float(env.get("GUARDRAIL_USD_PER_UNIT", "0")))
    return _once("qa", make)


def agent(message):
    try:
        return _site_qa().ask(message)
    except rag.Blocked as b:
        raise chat_core.GuardrailBlock(b.usage) from None
    except Exception as ex:
        log.error("agent error: %s", type(ex).__name__)  # the type only: an AWS message could quote the request
        raise


def _guard():
    hosts = [h.strip() for h in os.environ.get("ALLOWED_LINK_HOSTS", "applied-ai-center.com").split(",")]
    return _once("guard", lambda: output_guard.OutputGuard(_read("instructions.md"), link_hosts=hosts)).apply


def health(env, probes):
    """Can this endpoint answer? No model call and no cost. Names and pass/fail only, never values."""
    missing = [k for k in REQUIRED if not env.get(k)]
    checks = {"settings": not missing}
    for name, probe in probes.items():
        try:
            if not missing:
                probe()
            checks[name] = not missing
        except Exception as ex:  # noqa: BLE001 - any failure means "can't answer"
            log.warning("health check %s failed: %s", name, type(ex).__name__)
            checks[name] = False
    enabled = env.get("AGENTS_ENABLED", "true").lower() == "true"
    status = "fail" if not all(checks.values()) else ("ok" if enabled else "paused")
    return {"status": status, "env": env.get("AGENTS_ENV", ""), "checks": checks, "missing": missing}


def _health():
    hit = _cache.get("health")
    if not hit or time.time() - hit[0] > 60:  # at most one real check a minute per instance
        hit = (time.time(), health(os.environ, {
            "secret": _secret,
            "table": lambda: DynamoStore(_client("dynamodb"), os.environ["TABLE_NAME"]).get("spend", "health", "probe"),
            "search": lambda: _client("bedrock-agent").get_knowledge_base(
                knowledgeBaseId=os.environ["KNOWLEDGE_BASE_ID"])}))
        _cache["health"] = hit
    return hit[1]


def _response(status, body):
    return {"statusCode": status, "body": json.dumps(body), "headers": {
        "Content-Type": "application/json", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}}


def lambda_handler(event, _context):
    t0 = time.perf_counter()
    http = event["requestContext"]["http"]
    route = (http["method"], event.get("rawPath", "").rstrip("/"))
    if route == ("GET", "/api/health"):
        body = _health()
        return _response(503 if body["status"] == "fail" else 200, body)
    if route != ("POST", "/api/chat"):
        return _response(404, {"error": "not_found"})
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    raw = event.get("body") or ""
    try:
        body = base64.b64decode(raw) if event.get("isBase64Encoded") else raw.encode()
    except ValueError:
        body = b""
    if not chat_core.origin_allowed(headers.get("origin"), [o.strip() for o in os.environ["ALLOWED_ORIGINS"].split(",")]):
        return _response(403, {"error": "origin"})  # before the secret or the table is touched
    cfg = chat_core.Config(dict(os.environ, TURNSTILE_SECRET=_secret()))
    known = _once("known", lambda: tuple(scenario.known_dollars(_read("knowledge.md"))))
    store = _once("store", lambda: DynamoStore(_client("dynamodb"), os.environ["TABLE_NAME"]))
    status, reply = chat_core.handle(
        cfg, {"content_type": headers.get("content-type"), "body": body, "origin": headers.get("origin"),
              "ip": http.get("sourceIp")},  # set by AWS from the connection, not a header a visitor can fake
        store, turnstile, agent, _guard(), known_dollars=known)
    code, blocked, metrics = reply.pop("_code", ""), reply.pop("_blocked", False), reply.pop("_metrics", {})
    # One line per question for the usage report. No question text, no answer text, no IP.
    log.info("chat_metrics %s", json.dumps({"agent": cfg.agent, "env": cfg.env_name, "status": status, "code": code,
                                             "ms": int((time.perf_counter() - t0) * 1000), "guard": blocked, **metrics}))
    return _response(status, reply)
