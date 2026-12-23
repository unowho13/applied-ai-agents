# Agent-agnostic eval harness

One question set and one scorer per agent job, with a small adapter per platform. The same questions, the same
pass rules and the same scorecard for Procurement Q&A on Azure, on Copilot Studio, and later on AWS or Google.
Issue #57.

| Piece | Where | Shared? |
|---|---|---|
| Questions + per-persona expectations | `evals/<suite>/questions.jsonl` | Yes |
| Personas + platform settings | `evals/<suite>/suite.json` | Yes |
| Scoring rules + scorecard | `evals/harness/score.py` | Yes |
| Platform adapters | `evals/harness/adapters.py` (`transcript`, `azure`, `copilot-studio`) | One per platform |

Scoring rules: money exact with its currency code; no hidden record number or total ever appears; when the
person has no access the answer says so, and never says the record doesn't exist.

## Run it (on your PC, as a persona)

1. Cloud Shell, as admin: `bash evals/harness/evals-access.sh dev on` (allows the local browser sign-in and the
   Copilot Studio call). Run `... dev off` when you finish.
2. Your PC: `az login` (your admin account; the Azure adapter calls the model with it), then
   `python -m pip install msal mssql-python pypdf azure-identity azure-ai-projects microsoft-agents-copilotstudio-client`.
3. Each persona once per platform (a browser tab opens; pick the persona's account):
   - `python evals/harness/run.py --persona lena --platform azure`
   - `python evals/harness/run.py --persona lena --platform copilot-studio`
   - same for `--persona tom`.
4. Results are saved to `evals/procurement-qa/build/` (git-ignored, so answers stay on your PC).

Copilot Studio needs `agentSchemaName` in `suite.json` (Copilot Studio > the agent > Settings > Advanced >
Metadata > Schema name). Each persona must have opened the agent in Teams once, so their tool connection exists.

No PC handy? Paste answers from a manual Teams run into a JSON file (`{"spend-2025": "answer text", ...}`) and run
`--platform transcript --answers file.json`: same scoring, no sign-in.
