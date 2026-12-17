"""Startup smoke test for the P2P bot, run by the deploy workflow BEFORE anything is deployed.
Imports the real app with its real dependencies and dummy settings, then sends one unauthenticated request:
the app must start and answer 401 (not crash, not 404, not 500). This catches startup bugs such as a missing
setting, a bad route prefix or a broken import, which unit tests without the SDK installed can't see.
Usage: python3 test/p2p_bot_smoke.py   (needs endpoints/p2p-bot/requirements.txt installed)"""
import asyncio
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.join(os.path.dirname(HERE), "endpoints", "p2p-bot")
sys.path.insert(0, APP_DIR)
os.chdir(APP_DIR)
T = "00000000-0000-0000-0000-000000000001"
os.environ.update({
    "CONNECTIONS__SERVICE_CONNECTION__SETTINGS__AUTHTYPE": "UserManagedIdentity",
    "CONNECTIONS__SERVICE_CONNECTION__SETTINGS__CLIENTID": T, "CONNECTIONS__SERVICE_CONNECTION__SETTINGS__TENANTID": T,
    "CONNECTIONS__OBO__SETTINGS__AUTHTYPE": "FederatedCredentials", "CONNECTIONS__OBO__SETTINGS__CLIENTID": T,
    "CONNECTIONS__OBO__SETTINGS__TENANTID": T, "CONNECTIONS__OBO__SETTINGS__FEDERATEDCLIENTID": T,
    "CONNECTIONSMAP__0__SERVICEURL": "*", "CONNECTIONSMAP__0__CONNECTION": "SERVICE_CONNECTION",
    "AGENTAPPLICATION__USERAUTHORIZATION__HANDLERS__P2P__SETTINGS__AZUREBOTOAUTHCONNECTIONNAME": "p2p-sso",
    "AGENTAPPLICATION__USERAUTHORIZATION__HANDLERS__P2P__SETTINGS__OBOCONNECTIONNAME": "OBO",
    "SQL_SERVER": "localhost", "SQL_DATABASE": "smoke", "PROJECT_ENDPOINT": "https://example.invalid/api/projects/x",
    "USAGE_BLOB_ENDPOINT": "https://example.invalid", "LAST_CHECKIN": "2026-12-17",
    "SHAREPOINT_SITE": "example.sharepoint.com:/sites/smoke",
})

import function_app  # noqa: E402  the real entry point
import agent, bot, guard, tools  # noqa: E402,F401


async def call(path, body=b"{}"):
    sent = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(msg):
        sent.append(msg)
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "https",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
             "headers": [(b"content-type", b"application/json")], "server": ("smoke", 443), "client": ("127.0.0.1", 1)}
    await function_app.api(scope, receive, send)
    return next(m["status"] for m in sent if m["type"] == "http.response.start")


def main():
    status = asyncio.run(call("/api/messages"))
    assert status == 401, f"/api/messages without a token answered {status}, expected 401"
    host = json.load(open(os.path.join(APP_DIR, "host.json")))
    assert host["extensions"]["http"]["routePrefix"] == "", "host.json routePrefix must be empty"
    assert len(agent.all_tools()) == len(tools.SPECS) + 2
    import pypdf  # noqa: F401  needed to read contract and invoice PDFs
    bot._guard()  # instructions load and the guard builds
    print("smoke ok: app starts, /api/messages answers 401 without a token, tools and guard load")


if __name__ == "__main__":
    main()
