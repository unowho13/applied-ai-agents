# Applied AI agents

AI agents for [applied-ai-center.com](https://applied-ai-center.com), built one at a time (one per action in the site's AI Agent ROI Calculator), plus the shared pieces every agent uses:

- `agents/<name>/`: each agent's definition (model, instructions, knowledge sources, limits, input/output boundaries) and its test questions. See [agents/README.md](agents/README.md).
- `scripts/build_knowledge.py`: builds an agent's knowledge pack from the site's content (the site lives in [unowho13/ROICalculator](https://github.com/unowho13/ROICalculator)).
- `scripts/scorecard.py`: the eval harness: pass rate, cost per answer, response time, AI judge, safety judge, suitability rule against a fixed baseline.
- `scripts/output_guard.py`: code-level output checks (instruction leaks, off-site links).
- `.github/workflows/`: PR and daily checks (`agents.yml`) and the hand-run model eval in Azure (`agents-eval.yml`, GitHub OIDC, no keys).

| Agent | Status |
|---|---|
| site-assistant: public Q&A about the site | Dev in Azure AI Foundry; chat endpoint next |

Moved here from the site repo on 2026-12-10; earlier history is in ROICalculator.

```
git clone https://github.com/unowho13/ROICalculator site-src
python3 -m unittest discover -s test -p 'test_*.py'
```
