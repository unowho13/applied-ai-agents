# P2P MCP tools server

The procure-to-pay tools of Procurement Q&A (Azure), served over the Model Context Protocol so other agent
platforms can use them. First user: **Procurement Q&A (Copilot Studio)** ([setup](../../copilot-studio/procurement-qa/SETUP.md)).

This is the start of a **portable agent core**: permissions live in the data layer (SQL row-level security,
SharePoint permissions), the tools live here, and each platform (Azure bot, Copilot Studio, later AWS or Google)
is a thin shell around them.

| Piece | What it does |
|---|---|
| `mcp_server.py` | Stateless MCP over Streamable HTTP (JSON responses): `initialize`, `tools/list`, `tools/call`, `ping`. Tools only. |
| `auth.py` | Checks the caller's Entra token (this app's audience, our tenant, delegated `access_as_user`, a real user), then gets on-behalf-of tokens for SQL and Graph. The app proves itself with a managed identity (federated credential): no secret in Azure. |
| `function_app.py` | `POST /mcp`, `GET /health`. Kill switch, 90-day dead-man switch, per-person daily cap on tool calls. |
| shared tools | `tools.py`, `docs.py`, `sqlaccess.py`, `helpers.py`, `limits.py` are copied from `endpoints/p2p-bot` at deploy, so both agents run the same tool code. |

**Why hand-written MCP?** The server needs tools only and must be stateless on Azure Functions (any instance can
serve any call). That is about 100 lines of JSON-RPC, easy to read and unit test, with no SDK lifecycle to host.

**What it never does:** decide access itself, run free-form SQL, write anything, log arguments or user data
(logs carry tool name, error flag, size and time).

Tests: `test/test_p2p_mcp.py` (protocol, token checks, per-persona results against the answer key) and
`test/p2p_mcp_smoke.py` (real app start-up, run by the deploy workflow before deploying).

Turn off: `az functionapp config appsettings set -g rg-p2p-dev -n func-p2p-mcp-dev-eus2-001 --settings P2P_ENABLED=false`
