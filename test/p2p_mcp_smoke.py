"""Startup smoke test for the P2P MCP server, run by the deploy workflow BEFORE anything is deployed.
Imports the real function app with its real dependencies and dummy settings, then checks: health answers 200,
GET /mcp answers 405, POST /mcp without a token answers 401, and (token check stubbed) tools/list returns the
14 tools without opening any data connection.
Usage: python3 test/p2p_mcp_smoke.py   (needs endpoints/p2p-mcp/requirements.txt installed; the deploy
workflow copies the shared modules next to the server first, locally they are found in endpoints/p2p-bot)"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "endpoints", "p2p-bot"))
sys.path.insert(0, os.path.join(ROOT, "endpoints", "p2p-mcp"))
T = "00000000-0000-0000-0000-000000000001"
os.environ.update({"TENANT_ID": T, "TOOLS_APP_CLIENT_ID": T, "MI_CLIENT_ID": T, "SQL_SERVER": "localhost",
                   "SQL_DATABASE": "smoke", "USAGE_BLOB_ENDPOINT": "https://example.invalid", "LAST_CHECKIN": "2026-12-21",
                   "SHAREPOINT_SITE": "example.sharepoint.com:/sites/smoke"})

import azure.functions as func  # noqa: E402
import function_app as fa  # noqa: E402  the real entry point


def req(method, url, body=b"", headers=None):
    return func.HttpRequest(method=method, url=url, body=body, headers=headers or {})


def main():
    r = fa.health(req("GET", "/health"))
    assert r.status_code == 200, r.status_code
    assert fa.mcp(req("GET", "/mcp")).status_code == 405
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()
    r = fa.mcp(req("POST", "/mcp", body))
    assert r.status_code == 401, r.status_code
    fa.auth.validate = lambda *a, **k: {"oid": "smoke", "upn": "smoke@example"}
    r = fa.mcp(req("POST", "/mcp", body, {"Authorization": "Bearer x"}))
    tools = json.loads(r.get_body())["result"]["tools"]
    assert r.status_code == 200 and len(tools) == 14, (r.status_code, len(tools))
    print(f"MCP smoke test passed: health 200, GET 405, no token 401, tools/list {len(tools)} tools.")


if __name__ == "__main__":
    main()
