# Applied AI agents

AI agents for [applied-ai-center.com](https://applied-ai-center.com), built one at a time (one per action in the site's AI Agent ROI Calculator), plus the shared pieces every agent uses:

- `agents/<name>/`: each agent's definition (model, instructions, knowledge sources, limits, input/output boundaries) and its test questions. See [agents/README.md](agents/README.md).
- `scripts/build_knowledge.py`: builds an agent's knowledge pack from the site's content (the site lives in [unowho13/ROICalculator](https://github.com/unowho13/ROICalculator)).
- `scripts/scorecard.py`: the eval harness: pass rate, cost per answer, response time, AI judge, safety judge, suitability rule against a fixed baseline.
- `scripts/output_guard.py`: code-level output checks (instruction leaks, off-site links).
- `endpoints/chat/`: the public chat endpoint (Azure Functions, Python). Text-only input, origin allowlist, invisible Turnstile, per-chat and per-IP limits, per-agent daily cap, a monthly cap shared by all agents, a kill switch, and a 90-day dead-man switch (`agents/limits.json`). Logic is in `chat_core.py` and unit tested; nothing a visitor types is logged.
- `demo-data/procure-to-pay/`: seeded demo company (Corvane Industries, 4 countries) for the internal agents: Azure SQL data, SharePoint documents, test personas and an answer key for evals. See [its README](demo-data/procure-to-pay/README.md).
- `scripts/publish_agent.py`: publishes a new immutable agent version in Foundry.
- `.github/workflows/`: PR and daily checks (`agents.yml`) the hand-run model eval in Azure (`agents-eval.yml`), dev deploy of agent + endpoint (`deploy-chat.yml`, also a dead-man check-in) and a hand-run `check-in.yml`. All sign in with GitHub OIDC, no keys.

| Agent | Status |
|---|---|
| site-assistant: public Q&A about the site | Dev in Azure AI Foundry; chat endpoint next |

Moved here from the site repo on 2026-12-10; earlier history is in ROICalculator.

```
git clone https://github.com/unowho13/ROICalculator site-src
python3 -m unittest discover -s test -p 'test_*.py'
```
