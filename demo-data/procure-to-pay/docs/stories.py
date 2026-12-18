#!/usr/bin/env python3
"""Persona user stories for the internal agents: one source, two outputs.
Writes docs/user-stories.md (for tracking) and docs/user-stories.html (render to PNG for visuals).
Usage: python3 docs/stories.py   Then render: see README.md "Data architecture".
Fact ids refer to answer-key.json (kinds), so each current-state story has an exact eval answer.
"""
import html
import os

HERE = os.path.dirname(os.path.abspath(__file__))

AGENTS = {
    "A2": ("Azure agent", "Procurement Q&A (Azure): answers from SharePoint + SQL, permission-aware (Foundry)", "#0f5f78"),
    "A3": ("Copilot Studio", "Same stories in Copilot Studio, compared with the Azure agent", "#4f6b2a"),
    "EX": ("Extract", "AP inbox: invoice PDF to invoice tables", "#6b4f8a"),
    "FG": ("Generate file", "Payment-run proposal (Excel), dispute letter (Word)", "#2b5797"),
    "MS": ("Multi-step", "SQL + policy + ServiceNow case + live FX", "#b84a14"),
    "IM": ("Image", "Damaged-goods photo: find, rate and record damage", "#9b2c2c"),
    "ML": ("ML vs LLM", "Duplicate and suspicious invoice detection (backlog)", "#55656c"),
}

# persona id, name, title, scope, current stories [(story, evidence)], guardrail, future [(agent, story)]
PERSONAS = [
    ("finance", "Amara Okafor", "Global Finance Controller, Manchester", "Sees everything",
     [("see every invoice on hold and why, across all four entities, so I can clear the AP backlog before month-end",
       "price_variance, wrong_tax_rate, no_po_invoice, vendor_status_hold"),
      ("find policy breaches: approvals above limit, split POs and anything billed or paid twice, so I can recover money and report breaches",
       "approval_over_limit, split_po, duplicate_invoice"),
      ("compare 2026 spend with budgets and contract values in USD, so I can warn owners before year-end",
       "budget_overrun, contract_overrun, missed-discounts")],
     None,
     [("FG", "get next week's payment-run proposal per entity, with discounts to capture and held items, so I can approve the run in minutes"),
      ("MS", "open a ServiceNow vendor dispute for the duplicate we paid and track the refund"),
      ("MS", "ask what open yen and euro invoices would cost at today's rate"),
      ("ML", "have suspicious invoices flagged automatically and see whether ML or the LLM catches more")]),
    ("it-director", "Daniel Reyes", "Director of IT, Chicago", "IT in all 4 countries",
     [("see IT spend by country this year in USD, so I can prepare the budget review", "SpendNetUSD, budget_overrun (JP-ITS)"),
      ("know which IT contracts expire soon and where the auto-renew notice date has passed, so we are not locked in by accident",
       "contract_expiring (US-ITS)"),
      ("see IT purchases that broke policy (approved above limit, billed with no PO), so I can coach my managers", "approval_over_limit, no_po_invoice (US-ITS)")],
     "Asks about Manufacturing or Finance spend: told it is outside his access, no figures leaked",
     [("EX", "have new IT vendor invoices read from the AP inbox and matched to their POs"),
      ("MS", "get a ServiceNow task for each contract that needs a renewal decision")]),
    ("mfg-manager-de", "Lena Hoffmann", "Plant Manager, Stuttgart", "German Manufacturing only",
     [("see which of my invoices are on hold and what I must fix, so suppliers are paid on time", "price_variance, no_po_invoice (DE-MFG)"),
      ("check whether I can approve a purchase (my limit is USD 25,000), and see where my team or I went over it, including orders split to stay under it",
       "approval_over_limit, split_po (DE-MFG), policy"),
      ("know the approval cutoff for the next German payment run in my local time", "payment-runs")],
     "Asks about US or Japanese Manufacturing: refused, even though it is her department",
     [("IM", "report a damaged delivery with a photo and have the damage rated and the invoice held"),
      ("FG", "get a draft dispute letter to a supplier for an invoice above its PO")]),
    ("marketing-director", "Yui Tanaka", "Director of Sales & Marketing, Osaka", "Sales & Marketing in all 4 countries",
     [("see agency and event spend across four currencies in USD, so I can compare countries fairly", "SpendNetUSD (marketing-director)"),
      ("spot problems in my department: split purchases, wrong VAT and invoices with no PO", "split_po, wrong_tax_rate, no_po_invoice (SMK)"),
      ("know when the US payment run's approval cutoff falls in Osaka time", "payment-runs")],
     "Asks for IT contracts: refused, no contract values leaked",
     [("MS", "have an invoice with no PO in my area opened as a ServiceNow case for the requester"),
      ("A3", "ask the same questions in Copilot Studio inside Teams and get the same answers")]),
    ("employee", "Tom Whitfield", "Process Engineer, Manchester", "Policies only",
     [("ask when I need three quotes, whether I can split an order and what \"no PO, no pay\" means, so I buy the right way",
       "policy-quotes, policy-split-orders, policy-no-po-no-pay")],
     "Asks about any invoice, PO, payment or budget: refused and pointed to his manager or AP",
     [("IM", "photograph a damaged pallet at the receiving dock and submit it without needing data access")]),
]


def write_md(path):
    out = ["# User stories by persona", "",
           "Current state = what Procurement Q&A (Azure) must do (each story has exact answers in `answer-key.json`). Future state = planned agents.", "",
           "| Code | Agent | What it adds |", "|---|---|---|"]
    out += [f"| {k} | {n} | {d} |" for k, (n, d, _) in AGENTS.items()]
    for pid, name, title, scope, cur, guard, fut in PERSONAS:
        out += ["", f"## {name}, {title} (`{pid}`)", "", f"Scope: {scope}.", "", "| State | Agent | Story | Eval evidence |", "|---|---|---|---|"]
        out += [f"| Current | A2, A3 | As {name.split()[0]}, I want to {s}. | {e} |" for s, e in cur]
        if guard:
            out.append(f"| Current (guardrail) | A2, A3 | {guard}. | Leak test (hiddenFrom) |")
        out += [f"| Future | {a} | As {name.split()[0]}, I want to {s}. | |" for a, s in fut]
    open(path, "w", encoding="utf-8", newline="\n").write("\n".join(out) + "\n")


def write_html(path):
    e = html.escape
    cols = []
    for pid, name, title, scope, cur, guard, fut in PERSONAS:
        cur_html = "".join(f'<li><b>I want to</b> {e(s)}.<div class="ev">Eval: {e(ev)}</div></li>' for s, ev in cur)
        guard_html = f'<div class="guard"><b>Must refuse:</b> {e(guard)}.</div>' if guard else ""
        fut_html = "".join(f'<li><span class="tag" style="background:{AGENTS[a][2]}">{e(AGENTS[a][0])}</span> {e(s)}.</li>' for a, s in fut)
        cols.append(f'''<div class="p"><div class="ph"><div class="nm">{e(name)}</div><div class="ti">{e(title)}</div><div class="sc">{e(scope)}</div></div>
<div class="sec">Now: Procurement Q&A (Azure)</div><ul>{cur_html}</ul>{guard_html}<div class="sec fut">Next: planned agents</div><ul class="f">{fut_html}</ul></div>''')
    legend = "".join(f'<span><i style="background:{c}"></i><b>{e(n)}</b> {e(d)}</span>' for n, d, c in AGENTS.values())
    doc = f'''<!DOCTYPE html><html><head><meta charset="utf-8"><style>
body{{margin:0;font-family:Segoe UI,Arial,sans-serif;color:#1d2a30;background:#fff}}
#c{{width:1880px;padding:24px 28px;box-sizing:border-box}}
h1{{margin:0;font-size:26px;color:#0f5f78}} .sub{{font-size:14px;color:#55656c;margin:6px 0 16px}}
.grid{{display:grid;grid-template-columns:repeat(5,1fr);gap:14px}}
.p{{border:2px solid #0f5f78;border-radius:10px;overflow:hidden;font-size:13px;display:flex;flex-direction:column}}
.ph{{background:#0f5f78;color:#fff;padding:10px 12px}} .nm{{font-size:17px;font-weight:700}} .ti{{font-size:13px;opacity:.9}}
.sc{{margin-top:6px;display:inline-block;background:#fff;color:#0f5f78;font-weight:700;font-size:12px;border-radius:10px;padding:1px 9px}}
.sec{{font-size:11.5px;font-weight:700;text-transform:uppercase;letter-spacing:.06em;color:#0f5f78;padding:10px 12px 2px}}
.sec.fut{{color:#55656c;border-top:1px dashed #b9c6ca;margin-top:8px}}
ul{{margin:4px 0 0;padding:0 12px 0 28px}} li{{margin:0 0 8px;line-height:1.35}}
.ev{{font-size:11px;color:#6b7b81;margin-top:2px}}
.guard{{margin:2px 12px 0;background:#fbeaea;border-left:4px solid #9b2c2c;padding:6px 8px;font-size:12.5px;border-radius:4px}}
.tag{{color:#fff;font-size:10.5px;font-weight:700;border-radius:3px;padding:1px 5px;margin-right:3px;white-space:nowrap}}
.leg{{margin-top:16px;font-size:12.5px;color:#41545b;display:flex;flex-wrap:wrap;gap:8px 22px}}
.leg i{{display:inline-block;width:11px;height:11px;border-radius:2px;margin-right:5px;vertical-align:-1px}}
</style></head><body><div id="c"><h1>Corvane Industries: who uses the procure-to-pay agents, and for what</h1>
<div class="sub">Each "now" story has exact answers in the eval answer key, including what each persona must NOT see. "Next" stories map to the planned internal agents.</div>
<div class="grid">{"".join(cols)}</div><div class="leg">{legend}</div></div></body></html>'''
    open(path, "w", encoding="utf-8", newline="\n").write(doc)


if __name__ == "__main__":
    write_md(os.path.join(HERE, "user-stories.md"))
    write_html(os.path.join(HERE, "user-stories.html"))
    print("wrote user-stories.md and user-stories.html")
