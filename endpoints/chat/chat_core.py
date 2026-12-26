"""Chat endpoint logic, kept free of Azure imports so it can be unit tested.

Order of checks for every request (cheapest first, so abuse costs nothing):
  1. Input boundary: JSON only, small body, known fields, short text question, no files.
  2. Origin allowlist.
  3. Kill switch, dead-man switch (no check-in for N days), daily cap per agent, monthly cap for all agents.
  4. Turnstile (invisible bot check).
  5. Per-chat and per-IP limits.
  6. Ask the agent; on a platform guardrail block, return a polite refusal.
  7. Output guard: drop replies that quote the instructions, strip off-site links.
  8. Record the real cost against the daily and monthly counters.
Nothing the visitor typed or sent is logged (scenario context included).
"""
import datetime as dt
import hashlib
import json
import os
import logging
import re

import scenario

# Display names for platform/model ids, written from the site's pricing.json at deploy (never from visitors).
NAMES = scenario.names_from_file(os.path.join(os.path.dirname(os.path.abspath(__file__)), "names.json"))

FIELDS = {"question", "chatId", "turnstileToken", "context"}
CHAT_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")

POLITE = {"answer": "I can only help with questions about this site and its calculators.",
          "category": "out_of_scope", "confidence": "high", "needs_human": False, "links": []}
PAUSED = {"answer": "The site assistant is paused right now. The calculators and FAQs on each page still work.",
          "category": "site", "confidence": "high", "needs_human": False, "links": []}


class Reject(Exception):
    def __init__(self, status, code, reply=None):
        super().__init__(code)
        self.status, self.code, self.reply = status, code, reply


def parse_request(content_type, body, max_bytes, max_chars):
    """Input boundary. Returns (question, chat_id, token, context). Any file, form or unknown field is refused.
    context is optional (v2 scenario mode): whitelisted calculator numbers only, validated by scenario.py."""
    if (content_type or "").split(";")[0].strip().lower() != "application/json":
        raise Reject(415, "json_only")
    if len(body) > max_bytes:
        raise Reject(413, "too_large")
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise Reject(400, "bad_json")
    if not isinstance(data, dict) or set(data) - FIELDS:
        raise Reject(400, "unknown_fields")
    q, chat, token = data.get("question"), data.get("chatId"), data.get("turnstileToken")
    if not isinstance(q, str) or not q.strip():
        raise Reject(400, "no_question")
    if len(q) > max_chars:
        raise Reject(400, "question_too_long")
    if not isinstance(chat, str) or not CHAT_ID.match(chat):
        raise Reject(400, "bad_chat_id")
    if not isinstance(token, str) or not token:
        raise Reject(400, "no_token")
    ctx = None
    if data.get("context") is not None:
        try:
            ctx = scenario.validate(data["context"], NAMES)
        except scenario.BadContext:
            raise Reject(400, "bad_context")
    return q.strip(), chat, token, ctx


def origin_allowed(origin, patterns):
    """Patterns are exact origins, or contain one '*' standing for a single DNS label (preview sites)."""
    for p in patterns:
        if "*" in p:
            rx = "^" + re.escape(p).replace(r"\*", r"[a-z0-9-]+") + "$"
            if origin and re.match(rx, origin.lower()):
                return True
        elif origin and origin.lower() == p.lower():
            return True
    return False


def ip_key(ip, salt, day):
    return hashlib.sha256(f"{salt}|{ip}|{day}".encode()).hexdigest()[:32]


def cost_usd(usage, price):
    cached = usage.get("cached_input_tokens", 0)
    fresh = usage.get("input_tokens", 0) - cached
    return (fresh * price["pin"] + cached * price["pin"] * price.get("cacheFactor", 1)
            + usage.get("output_tokens", 0) * price["pout"]) / 1e6 + usage.get("extra_usd", 0)


class Config:
    def __init__(self, env):
        self.agent = env["AGENT_NAME"]
        self.env_name = env.get("AGENTS_ENV", "dev")
        self.enabled = env.get("AGENTS_ENABLED", "true").lower() == "true"
        self.origins = [o.strip() for o in env.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]
        self.daily_cap = float(env["DAILY_CAP_USD"])
        self.monthly_cap = float(env["MONTHLY_CAP_USD"])
        self.dead_man_days = int(env.get("DEAD_MAN_DAYS", "90"))
        self.last_checkin = env.get("LAST_CHECKIN", "")
        self.per_chat = int(env.get("QUESTIONS_PER_CHAT", "10"))
        self.per_ip = int(env.get("QUESTIONS_PER_IP_PER_DAY", "30"))
        self.max_chars = int(env.get("MAX_QUESTION_CHARS", "500"))
        self.max_bytes = int(env.get("MAX_BODY_BYTES", "4096"))
        self.price = {"pin": float(env["PRICE_IN"]), "pout": float(env["PRICE_OUT"]),
                      "cacheFactor": float(env.get("PRICE_CACHE_FACTOR", "1"))}
        self.salt = hashlib.sha256(("ip-salt|" + env.get("TURNSTILE_SECRET", "")).encode()).hexdigest()


def dead_man_tripped(last_checkin, days, now):
    """True when there has been no check-in for `days` days, or no check-in date at all (fail closed)."""
    try:
        last = dt.date.fromisoformat(last_checkin[:10])
    except ValueError:
        return True
    return (now.date() - last).days > days


def handle(cfg, req, store, turnstile, agent, guard, now=None, known_dollars=()):
    """req: dict with content_type, body (bytes), origin, ip. Returns (status, reply dict).
    store: get(table, pk, rk)->float, add(table, pk, rk, amount)->float. turnstile(token, ip)->bool.
    agent(question)->(raw_reply, usage) and may raise; guard(raw)->raw.
    known_dollars: dollar figures from the knowledge pack (model prices), which scenario answers may also quote."""
    now = now or dt.datetime.now(dt.timezone.utc)
    day, month = now.strftime("%Y-%m-%d"), now.strftime("%Y-%m")
    try:
        if not origin_allowed(req.get("origin"), cfg.origins):
            raise Reject(403, "origin")
        q, chat, token, ctx = parse_request(req.get("content_type"), req.get("body", b""), cfg.max_bytes, cfg.max_chars)
        if not cfg.enabled:
            raise Reject(503, "kill_switch", PAUSED)
        if dead_man_tripped(cfg.last_checkin, cfg.dead_man_days, now):
            raise Reject(503, "dead_man", PAUSED)
        if store.get("spend", f"agent-{cfg.agent}", f"day-{day}") >= cfg.daily_cap:
            raise Reject(503, "daily_cap", PAUSED)
        if store.get("spend", f"all-{cfg.env_name}", f"month-{month}") >= cfg.monthly_cap:
            raise Reject(503, "monthly_cap", PAUSED)
        if not turnstile(token, req.get("ip")):
            raise Reject(403, "turnstile")
        if store.add("limits", "chat", chat, 1) > cfg.per_chat:
            raise Reject(429, "chat_limit")
        if store.add("limits", f"ip-{day}", ip_key(req.get("ip") or "", cfg.salt, day), 1) > cfg.per_ip:
            raise Reject(429, "ip_limit")
    except Reject as r:
        return r.status, dict(r.reply or {"error": r.code}, _code=r.code)
    try:
        raw, usage = agent(scenario.message(q, ctx))
    except GuardrailBlock as b:
        # On AWS the guardrail check itself is billed, so blocked messages count against the caps too.
        spent = cost_usd(b.usage, cfg.price) if b.usage else 0
        if spent:
            store.add("spend", f"agent-{cfg.agent}", f"day-{day}", spent)
            store.add("spend", f"all-{cfg.env_name}", f"month-{month}", spent)
        return 200, dict(POLITE, _code="guardrail")
    except Exception:
        return 502, {"error": "agent_unavailable", "_code": "agent_error"}
    spent = cost_usd(usage, cfg.price)
    store.add("spend", f"agent-{cfg.agent}", f"day-{day}", spent)
    store.add("spend", f"all-{cfg.env_name}", f"month-{month}", spent)
    # Per-question numbers for the usage log. Never the question or answer text.
    metrics = {"in": usage.get("input_tokens", 0), "cached": usage.get("cached_input_tokens", 0),
               "out": usage.get("output_tokens", 0), "usd": round(spent, 6)}
    if usage.get("search"):
        metrics["search"] = usage["search"]  # "both" or "keywords": how the passages were found
    try:
        reply = json.loads(guard(raw))
    except ValueError:
        return 200, dict(POLITE, _code="unparseable", _metrics=metrics)
    metrics |= {"category": reply.get("category"), "needs_human": bool(reply.get("needs_human"))}
    if isinstance(reply.get("answer"), str):
        reply["answer"] = scenario.tidy(reply["answer"])
    if not reply.get("_blockedByOutputGuard"):
        reply = scenario.handoff(q, reply)
    if ctx:
        # Scenario mode: log only which calculator it came from (never the numbers), and flag any dollar
        # figure the agent stated that the calculator did not give it.
        metrics["ctx"] = ctx["page"]
        odd = scenario.unverified(reply.get("answer", ""), ctx, known_dollars)
        if odd:
            metrics["unverified"] = len(odd)
            reply["answer"] = reply.get("answer", "").rstrip() + " " + scenario.NOTE
    return 200, {k: reply[k] for k in ("answer", "category", "confidence", "needs_human", "links") if k in reply} | {
        "_code": "ok", "_blocked": bool(reply.get("_blockedByOutputGuard")), "_metrics": metrics}


class GuardrailBlock(Exception):
    """Raised by the agent call when the platform's content filter rejects the message. usage: what it cost, if any."""
    def __init__(self, usage=None):
        super().__init__("guardrail")
        self.usage = usage


class MemoryStore:
    """Counters in memory, for tests and local runs."""
    def __init__(self):
        self.d = {}

    def get(self, table, pk, rk):
        return self.d.get((table, pk, rk), 0.0)

    def add(self, table, pk, rk, amount):
        self.d[(table, pk, rk)] = self.get(table, pk, rk) + amount
        return self.d[(table, pk, rk)]


REQUIRED_SETTINGS = ("AGENT_NAME", "PROJECT_ENDPOINT", "TABLE_ENDPOINT", "DAILY_CAP_USD", "MONTHLY_CAP_USD",
                     "PRICE_IN", "PRICE_OUT", "ALLOWED_ORIGINS", "TURNSTILE_SECRET")


def health_checks(env, table_probe, agent_probe, search_probe=lambda: "off"):
    """Is this endpoint able to answer? Settings present, Key Vault secret resolved, storage and the agent
    reachable. Makes no model call and needs no Turnstile, so it costs nothing to run after every deploy and
    on a schedule. Reports check names and pass/fail only, never values.
    Found 2026-12-13: an infra apply wiped the app settings and prod failed every question until a redeploy."""
    checks = {}
    missing = [k for k in REQUIRED_SETTINGS if not env.get(k)]
    checks["settings"] = not missing
    secret = env.get("TURNSTILE_SECRET", "")
    checks["key_vault_secret"] = bool(secret) and not secret.startswith("@Microsoft.KeyVault")
    for name, probe in (("storage", table_probe), ("agent", agent_probe), ("search", search_probe)):
        if missing:
            checks[name] = False
            continue
        try:
            r = probe()
            checks[name] = True if r is None else r
        except Exception as e:  # noqa: BLE001 - any failure means "can't answer"
            logging.warning("health check %s failed: %s", name, type(e).__name__)
            checks[name] = False
    ok = all(v is not False for v in checks.values())
    enabled = env.get("AGENTS_ENABLED", "true").lower() == "true"
    status = "fail" if not ok else ("paused" if not enabled else "ok")
    return {"status": status, "env": env.get("AGENTS_ENV", ""), "checks": checks,
            "missing": missing}
