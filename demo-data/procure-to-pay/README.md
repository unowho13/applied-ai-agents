# Procure-to-pay demo data (internal agents)

Content for the internal agents: agent #2 (permission-aware Azure AI Foundry agent over SharePoint + Azure SQL) and agent #3 (the same scenario in Copilot Studio), and later internal agents (invoice extraction, spend reports, flagging, policy Q&A). It is content only: no approval workflow or procurement app is built.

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

## Generate

```
python3 demo-data/procure-to-pay/generate.py --domain <yourtenant>.onmicrosoft.com
python3 demo-data/procure-to-pay/validate.py
```

Output goes to `demo-data/procure-to-pay/out/` (not committed). Standard library only. The same seed gives byte-identical files, so the answer key never drifts from the data. `--domain` sets the persona e-mail addresses to match the test users in the demo tenant (default `corvane.example`, a reserved name that is never a real mailbox).

| Output | What it is |
|---|---|
| `sql/schema.sql`, `sql/data.sql` | Azure SQL tables in schema `p2p`, then the rows |
| `sql/security.sql` | Optional row-level security: Finance sees all, managers see their cost centers. The agent's data tool sets `SESSION_CONTEXT('upn')` from the signed-in user's validated token, never from the prompt. |
| `csv/` | The same rows, one CSV per table |
| `sharepoint/` | `Policies/`, `Contracts/<Department>/<Country>/`, `Invoices/<Department>/<Country>/<YYYY-MM>/`, plus `permissions.csv` (21 folder grants) |
| `answer-key.json` | Personas, spend totals, planted facts with `visibleTo` / `hiddenFrom`, FX and time-zone answers, policy answers |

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
- `data.sql` is checked by a T-SQL parser and the CSVs by `validate.py`; it has not yet been loaded into Azure SQL (that happens at the agent #2 build).
- Names of people and vendors are generated from word lists; any match with a real person or business is a coincidence.

## Change the data

Edit the constants at the top of `generate.py` (limits, tolerance, dates, personas, scale) or the Markdown policy sources in `content/policies/` (`{{MANAGER_LIMIT}}`-style placeholders are filled from the same constants), then re-run both scripts. A change to the data changes the answer key, so re-baseline any agent evals built on it.
