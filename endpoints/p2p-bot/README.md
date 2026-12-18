# Procurement Assistant (P2P Internal Azure Agent)

A Teams agent (Microsoft 365 Agents SDK, Python, on Azure Functions Flex Consumption) that answers procure-to-pay
questions over the Corvane demo data. Every answer is built from fixed, read-only SQL tools that run **as the
signed-in person**, so Azure SQL row-level security decides what each person can see.

Write-up (why the data layer enforces permissions, time spent, costs, platform surprises): [Building a permission-aware internal AI agent in Microsoft Teams](https://applied-ai-center.com/insights/permission-aware-internal-ai-agent-teams/).

```
Teams (SSO) -> Azure Bot -> Function app (this code) -> gpt-4.1-mini (Foundry, store=False)
                                  |  on-behalf-of token for the user
                                  +-> Azure SQL as the user (RLS on USER_NAME())
```

| File | What it does |
|---|---|
| `bot.py` | Teams turn handling, sign-in, kill switch and caps, logging (no question text) |
| `agent.py` | Model loop: up to 6 model calls and 10 tool runs per question, cost per question |
| `tools.py` | 12 fixed SQL tools; every filter validated and bound as a parameter, no free-form SQL |
| `docs.py` | 2 SharePoint tools (list policies, read a document) through Microsoft Graph as the user |
| `guard.py` | Output checks: instruction leaks, links/images, amounts not found in tool results, length |
| `limits.py` | Kill switch, 90-day dead-man switch, daily cost cap, per-person question cap |
| `instructions.md` | The model's instructions (`{AS_OF}` is the demo data's "today") |
| `teams/build_package.py` | Builds the Teams app package |

## Where permissions are enforced

- **SQL rows:** the database (`p2p.PurchasingAccess` security policy). The bot never chooses a scope, so a
  prompt injection or a bug in the bot can't widen it. Admin steps: `infra/p2p/README.md`.
- **SharePoint documents:** SharePoint's own permissions, through a Graph token for the person (delegated
  Sites.Selected). A missing document and one the person can't open get the same answer.
- **Vendors:** the Vendor table has no RLS yet, so `find_vendors` only returns vendors that appear in rows the
  person can already see. Moving this into the database is a backlog item.
- **Read-only:** the `p2p_reader` role has SELECT only, and the tools only contain SELECT statements.

## Cost guardrails (app settings on the Function app)

| Setting | Default | Effect |
|---|---|---|
| `P2P_ENABLED` | `true` | Set to `false` to stop all answers immediately. A redeploy does not turn it back on. |
| `LAST_CHECKIN` | set by each deploy | After `DEADMAN_DAYS` (90) without a deploy the agent stops answering. |
| `DAILY_CAP_USD` | `0.50` | Model cost per UTC day, all users together. |
| `USER_DAILY_QUESTIONS` | `40` | Questions per person per UTC day. |

Counters live in the `p2p-usage` blob container of the bot's storage account (people are stored as hashes).
The $5/month Azure budget alert in `infra/p2p` is the backstop.

Kill switch from Cloud Shell:

```
az functionapp config appsettings set -g rg-p2p-dev -n func-p2p-dev-eus2-001 --settings P2P_ENABLED=false
```

## Logs

One line per question, no question text and no names:

```
traces | where message startswith "p2p_metrics" | project timestamp, message | order by timestamp desc
```

Fields: tools called (names only), model calls, tokens, cost, day total, guard flags, blocked reason, ms.

## Tests

- `python3 -m unittest discover -s test -p 'test_p2p*.py'` runs the tools against the generated demo data in
  SQLite with row-level security emulated per persona, and checks results against the answer key.
- `infra/p2p/persona-check.py` signs in as a persona on the admin's PC and runs the real SQL and SharePoint
  tools with that person's tokens against dev, compared with the answer key (no model, no cost).
- `test/p2p_bot_smoke.py` starts the real app with its real dependencies; the deploy workflow runs it before
  anything is deployed.
