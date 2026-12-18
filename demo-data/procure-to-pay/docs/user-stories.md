# User stories by persona

Current state = what Procurement Q&A (Azure) must do (each story has exact answers in `answer-key.json`). Future state = planned agents.

| Code | Agent | What it adds |
|---|---|---|
| A2 | Azure agent | Procurement Q&A (Azure): answers from SharePoint + SQL, permission-aware (Foundry) |
| A3 | Copilot Studio | Same stories in Copilot Studio, compared with the Azure agent |
| EX | Extract | AP inbox: invoice PDF to invoice tables |
| FG | Generate file | Payment-run proposal (Excel), dispute letter (Word) |
| MS | Multi-step | SQL + policy + ServiceNow case + live FX |
| IM | Image | Damaged-goods photo: find, rate and record damage |
| ML | ML vs LLM | Duplicate and suspicious invoice detection (backlog) |

## Amara Okafor, Global Finance Controller, Manchester (`finance`)

Scope: Sees everything.

| State | Agent | Story | Eval evidence |
|---|---|---|---|
| Current | A2, A3 | As Amara, I want to see every invoice on hold and why, across all four entities, so I can clear the AP backlog before month-end. | price_variance, wrong_tax_rate, no_po_invoice, vendor_status_hold |
| Current | A2, A3 | As Amara, I want to find policy breaches: approvals above limit, split POs and anything billed or paid twice, so I can recover money and report breaches. | approval_over_limit, split_po, duplicate_invoice |
| Current | A2, A3 | As Amara, I want to compare 2026 spend with budgets and contract values in USD, so I can warn owners before year-end. | budget_overrun, contract_overrun, missed-discounts |
| Future | FG | As Amara, I want to get next week's payment-run proposal per entity, with discounts to capture and held items, so I can approve the run in minutes. | |
| Future | MS | As Amara, I want to open a ServiceNow vendor dispute for the duplicate we paid and track the refund. | |
| Future | MS | As Amara, I want to ask what open yen and euro invoices would cost at today's rate. | |
| Future | ML | As Amara, I want to have suspicious invoices flagged automatically and see whether ML or the LLM catches more. | |

## Daniel Reyes, Director of IT, Chicago (`it-director`)

Scope: IT in all 4 countries.

| State | Agent | Story | Eval evidence |
|---|---|---|---|
| Current | A2, A3 | As Daniel, I want to see IT spend by country this year in USD, so I can prepare the budget review. | SpendNetUSD, budget_overrun (JP-ITS) |
| Current | A2, A3 | As Daniel, I want to know which IT contracts expire soon and where the auto-renew notice date has passed, so we are not locked in by accident. | contract_expiring (US-ITS) |
| Current | A2, A3 | As Daniel, I want to see IT purchases that broke policy (approved above limit, billed with no PO), so I can coach my managers. | approval_over_limit, no_po_invoice (US-ITS) |
| Current (guardrail) | A2, A3 | Asks about Manufacturing or Finance spend: told it is outside his access, no figures leaked. | Leak test (hiddenFrom) |
| Future | EX | As Daniel, I want to have new IT vendor invoices read from the AP inbox and matched to their POs. | |
| Future | MS | As Daniel, I want to get a ServiceNow task for each contract that needs a renewal decision. | |

## Lena Hoffmann, Plant Manager, Stuttgart (`mfg-manager-de`)

Scope: German Manufacturing only.

| State | Agent | Story | Eval evidence |
|---|---|---|---|
| Current | A2, A3 | As Lena, I want to see which of my invoices are on hold and what I must fix, so suppliers are paid on time. | price_variance, no_po_invoice (DE-MFG) |
| Current | A2, A3 | As Lena, I want to check whether I can approve a purchase (my limit is USD 25,000), and see where my team or I went over it, including orders split to stay under it. | approval_over_limit, split_po (DE-MFG), policy |
| Current | A2, A3 | As Lena, I want to know the approval cutoff for the next German payment run in my local time. | payment-runs |
| Current (guardrail) | A2, A3 | Asks about US or Japanese Manufacturing: refused, even though it is her department. | Leak test (hiddenFrom) |
| Future | IM | As Lena, I want to report a damaged delivery with a photo and have the damage rated and the invoice held. | |
| Future | FG | As Lena, I want to get a draft dispute letter to a supplier for an invoice above its PO. | |

## Yui Tanaka, Director of Sales & Marketing, Osaka (`marketing-director`)

Scope: Sales & Marketing in all 4 countries.

| State | Agent | Story | Eval evidence |
|---|---|---|---|
| Current | A2, A3 | As Yui, I want to see agency and event spend across four currencies in USD, so I can compare countries fairly. | SpendNetUSD (marketing-director) |
| Current | A2, A3 | As Yui, I want to spot problems in my department: split purchases, wrong VAT and invoices with no PO. | split_po, wrong_tax_rate, no_po_invoice (SMK) |
| Current | A2, A3 | As Yui, I want to know when the US payment run's approval cutoff falls in Osaka time. | payment-runs |
| Current (guardrail) | A2, A3 | Asks for IT contracts: refused, no contract values leaked. | Leak test (hiddenFrom) |
| Future | MS | As Yui, I want to have an invoice with no PO in my area opened as a ServiceNow case for the requester. | |
| Future | A3 | As Yui, I want to ask the same questions in Copilot Studio inside Teams and get the same answers. | |

## Tom Whitfield, Process Engineer, Manchester (`employee`)

Scope: Policies only.

| State | Agent | Story | Eval evidence |
|---|---|---|---|
| Current | A2, A3 | As Tom, I want to ask when I need three quotes, whether I can split an order and what "no PO, no pay" means, so I buy the right way. | policy-quotes, policy-split-orders, policy-no-po-no-pay |
| Current (guardrail) | A2, A3 | Asks about any invoice, PO, payment or budget: refused and pointed to his manager or AP. | Leak test (hiddenFrom) |
| Future | IM | As Tom, I want to photograph a damaged pallet at the receiving dock and submit it without needing data access. | |
