# Applied AI agents

Working AI agents on Microsoft Azure and AWS, built with Claude Code, with the infrastructure, guardrails and tests that make them safe to leave running. Every agent here is written up as an Insight on [applied-ai-center.com](https://applied-ai-center.com/insights/), which covers the time spent, the costs and the decisions; this repo is the code behind it.

| Agent | What it is | Status | Write-up |
|---|---|---|---|
| **Procurement Q&A (Azure)** | Internal agent in Microsoft Teams that answers procure-to-pay questions from Azure SQL and SharePoint **as the signed-in person**, so each person sees only what they are allowed to see | Dev, tested as real test users | [Building a permission-aware internal AI agent in Microsoft Teams](https://applied-ai-center.com/insights/permission-aware-internal-ai-agent-teams/) |
| **Procurement Q&A (Copilot Studio)** | The same internal agent rebuilt in Microsoft Copilot Studio, on the same data and permissions, calling the same tools through a portable MCP server | Dev, tested as real test users | [Rebuilding a permission-aware AI agent in Copilot Studio on a portable MCP tools server](https://applied-ai-center.com/insights/permission-aware-ai-agent-copilot-studio-mcp/) |
| **Site assistant** | This website's public agent: answers questions about the site's calculators and Insights | Live on [applied-ai-center.com](https://applied-ai-center.com) | [Building a public AI assistant for this site on Microsoft Foundry](https://applied-ai-center.com/insights/ai-built-public-site-assistant-agent/) |
| **Site Q&A (AWS)** | The site assistant rebuilt on Amazon Bedrock with search over the site, tested on the same 82 questions | Live: [ask it a question](https://applied-ai-center.com/demos/aws-site-qa/) | [Rebuilding this site's AI assistant on Amazon Bedrock](https://applied-ai-center.com/insights/ai-agent-amazon-bedrock-vs-azure/) |

Next: **Procurement Orchestrator**, a Teams agent that routes each question to the standalone agents as the signed-in person ([why Azure for the orchestrator](https://applied-ai-center.com/insights/microsoft-agent-orchestration-copilot-studio-vs-azure/)).

All were planned with the checklist in [What to consider before building any AI agent](https://applied-ai-center.com/insights/what-to-consider-before-building-an-ai-agent/).

## Procurement Q&A (Azure): what it proves

The internal agent is the harder case: five test users with different roles ask the same question and each gets a different, correct answer, and none of them can talk it into showing more.

| Claim | How it is done | Where to look |
|---|---|---|
| Permissions are enforced by the data, not the prompt | Azure SQL row-level security filters every query by the signed-in user; SharePoint documents are read through Microsoft Graph with the user's own token (delegated `Sites.Selected`) | [`security.sql` generator](demo-data/procure-to-pay/generate.py), [`docs.py`](endpoints/p2p-bot/docs.py) |
| The agent acts as the person, never as a service account | Teams single sign-on, then the on-behalf-of flow for SQL and Graph tokens; the bot's own identity has no standing data access | [`bot.py`](endpoints/p2p-bot/bot.py), [`sqlaccess.py`](endpoints/p2p-bot/sqlaccess.py), [`register-bot-app.sh`](infra/p2p/register-bot-app.sh) |
| The model never writes SQL | 12 fixed, read-only, parameterized tools; user text only ever arrives as a bound parameter | [`tools.py`](endpoints/p2p-bot/tools.py) |
| Answers are checked before they are sent | Output guard flags instruction leaks, off-tenant links and any money amount no tool returned | [`guard.py`](endpoints/p2p-bot/guard.py) |
| "Missing" and "forbidden" look the same | "No records you have access to" for both, and vendor lookups only return vendors the person already has records with | [`tools.py`](endpoints/p2p-bot/tools.py), [`instructions.md`](endpoints/p2p-bot/instructions.md) |
| It is tested per persona | 36 automated tests run every tool for all five roles against the demo data with row-level security emulated, compared with an independent answer key; a persona check runs the real tools with each test user's real tokens against Azure (no model, no cost); a smoke test starts the real app before every deploy | [`test/`](test/), [`persona-check.py`](infra/p2p/persona-check.py) |
| It can't run up a bill | $0.50 daily cap on real model cost, 40 questions per person per day, kill switch, automatic shutoff after 90 days without a check-in, $5 budget alert as a backstop, no files in or out | [`limits.py`](endpoints/p2p-bot/limits.py) |
| No secrets anywhere | Managed identities and federated credentials; GitHub deploys sign in with OIDC; SQL is Microsoft Entra only | [`infra/p2p/main.bicep`](infra/p2p/main.bicep), [`.github/workflows/`](.github/workflows/) |
| Logs keep cost, not conversations | One line per question with tools, tokens and cost; never the question text or names | [`bot.py`](endpoints/p2p-bot/bot.py) |

![Procurement Q&A (Azure) architecture in four stages: 01 sign-in (employee in Microsoft Teams, Microsoft Entra ID single sign-on, who sees what), 02 AI agent (Azure Bot Service, Azure Functions, four steps from reading the question to writing the answer, gpt-4.1-mini in Microsoft Foundry), 03 secured data read as the person (Azure SQL with row-level security; SharePoint through Microsoft Graph with Sites.Selected), 04 answer and guardrails (output check, answer in Teams with sources, App Insights logging, cost caps), plus the data sources and security bars](docs/procurement-qa-azure/architecture.png)

Source: [`docs/procurement-qa-azure/architecture.html`](docs/procurement-qa-azure/architecture.html) (self-contained SVG; render at 1920x1080, scale 2, with any headless browser).

The demo data is a fictional multinational, Corvane Industries (US, UK, Germany, Japan): 13 SQL tables, policies, contracts and invoice PDFs, five test personas and 53 planted facts, each tagged with who may and may not see it. It is generated from one seeded script, so the data and the answer key never drift apart.

![Corvane Industries procure-to-pay data architecture: 13 Azure SQL tables in three groups (organization, procure, pay) with keys and relationships, row-level security, the SharePoint site with Policies, Contracts and Invoices libraries, and the five test personas with their access scopes](demo-data/procure-to-pay/docs/data-architecture.png)

Details: [bot](endpoints/p2p-bot/README.md) · [infrastructure and one-time setup](infra/p2p/README.md) · [demo data and user stories](demo-data/procure-to-pay/README.md)

## Procurement Q&A (Copilot Studio): what it proves

The same agent on a low-code platform, without a second copy of its data access. The tools moved into one MCP server that both agents (and future platforms) share.

| Claim | How it is done | Where to look |
|---|---|---|
| One portable core, two platforms | The read-only tools live in an MCP server on Azure Functions; Copilot Studio calls it through a custom connector, the Azure agent uses the same tool code | [`endpoints/p2p-mcp/`](endpoints/p2p-mcp/), [`connector.swagger.yaml`](copilot-studio/procurement-qa/connector.swagger.yaml) |
| Still read as the person | The server checks the caller's Entra token, then signs in to SQL and SharePoint on behalf of that person; it has no standing data access | [`auth.py`](endpoints/p2p-mcp/auth.py), [`register-tools-app.sh`](infra/p2p/register-tools-app.sh) |
| Same instructions | The Azure agent's instruction file plus one Copilot Studio section: an exact sentence when nothing is found, because the stronger model speculated without it | [`instructions.md`](copilot-studio/procurement-qa/instructions.md) |
| Rebuildable by hand | Step-by-step setup with every gotcha found on the way (Dataverse capacity, connector import, Resource URL, sharing) | [`SETUP.md`](copilot-studio/procurement-qa/SETUP.md) |
| Tested the same way as the Azure agent | One platform-neutral eval harness: 20 questions (accuracy, permissions, indirect leaks, injection, no files) asked as each test user, with cost per answer and a side-by-side compare | [`evals/`](evals/) |

![Procurement Q&A (Copilot Studio) architecture in four stages: 01 sign-in (employee in Microsoft Teams, Microsoft Entra ID with a one-time Allow card, who sees what), 02 AI agent (Copilot Studio agent on the standard harness with Claude Opus 4.8, four steps from reading the question to writing the answer, custom connector with MCP and on-behalf-of sign-in), 03 secured data read as the person (portable MCP tools server on Azure Functions over Azure SQL with row-level security and SharePoint through Microsoft Graph; Copilot Studio SharePoint knowledge limited to files the person can open), 04 answer and guardrails (instruction rules, exact nothing-found reply, cost), plus the portable core and security bars](docs/procurement-qa-copilot-studio/architecture.png)

Source: [`docs/procurement-qa-copilot-studio/architecture.html`](docs/procurement-qa-copilot-studio/architecture.html) (self-contained SVG; render at 1920x1080, scale 2, with any headless browser). The full write-up, including how it compares with the Azure version, is the Insight [Rebuilding a permission-aware AI agent in Copilot Studio on a portable MCP tools server](https://applied-ai-center.com/insights/permission-aware-ai-agent-copilot-studio-mcp/).

## Site assistant: what it proves

| Claim | Where to look |
|---|---|
| Search by keywords and by meaning over one index file, with no search service to pay for | [`scripts/site_search.py`](scripts/site_search.py), [`scripts/build_index.py`](scripts/build_index.py), [`agents/site-assistant/agent.json`](agents/site-assistant/agent.json) |
| Every change is scored against a fixed baseline (81 of 82 questions, safety 29 of 29) with an AI judge and a safety judge | [`scripts/scorecard.py`](scripts/scorecard.py), [`agents/site-assistant/evals/`](agents/site-assistant/evals/) |
| A public endpoint that resists abuse: text only, origin allowlist, invisible CAPTCHA, per-chat and per-IP limits, per-agent daily cap, shared monthly cap, kill switch, 90-day shutoff | [`endpoints/chat/`](endpoints/chat/), [`agents/limits.json`](agents/limits.json) |
| Output checks in code, not just in the prompt | [`scripts/output_guard.py`](scripts/output_guard.py) |
| Dev and prod as code, prod deploys need an approval, and there is a runbook for when it breaks | [`infra/`](infra/), [`agents/RUNBOOK.md`](agents/RUNBOOK.md) |

![Site assistant architecture in four stages: 01 visitor (chat box with no uploads, invisible Cloudflare Turnstile check, input boundary), 02 endpoint on Azure Functions (checks origin, token and request, per-chat and per-visitor limits, spending caps in code, then asks the agent; Key Vault holds the Turnstile secret), 03 AI agent (Microsoft Foundry prompt agent on gpt-4.1-mini with no tools, the site's own content as its knowledge pack, content filter, strict JSON output, model lifecycle rules), 04 answer and guardrails (output filter in code, plain-text answer, Application Insights logging without the question text, kill switch and budget alert), plus testing, deploy and cost bars](docs/site-assistant/architecture.png)

How search picks what the model reads (it replaced sending the whole site with every question):

![Site assistant with search in four stages: 01 build the index at each deploy, 02 search by keywords and by meaning in the Azure Functions endpoint, 03 the Foundry agent answers from the 12 best passages and a list of every page, 04 code checks links and leaked instructions before the answer is shown](docs/site-assistant/search-architecture.png)

Source: [`docs/site-assistant/architecture.html`](docs/site-assistant/architecture.html) (self-contained SVG; render at 1920x1080, scale 2, with any headless browser). The full write-up is the Insight [Building a public AI assistant for this site on Microsoft Foundry](https://applied-ai-center.com/insights/ai-built-public-site-assistant-agent/).

Details: [agents/README.md](agents/README.md)

## Site Q&A (AWS): what it proves

The same job, instructions and test as the site assistant, on a second cloud. Like the site assistant, it searches the site and sends about 12 passages with each question.

| Claim | Where to look |
|---|---|
| A fair comparison: the same instructions, 82 questions and grader on both clouds. Amazon Ergo 1.0 scored 81, 81 and 82; the other models that ran scored 56 to 75 and missed the bar of 78 | [`agent.json`](agents/site-qa-aws/agent.json), [`bedrock_answers.py`](scripts/bedrock_answers.py), [`scorecard.py`](scripts/scorecard.py) |
| Search with no always-on cost: a Bedrock Knowledge Base on S3 Vectors, with each FAQ question as its own passage | [`main.tf`](infra/aws/main.tf), [`build_chunks.py`](scripts/build_chunks.py) |
| It can't quietly get expensive: the deploy role is refused always-on services, a test fails if the code adds one, spending is capped at $0.25 a day in code, and a traffic spike switches the endpoint off | [`bootstrap.yaml`](infra/aws/bootstrap.yaml), [`test_site_qa_aws.py`](test/test_site_qa_aws.py), [`breaker.py`](endpoints/site-qa-aws/breaker.py) |
| The safety checks are portable: both clouds run the same request checks and output filter | [`chat_core.py`](endpoints/chat/chat_core.py), [`output_guard.py`](scripts/output_guard.py) |
| Dev and prod in Terraform with keyless sign-in, each refused on the other's resources, and prod deploys need an approval | [`prod-role.yaml`](infra/aws/prod-role.yaml), [`site-qa-aws.yml`](.github/workflows/site-qa-aws.yml) |

![Site Q&A on AWS architecture in four stages: 01 a demo page with no uploads and an invisible Cloudflare Turnstile check; 02 an AWS Lambda endpoint that checks the origin, token and request, applies question limits and spending caps, then searches and asks the model; 03 Amazon Bedrock, where a Knowledge Base on S3 Vectors finds the closest passages, Amazon Ergo 1.0 answers from them and Bedrock Guardrails screens each question; 04 an output filter in code, a plain-text answer, logging without the question text and a kill switch, plus testing, deploy and cost bars](docs/site-qa-aws/architecture.png)

Source: [`docs/site-qa-aws/architecture.html`](docs/site-qa-aws/architecture.html) (self-contained SVG; render at 1920x1080, scale 2, with any headless browser). The full write-up is the Insight [Rebuilding this site's AI assistant on Amazon Bedrock](https://applied-ai-center.com/insights/ai-agent-amazon-bedrock-vs-azure/).

Details: [infrastructure and one-time setup](infra/aws/README.md)

## Environment guardrails

The Azure agents live in a subscription and tenant that were audited and hardened first: subscription-wide budget and Azure Policy (allowed regions, blocked big-ticket resource types) in [`infra/subscription/guardrails.bicep`](infra/subscription/guardrails.bicep), passkeys and an emergency access account, no user consent to apps, branch rulesets, and DNS records that stop anyone sending email as the domain. The audit, the nine gaps and what each fix does and does not stop are in the Insight [Hardening a cloud environment before building AI agents](https://applied-ai-center.com/insights/hardening-cloud-environment-for-ai/).

![Hardened environment in four parts: 01 sign-in (one admin with a passkey, an emergency access account on hardware keys, tenant settings locked before test users exist), 02 Azure subscription (subscription-wide budget and policies deployed after a what-if, one resource group per project with scoped deploy identities), 03 code (GitHub rulesets, OIDC deploys with no stored keys, secret and code scanning), 04 domain and email (SPF, DMARC, DKIM and null MX so spoofed mail is rejected), plus how it was found and what it can't stop](docs/environment/architecture.png)

Source: [`docs/environment/architecture.html`](docs/environment/architecture.html) (self-contained SVG; render at 1920x1080, scale 2, with any headless browser).

## Repo map

| Folder | What it holds |
|---|---|
| `agents/` | Agent definitions (model, instructions, knowledge, limits, input/output boundaries) and test questions |
| `endpoints/chat/` | The site assistant's public chat endpoint (Azure Functions, Python) |
| `endpoints/site-qa-aws/`, `agents/site-qa-aws/`, `infra/aws/` | Site Q&A (AWS): the site assistant's job on Amazon Bedrock with search, ([setup](infra/aws/README.md)) |
| `endpoints/p2p-bot/` | Procurement Q&A (Azure): Microsoft 365 Agents SDK on Azure Functions |
| `endpoints/p2p-mcp/` | The shared procurement tools as an MCP server (used by Procurement Q&A (Copilot Studio)) |
| `copilot-studio/procurement-qa/` | Procurement Q&A (Copilot Studio): setup guide, instructions, connector definition |
| `evals/` | Platform-neutral eval harness: shared questions, scorer, one adapter per platform |
| `demo-data/procure-to-pay/` | Seeded demo company: SQL data, SharePoint documents, personas, answer key |
| `infra/` | Bicep for the site assistant (dev and prod); `infra/aws/` is Terraform for Site Q&A (AWS); `infra/p2p/` for Procurement Q&A (Azure); `infra/subscription/` for subscription-wide guardrails |
| `scripts/` | Knowledge pack builder, eval scorecard, output guard, agent publishing |
| `test/` | Unit and integration tests for every agent |
| `.github/workflows/` | PR checks, evals, deploys, daily and weekly health checks; all keyless (OIDC) |

## Run the tests

```
python3 -m unittest discover -s test -p 'test_p2p*.py'      # Procurement Q&A (Azure), no cloud needed
git clone https://github.com/unowho13/ROICalculator site-src
python3 -m unittest discover -s test -p 'test_*.py'         # everything, including the site assistant
```

The internal agents run in a demo Microsoft 365 tenant with fictional data. Tenant, app and resource names appear in the code because they are identifiers, not secrets: access needs a sign-in with MFA. The site assistant moved here from the site repo on 2026-12-10; its earlier history is in [ROICalculator](https://github.com/unowho13/ROICalculator).
