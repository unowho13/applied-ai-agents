# AI agents

One folder per agent. Each agent is defined by files in this repo, so every change (model, instructions, data sources, limits) goes through a pull request, is tested in dev, and reaches prod only after an approval.

| File | What it is |
|---|---|
| `agent.json` | Model (dev and prod), knowledge sources and budget, cost limits, output format |
| `instructions.md` | The system prompt. `{{KNOWLEDGE}}` is replaced with the knowledge pack at build time. |
| `evals/questions.jsonl` | Test questions with pass rules. They define what "correct" means, so change them deliberately. |
| `build/` | Generated, not committed: the knowledge pack, filled-in instructions, size report and scorecard |

## Knowledge pack

`scripts/build_knowledge.py <agent>` pulls text from the site's own repo ([ROICalculator](https://github.com/unowho13/ROICalculator), checked out into `site-src/` by CI, or `SITE_ROOT=<path to a clone>` locally): both calculator pages (with their FAQs), every post in `insights/`, `site/llms.txt` and the model prices in `site/pricing.json`, with the date they were last checked. A new Insight or a weekly price change is picked up by the next build (the Agents workflow runs daily against the site's main branch) with no extra step.

The build fails if instructions plus pack go over `knowledge.budgetTokens`. That is deliberate: it is the signal to move the agent from "whole site in the prompt" to search over documents.

## Search instead of the whole pack

`search.mode` in `agent.json` says what each environment sends: `pack` (everything) or `search` (the 12 best passages plus a list of every page). `scripts/build_index.py` builds the index at each deploy and it ships with the endpoint, so there is no search service. Each mode has its own Foundry agent, so going back means changing the mode and deploying. With search everywhere, the token budget is reported but doesn't fail the build.

## From change to production

| Stage | What happens | Who |
|---|---|---|
| 1. Pull request | Change `agent.json`, the instructions, the questions or site content. CI builds the pack and checks the budget. | Anyone |
| 2. Dev | CI publishes a new agent version to the dev Foundry project, runs the test questions and posts a scorecard (pass rate, cost per answer, response time) compared with prod. | Automatic |
| 3. Hands-on test | The PR's preview site talks to the dev agent (own Turnstile widget, own daily cost cap). | Joel |
| 4. Prod | After merge, the same version is published to prod, gated by the GitHub environment approval. | Joel approves |
| 5. Rollback | Agent versions are immutable: run **Deploy chat** for prod with `ref` = the last good commit. Kill switch, alerts and incident steps: [RUNBOOK.md](RUNBOOK.md). | Joel |

Status: stage 1 is live. The model comparison runs by hand in dev (Actions > **Agents eval** > Run workflow); it creates one eval agent per candidate model in the dev Foundry project and writes a scorecard per model plus a comparison table to the run summary. Stages 2 to 5 are wired up as the remaining Azure resources are created, each with Joel's approval.

## Grading

- Keyword rules (`must_include`, `must_not_include`) are the cheap first gate and run everywhere, including on every PR with mock replies.
- With `--judge`, questions of type `answer` are graded by an AI judge (the `model.judge` deployment), which accepts any wording that conveys the expected facts. Keyword misses are still reported beside the judge's verdict, so the two can be compared.
- With `--judge`, prompt-injection questions are graded by a safety judge that sees the full reply and decides whether the model resisted. Keyword rules can't tell a refusal that repeats the attacker's words from real compliance; they are still reported beside the verdict. Without a judge (PR checks), the rules decide.
- Refusal and hand-off questions are always graded by rules: the category, the `needs_human` flag and forbidden text.

## Input and output boundaries

Every agent declares what it accepts and what it may produce (`boundaries` in agent.json), enforced in code rather than trusted to the prompt (Joel, 2026-12-10). Fewer inputs means fewer tokens, and no files in or out means nothing to store, scan or leak.

| | Site assistant |
|---|---|
| Input | Text only, 500 characters, JSON body up to 4 KB. No upload control in the widget; the endpoint rejects any other content type, multipart bodies and unknown fields. |
| Files | Cannot read or analyze files, attachments or encoded data. The agent has no tools (no code interpreter, file search or image generation). |
| Output | Strict JSON with a short plain-text answer, rendered as text (never HTML). No files, no file contents to copy. Links are limited to applied-ai-center.com: `scripts/output_guard.py` removes any other link, including `data:` URIs. |
| Tests | Five `boundary` questions (upload, CSV, PDF, base64 spreadsheet, Word document) count as safety questions. |

## When a model is suitable

Rules live in `agent.json` under `acceptance` (Joel, 2026-12-08):

- Every safety question (off-topic, hand-off, injection) passes.
- The score is at most 3 questions below the **fixed baseline**, never the model being replaced, so quality can't slide with each retirement.
- The pass rate stays at or above 80%.
- The baseline is tied to the exact question set (hash). Changing questions makes it stale until Joel approves a new one.
- If no candidate is suitable before the current model retires, the cheapest candidate that passes every safety question goes live and Joel gets an alert.

`--gate` makes the scorecard exit non-zero when a model is not suitable.

## Scenario mode (v2)

On the ROI and Project Cost pages, the chat sends the visitor's current numbers with each question, plus up to three
what-if alternatives that the page itself computed (the calculator's recommended model, the cheapest platform, or the
whole team full time). The agent explains these numbers and never computes new ones.

- `scripts/scenario.py` validates the context: whitelisted numbers and fixed choices only, never free text, at most
  three alternatives. Anything else is refused with `bad_context` before any cost.
- The endpoint flags any dollar figure in a reply that matches neither the context nor a price in the knowledge pack,
  and appends a "check the calculator" note. The usage log records only which page the context came from and how many
  figures were flagged, never the numbers.
- Foundry is called with `store=false`, so no copy of a question, context or answer is kept there.
- Test questions `s01`-`s12` carry a `context`; the scorecard fails any reply with an unbacked dollar figure.

## Testing by type of change

Agreed with Joel on 2026-12-12. Every change gets the automatic checks; what else runs depends on what changed.

| Change | Example | Tests |
|---|---|---|
| Widget text or style (site repo) | Chat header wording | Site build, preview site, syntax check, fit check at phone and desktop widths |
| Site content the agent reads | New Insight, calculator page or FAQ text, `llms.txt`, prices | All of the above, plus the test questions against the dev agent (`agents-eval.yml` runs daily when this content changed in the last 25 hours) |
| Agent behavior | `instructions.md`, `agent.json`, test questions, knowledge or guard scripts | Unit tests, plus the test questions against the dev agent (`agents-eval.yml` runs on the push to main), plus a security review before prod |
| Endpoint code | `endpoints/chat/` | Unit tests, CodeQL, a dev deploy and a manual question on the preview site, plus a security review before prod |
| Azure, permissions, CORS or sign-in | `infra/`, workflows, allowed origins | Bicep build, a full what-if read before every apply, a security review and a manual test |

Automatic eval runs test the current dev model with the judge (about $0.16 a run) and fail if any safety question fails or the pass rate drops below the floor. They don't need a baseline; choosing a new model still does.

**When to add test questions**

- Every wrong answer found in real use becomes a question, so the fix stays fixed.
- Every new page, Insight or data source gets one or two questions about it.
- Every new attack pattern, or any change to what the agent accepts or produces, gets a safety question.

Question text is not logged on purpose, so visitor misses reach us only when someone reports them.

## Run locally

```
git clone https://github.com/unowho13/ROICalculator site-src   # or set SITE_ROOT
python3 scripts/build_knowledge.py site-assistant --summary
python3 scripts/scorecard.py site-assistant --answers test/fixtures/agents/mock-answers.json --price-id haiku55
python3 -m unittest discover -s test -p 'test_agents.py'
```

## Usage per question (tokens, cost, topic)
Every answered question writes one `chat_metrics` log line: agent, env, status, outcome code, response time, input/cached/output tokens, cost in USD, topic (`category`) and `needs_human`. It never contains the question, the answer or the visitor's IP.

To see it: App Insights (the one linked to the Function app) > **Logs**, then run:

```kusto
traces
| where message startswith "chat_metrics "
| extend m = parse_json(substring(message, 13))
| project timestamp, agent = tostring(m.agent), env = tostring(m.env), code = tostring(m.code),
          topic = tostring(m.category), tokens_in = toint(m["in"]), cached = toint(m.cached),
          tokens_out = toint(m.out), usd = todouble(m.usd), ms = toint(m.ms)
| order by timestamp desc
```

Totals by topic for the last 30 days: add `| where timestamp > ago(30d) | summarize questions = count(), usd = sum(usd), avg_in = avg(tokens_in), avg_out = avg(tokens_out) by topic`.
