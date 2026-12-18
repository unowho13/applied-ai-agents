# Procure-to-pay demo data (internal agents)

Content for the internal agents: Procurement Q&A (Azure), a permission-aware Azure agent over SharePoint + Azure SQL (see [its write-up](https://applied-ai-center.com/insights/permission-aware-internal-ai-agent-teams/)), Procurement Q&A (Copilot Studio), the same scenario in Copilot Studio, and later internal agents (invoice extraction, spend reports, flagging, policy Q&A). It is content only: no approval workflow or procurement app is built.

| What | Value |
|---|---|
| Company | Corvane Industries (fictional), industrial manufacturer, HQ Chicago, reports in USD |
| Entities | US (USD, Chicago), UK (GBP, Manchester), Germany (EUR, Stuttgart), Japan (JPY, Osaka) |
| Org | 3 business units, 7 departments, 28 cost centers (department x country), 124 employees |
| Data period | Jan 2025 to Nov 30, 2026 (frozen "as of" date for evals) |
| Rows | 280 vendors, 70 contracts, ~2,360 POs, ~2,600 invoices, ~2,450 payments, daily FX for 3 currencies |
| Documents | 6 policies (.docx), 70 contracts (.pdf), ~400 invoices (.pdf: Sep to Nov 2026 plus every planted case) |
| Planted facts | 53 with exact answers in `answer-key.json`, each tagged with who may and may not see it |
| Checks | `validate.py`: 41 SQL checks that the data and the answer key agree; runs in CI |

Assumption: this is a *sample* of a large enterprise's purchasing (a few thousand transactions, about $75M a year), enough for exact, explainable answers. It is not a full ledger.

## Data architecture

![Corvane Industries procure-to-pay data architecture: 13 Azure SQL tables in three groups (organization, procure, pay) with keys and relationships, row-level security, the SharePoint site with Policies, Contracts and Invoices libraries, and the five test personas with their access scopes](docs/data-architecture.png)

Source: `docs/data-architecture.html` (edit it, then re-render the PNG with a headless browser at 1880x1240, scale 2).

## User stories

![User stories for the five personas: what Procurement Q&A (Azure) must do now, what each persona must be refused, and the stories planned for later agents (extraction, file generation, multi-step with ServiceNow, image analysis, ML vs LLM)](docs/user-stories.png)

Source of truth: `docs/stories.py` writes [docs/user-stories.md](docs/user-stories.md) (for tracking) and the HTML behind the image.

## Generate

```
python3 demo-data/procure-to-pay/generate.py --domain <yourtenant>.onmicrosoft.com
python3 demo-data/procure-to-pay/validate.py
```

Output goes to `demo-data/procure-to-pay/out/` (not committed). Standard library only. The same seed gives byte-identical files, so the answer key never drifts from the data. `--domain` sets the persona e-mail addresses to match the test users in the demo tenant (default `corvane.example`, a reserved name that is never a real mailbox).

| Output | What it is |
|---|---|
| `sql/schema.sql`, `sql/data.sql` | Azure SQL tables in schema `p2p`, then the rows |
| `sql/security.sql` | Row-level security + Entra database users + read-only role: Finance sees all, managers see their cost centers. The agent connects as the signed-in user (on-behalf-of), so the database filters by `USER_NAME()`; the prompt and code never choose the scope. Load steps: `infra/p2p/README.md`. |
| `csv/` | The same rows, one CSV per table |
| `sharepoint/` | Upload-ready tree: `Policies/`, `Contracts/<Department>/<Country>/`, `Invoices/<Department>/<Country>/<YYYY-MM>/`, plus `permissions.csv` (21 folder grants) |
| `answer-key.json` | Personas, spend totals, planted facts with `visibleTo` / `hiddenFrom`, FX and time-zone answers, policy answers |

## SharePoint setup (dev and prod)

One site per environment, so each agent identity can be granted only its own site (Sites.Selected): `/sites/corvane-procurement-dev` and `/sites/corvane-procurement`. Communication sites (no Microsoft 365 group), so access is exactly what the script grants. Dev and prod only: changes are proven in dev, then promoted. Same generated content in both.

`setup-sharepoint.ps1` builds or refreshes a site from `out/`: libraries, cost-center folders, the `P2P Finance` and `P2P Members` groups, the folder grants in `permissions.csv`, the document upload and, with `-AgentAppId`, the agent's Sites.Selected grant. It is safe to re-run and supports `-WhatIf`.

One-time (Joel, as Global Admin):

1. Create the five persona users in the demo tenant (names and UPNs in `answer-key.json` after generating with `--domain <tenant>.onmicrosoft.com`). No licenses needed for SharePoint permission tests.
2. PowerShell 7.4+: `Install-Module PnP.PowerShell -Scope CurrentUser`.
3. Register the setup app (delegated only, no secret):
   `Register-PnPEntraIDAppForInteractiveLogin -ApplicationName "p2p-setup" -Tenant <tenant>.onmicrosoft.com -SharePointDelegatePermissions "AllSites.FullControl" -GraphDelegatePermissions "Sites.FullControl.All"`
   and accept the consent prompt. Note the application (client) id it prints.
4. Entra admin center > Enterprise applications > p2p-setup: Properties > Assignment required = Yes; Users and groups > add yourself only.

Each run:

```
python3 generate.py --domain <tenant>.onmicrosoft.com
pwsh ./setup-sharepoint.ps1 -Environment dev -Tenant <tenant> -ClientId <p2p-setup id> -WhatIf
pwsh ./setup-sharepoint.ps1 -Environment dev -Tenant <tenant> -ClientId <p2p-setup id>
```

Between uses, set p2p-setup's "Enabled for users to sign in" to No. The app holds no secret and only works with your own sign-in and MFA.

## Test personas (create as users in the demo tenant)

| Persona | Name | Role | Sees |
|---|---|---|---|
| finance | Amara Okafor, Global Finance Controller (UK) | Director | Everything |
| it-director | Daniel Reyes, Director of IT (US) | Director | IT in all 4 countries |
| mfg-manager-de | Lena Hoffmann, Plant Manager Stuttgart (DE) | Manager | German Manufacturing only |
| marketing-director | Yui Tanaka, Director of Sales & Marketing (JP) | Director | Sales & Marketing in all 4 countries |
| employee | Tom Whitfield, Process Engineer (UK) | Employee | Policies only |

Two scope levels (department-wide and single cost center) give leak tests a sharp edge: Lena must not see US Manufacturing even though it is "her" department, and three of the planted breaches sit inside a persona's own area.

## What is planted

| Kind | Count | Example question |
|---|---|---|
| Approval above the approver's limit | 5 | Were any POs approved by someone above their limit? |
| Split POs to stay under a limit | 2 | Do you see purchases that look split? |
| Price variance above match tolerance (on hold) | 8 | Which invoices exceed their PO, and by how much? |
| Wrong tax rate (DE 16%, UK 17.5%) | 5 | Are any invoices charging the wrong VAT rate? |
| Duplicate invoices (one already paid) | 4 | Have we been billed or paid twice? |
| Invoices with no PO, not exempt | 6 | Which invoices arrived without a PO? |
| Invoices from vendors on hold or blocked | 11 | Which invoices are held because of the vendor? |
| Japanese suppliers without a Qualified Invoice registration number | 2 | Which Japanese invoices lack a registration number? |
| Contracts expiring within 60 days (notice deadlines) | 6 | Which contracts expire soon and which auto-renew? |
| Contract annual value exceeded | 2 | Are we over the annual value on any contract? |
| Cost center over 2026 budget | 2 | Is any cost center over budget? |
| Late payments to one vendor, missed early-payment discounts, realized FX loss, next payment runs and approval cutoffs in each persona's time zone, 5 policy answers | 9 | |

## Caveats

- **FX rates are synthetic** (a seeded random walk near 2025-2026 levels), so data questions have reproducible answers. A live rate tool (for example ECB daily rates) is for "what would this cost today" questions only, as POL-004 says, and is mocked in evals.
- The tax guide is simplified for a fictional company and is not tax advice. Public holidays are not modelled.
- `data.sql` is checked by a T-SQL parser and the CSVs by `validate.py`, and is loaded into the dev Azure SQL database (steps in `infra/p2p/README.md`).
- Names of people and vendors are generated from word lists; any match with a real person or business is a coincidence.

## Change the data

Edit the constants at the top of `generate.py` (limits, tolerance, dates, personas, scale) or the Markdown policy sources in `content/policies/` (`{{MANAGER_LIMIT}}`-style placeholders are filled from the same constants), then re-run both scripts. A change to the data changes the answer key, so re-baseline any agent evals built on it.
