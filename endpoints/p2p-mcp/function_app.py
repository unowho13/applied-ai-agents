"""Azure Functions entry point (Python, Flex Consumption) for the procure-to-pay MCP server.

Routes:
  POST /mcp     MCP Streamable HTTP (stateless, JSON responses). Needs a user's Entra token for this tools app.
  GET  /mcp     405 (no server-sent event stream: the server never pushes messages)
  GET  /health  200 "ok" (no data, no auth) for uptime checks

Guardrails, same as the Azure bot: kill switch (P2P_ENABLED=false), 90-day dead-man switch (LAST_CHECKIN, written by
every deploy) and a per-person daily cap on tool calls. There is no model cost here: the calling platform runs the
model (Copilot Studio bills it there).
"""
import json
import logging
import os
import sys
from datetime import date

import azure.functions as func

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import auth  # noqa: E402
import docs  # noqa: E402  (copied from endpoints/p2p-bot at deploy; see README)
import limits  # noqa: E402
import mcp_server  # noqa: E402
import sqlaccess  # noqa: E402

log = logging.getLogger("p2p-mcp")
env = os.environ
AS_OF = date.fromisoformat(env.get("DATA_AS_OF", "2026-11-30"))  # the demo data's "today"
APP_ID_URI = env.get("TOOLS_APP_ID_URI", f"api://{env.get('TOOLS_APP_CLIENT_ID', '')}")

MESSAGES = {
    "disabled": "The procurement tools are switched off right now. Please try again later.",
    "deadman": "The procurement tools are paused because they haven't been maintained recently. Ask the admin to redeploy.",
    "no_checkin": "The procurement tools aren't fully set up yet. Ask the admin to redeploy.",
    "user_cap": "You've reached today's limit for the procurement tools. It resets at midnight UTC.",
    "daily_cap": "The procurement tools have reached today's limit. It resets at midnight UTC.",
}

_cache = {}


def _obo():
    if "obo" not in _cache:
        _cache["obo"] = auth.Obo(env)
    return _cache["obo"]


def _limits():
    if "limits" not in _cache:
        from azure.identity import ManagedIdentityCredential
        cred = ManagedIdentityCredential(client_id=env["MI_CLIENT_ID"])
        store = limits.BlobCounters(env["USAGE_BLOB_ENDPOINT"], cred, container="p2p-mcp-usage")
        # No model cost here, so only the per-person cap applies (cost cap set out of reach).
        _cache["limits"] = limits.Limits(store, {"DAILY_CAP_USD": "1000000", "QUESTION_RESERVE_USD": "0",
                                                 "USER_DAILY_QUESTIONS": env.get("USER_DAILY_TOOL_CALLS", "200")})
    return _cache["limits"]


def _json(status, body, headers=None):
    if body is None:
        # A notification's 202 carries no body and no Content-Type. Copilot Studio's MCP client waited ~60 s after
        # a 202 sent as an empty application/json reply (App Insights, 2026-12-23), as if expecting a body to read.
        return func.HttpResponse(status_code=status, headers=headers or {})
    return func.HttpResponse(json.dumps(body), status_code=status, mimetype="application/json", headers=headers or {})


def session_factory(user_token, upn):
    """Everything a tool call needs, created lazily so tools/list never touches SQL or Graph."""
    def make():
        def allow():
            reason = limits.switch_state()
            if not reason:
                reason = _limits().check(upn)
            return MESSAGES[reason] if reason else None

        db = {"conn": None}

        def cursor():
            db["conn"] = sqlaccess.UserDb(_obo().token_for(user_token, auth.SQL_SCOPE))
            return db["conn"].cursor()

        def graph():
            return docs.Graph(env["SHAREPOINT_SITE"], _obo().token_for(user_token, auth.GRAPH_SCOPE))

        s = mcp_server.Session(cursor, graph, AS_OF, allow)
        s.close = lambda: db["conn"] and db["conn"].close()
        return s
    return make


app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)


@app.route(route="health", methods=["GET"])
def health(req: func.HttpRequest) -> func.HttpResponse:
    return func.HttpResponse("ok", status_code=200)


@app.route(route="mcp", methods=["GET", "POST", "DELETE"])
def mcp(req: func.HttpRequest) -> func.HttpResponse:
    if req.method != "POST":
        return func.HttpResponse(status_code=405, headers={"Allow": "POST"})
    try:
        claims = auth.validate(req.headers.get("Authorization"), env["TENANT_ID"], env["TOOLS_APP_CLIENT_ID"], APP_ID_URI)
    except auth.AuthError as e:
        log.warning("mcp auth refused: %s", e)
        return _json(401, {"error": "unauthorized"}, {"WWW-Authenticate": 'Bearer error="invalid_token"'})
    user_token = req.headers["Authorization"].split(" ", 1)[1].strip()
    upn = claims.get("upn") or claims.get("preferred_username") or claims["oid"]
    sessions = []
    factory = session_factory(user_token, upn)

    def tracked():
        s = factory()
        sessions.append(s)
        return s
    try:
        status, body = mcp_server.handle(req.get_body(), tracked)
    finally:
        for s in sessions:
            try:
                s.close()
            except Exception:
                pass
    return _json(status, body)
