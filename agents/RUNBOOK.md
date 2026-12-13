# Agents runbook

What to do when something goes wrong with an agent in production. Written for Joel. Every step uses
GitHub workflows (signed in to Azure with GitHub OIDC, no keys) or the Azure portal. Prod steps wait for
Joel's approval in GitHub (Review deployments). On a phone, approve from a desktop browser or the GitHub app.

## Quick reference

| Situation | First move | Where |
|---|---|---|
| Wrong, harmful or embarrassing answers | Turn prod off with the kill switch | Actions > **Kill switch** > env `prod`, enabled `false` |
| A deploy made answers worse | Roll back to the last good commit | Actions > **Deploy chat** > env `prod`, ref = last good full SHA |
| "Errors on the chat endpoint" alert | Check the logs, then roll back or turn off | App Insights > Failures; this page, "Errors" |
| "Traffic spike" alert | Usually abuse. The daily cap already limits cost | This page, "Traffic spike" |
| Azure budget email | Check the cost line in recent eval runs and `chat_metrics` | This page, "Cost" |
| "Weekly agent check found something" issue | Read the issue: usually a model retiring within 60 days | This page, "Model retiring" |
| Agents stopped answering, nothing deployed | Dead-man switch (no check-in for 90 days) | Actions > **Check in** |

## Kill switch (seconds to minutes)

- **GitHub:** Actions > **Kill switch** > Run workflow > env `prod`, enabled `false` > approve. The endpoint
  answers "The site assistant is paused right now" until you run it again with `true`. A code deploy does not turn it back on, but an **Infra (Bicep)** apply does (Bicep rewrites the app settings): while paused, run the kill switch again after any infra apply. Tested in dev 2026-12-13.
  An infra apply also wipes the chat endpoint's own settings, so it starts **Deploy chat** for the same environment; in prod, approve that run right away or the chat answers "Sorry, I couldn't answer that" until you do.
- **If GitHub is down:** Azure portal > `func-agents-prod-eus2-001` > Settings > Environment variables >
  `AGENTS_ENABLED` = `false` > Apply. Turn it back on the same way.
- **Harder stop:** Function app > Overview > **Stop**. Visitors see "couldn't reach the assistant".

## Roll back (about 5 minutes)

Agent versions in Foundry are immutable, and every deploy records the commit it came from at the top of
the run summary ("Deploying site-assistant to prod from commit ...").

1. Actions > **Deploy chat** > open the last prod run that was good > copy its **full 40-character** commit SHA from the summary (a short SHA fails at checkout).
2. Run workflow > env `prod`, ref = that SHA > approve. This republishes that commit's instructions and
   endpoint code as a new agent version, with the site content as it is now.
3. Ask the chat 2-3 questions on applied-ai-center.com.
4. Fix forward in a PR. The next normal prod deploy (ref blank) brings back main. (Rollback tested in dev 2026-12-13: about 4 minutes.)

If the site widget itself is broken, revert the ROICalculator PR on GitHub (Revert button). Merging the
revert redeploys the site in about 2 minutes.

## Errors

- App Insights > **Failures**, or Logs with the `chat_metrics` query in [README.md](README.md). The `code`
  column tells you which: `agent_error` (Foundry or model problem), `turnstile` (Cloudflare), `daily_cap`,
  `kill_switch`, `dead_man`, `monthly_cap`, `guardrail`.
- Foundry or model outage: nothing to fix on our side. Turn off with the kill switch if it lasts.
- Quota (429 from the model): prod has 100K tokens per minute, about 2 questions a minute at ~38K tokens
  each. Raise `modelCapacityK` in `infra/prod.bicepparam` and run **Infra (Bicep)** what-if, then apply.

## Health check

`GET https://<function host>/api/health` answers `{"status": "ok" | "paused" | "fail", "checks": {...}}`: are the
settings there, is the Key Vault secret resolved, can it reach storage and the agent. No model call, no cost.
- **Every Deploy chat run** ends with it and fails if the endpoint can't answer.
- **Uptime check** (hourly workflow) calls prod; two failures in a row open the issue "Agent endpoint is down".
- `"missing": [...]` lists absent settings: almost always an infra apply wiped them. Run **Deploy chat** for that env.

## Traffic spike

The per-chat (10), per-IP (30 a day) and daily dollar caps ($0.25 prod) stop the cost. Check
`chat_metrics` by code. Lots of `chat_limit`, `ip_limit` or `daily_cap` means someone is hammering it, and the caps
are doing their job. If real visitors are being blocked, raise the cap in `agent.json` limits through a PR.

## Cost

- Every eval run prints "This run's cost (actual)". Weekly and content-change evals are the main
  cost with no visitors: about $0.40 a run.
- Visitor questions cost about $0.004 each. `chat_metrics` has the cost of each answered question.
- Hard limits are in the code, not Azure: daily per agent, monthly for all agents
  ([limits.json](limits.json)), and the 90-day dead-man switch. Azure budgets only send email.

## Model retiring

`agent.json` > `model.lifecycle` records the retirement date (gpt-4.1-mini 2025-04-14: April 14, 2027).
Global Standard deployments auto-upgrade at retirement, which would change the model without an eval,
so act before then:

1. Get quota for candidate replacements (cheapest first).
2. Actions > **Agents eval** with those deployments. Suitable = safety questions 100%, within the
   baseline tolerance (`acceptance` in agent.json).
3. PR that changes `model.dev`, then `model.prod`, plus `model.lifecycle` for the new model.
4. If nothing passes in time: the cheapest candidate that passes safety goes live, and Joel is told.

## Site content changed

When Insights, calculator pages, llms.txt or prices change, the daily **Agents eval** tests the new
knowledge. If it passes, it deploys dev and requests a prod deploy, which waits for your approval.
Approve it, or prod keeps answering from the older content.

## Infrastructure drift

Someone changed Azure by hand. Run **Infra (Bicep)** what-if for the environment once a month, or after
any portal change. It lists differences without changing anything. Then either apply (Bicep wins) or
update the Bicep to match.

## After an incident

Add a test question that would have caught it (`agents/<agent>/evals/questions.jsonl`), and a line in
the Insight notes if it's a lesson worth sharing.
