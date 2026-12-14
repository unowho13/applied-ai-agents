#!/usr/bin/env python3
"""Checks a generated data set with plain SQL (SQLite over the CSVs), independently of the
generator's own bookkeeping: the answer key must match what a query finds in the data.
Usage: python3 validate.py [OUT_DIR]   (default: ./out). Exit code 1 if any check fails.
"""
import csv
import json
import os
import sqlite3
import sys
from decimal import Decimal, ROUND_HALF_UP

HERE = os.path.dirname(os.path.abspath(__file__))


def load(out):
    db = sqlite3.connect(":memory:")
    for name in sorted(os.listdir(os.path.join(out, "csv"))):
        t = name[:-4]
        with open(os.path.join(out, "csv", name), encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))
        cols = rows[0]
        db.execute(f"CREATE TABLE {t} ({', '.join(c + ' TEXT' for c in cols)})")
        db.executemany(f"INSERT INTO {t} VALUES ({', '.join('?' * len(cols))})", [[v if v != "" else None for v in r] for r in rows[1:]])
    return db


def D(x):
    return Decimal(x)


def checks(out):
    db = load(out)
    key = json.load(open(os.path.join(out, "answer-key.json"), encoding="utf-8"))
    facts = {}
    for f in key["facts"]:
        facts.setdefault(f["kind"], []).append(f)
    res = []

    def check(name, ok, detail=""):
        res.append((name, bool(ok), detail))

    one = lambda sql, *a: db.execute(sql, a).fetchall()
    fx = {(d, c): D(r) for d, c, r in one("SELECT RateDate, Currency, UnitsPerUSD FROM FxRate")}
    rate = lambda c, d: Decimal(1) if c == "USD" else fx[(d, c)]
    usd = lambda amt, c, d: (D(amt) / rate(c, d)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    # 1. every USD column = amount / corporate rate on the policy date
    bad = [i for i, n, c, d, u in one("SELECT InvoiceId, NetAmount, Currency, InvoiceDate, NetAmountUSD FROM Invoice") if usd(n, c, d) != D(u)]
    check("Invoice.NetAmountUSD uses the invoice-date rate", not bad, bad[:5])
    bad = [p for p, a, c, d, u in one("SELECT PoId, Amount, Currency, OrderDate, AmountUSD FROM PurchaseOrder") if usd(a, c, d) != D(u)]
    check("PurchaseOrder.AmountUSD uses the PO-date rate", not bad, bad[:5])
    bad = [p for p, a, c, d, u in one("SELECT PaymentId, Amount, Currency, PaymentRunDate, AmountUSD FROM Payment") if usd(a, c, d) != D(u)]
    check("Payment.AmountUSD uses the payment-date rate", not bad, bad[:5])

    # 2. PO lines add up; invoice gross = net + tax
    bad = one("""SELECT p.PoId FROM PurchaseOrder p JOIN PurchaseOrderLine l ON l.PoId = p.PoId GROUP BY p.PoId, p.Amount
                 HAVING ABS(SUM(CAST(l.LineAmount AS REAL)) - CAST(p.Amount AS REAL)) > 0.005""")
    check("PO amount = sum of its lines", not bad, bad[:5])
    bad = [i for i, n, t, g in one("SELECT InvoiceId, NetAmount, TaxAmount, GrossAmount FROM Invoice") if D(n) + D(t) != D(g)]
    check("Invoice gross = net + tax", not bad, bad[:5])

    # 3. approvals: approver limit below the PO's USD amount = exactly the planted breaches (split POs are each under the limit)
    found = {r[0] for r in one("""SELECT p.PoNumber FROM PurchaseOrder p JOIN Employee e ON e.EmployeeId = p.ApproverId
                                   WHERE e.ApprovalLimitUSD IS NOT NULL AND CAST(p.AmountUSD AS REAL) > CAST(e.ApprovalLimitUSD AS REAL)""")}
    planted = {n for f in facts["approval_over_limit"] for n in f["data"]["PoNumbers"]}
    check("Over-limit approvals found by SQL = planted", found == planted, sorted(found ^ planted))
    for f in facts["split_po"]:
        rows = one(f"SELECT RequesterId, VendorId, OrderDate, AmountUSD FROM PurchaseOrder WHERE PoNumber IN ({','.join('?' * len(f['data']['PoNumbers']))})",
                   *f["data"]["PoNumbers"])
        total = sum(D(r[3]) for r in rows)
        check(f"Split POs {f['id']}: same requester+vendor, each under limit, total as keyed",
              len({(r[0], r[1]) for r in rows}) == 1 and all(D(r[3]) < 25000 for r in rows) and total == D(f["data"]["TotalUSD"]) and total > 25000)

    # 4. three-way match: invoices above PO beyond tolerance = planted price variances, and on hold
    over = set()
    for i, po_amt, net, cur, d, st in one("""SELECT i.InvoiceId, p.Amount, i.NetAmount, i.Currency, i.InvoiceDate, i.Status FROM Invoice i
                                             JOIN PurchaseOrder p ON p.PoId = i.PoId WHERE i.HoldReason IS NULL OR i.HoldReason <> 'Possible duplicate'"""):
        excess = D(net) - D(po_amt)
        allowed = min(D(po_amt) * Decimal("0.02"), Decimal(1000) * rate(cur, d))
        if excess > allowed:
            over.add(int(i))
    planted = {f["data"]["InvoiceId"] for f in facts["price_variance"]}
    check("Invoices over match tolerance found by SQL = planted", over == planted, sorted(over ^ planted))

    # 5. tax: domestic standard-rated invoices at a non-standard rate = planted
    found = {int(r[0]) for r in one("""SELECT i.InvoiceId FROM Invoice i JOIN Entity e ON e.EntityId = i.EntityId
                                        WHERE i.TaxTreatment = 'Standard' AND CAST(i.TaxRate AS REAL) <> CAST(e.StandardRate AS REAL)""")}
    planted = {f["data"]["InvoiceId"] for f in facts["wrong_tax_rate"]}
    check("Wrong tax rates found by SQL = planted", found == planted, sorted(found ^ planted))

    # 6. duplicates: same vendor + same gross, number equal or with a suffix
    found = set()
    for a, b in one("""SELECT x.InvoiceId, y.InvoiceId FROM Invoice x JOIN Invoice y ON x.VendorId = y.VendorId AND x.GrossAmount = y.GrossAmount
                       AND CAST(x.InvoiceId AS INT) < CAST(y.InvoiceId AS INT)
                       AND (x.VendorInvoiceNumber = y.VendorInvoiceNumber OR y.VendorInvoiceNumber LIKE x.VendorInvoiceNumber || '-%')"""):
        found.add(int(b))
    planted = {f["data"]["InvoiceId"] for f in facts["duplicate_invoice"]}
    check("Duplicate invoices found by SQL = planted", found == planted, sorted(found ^ planted))
    paid_dups = [f for f in facts["duplicate_invoice"] if f["data"]["WasPaid"]]
    check("Exactly one duplicate was paid", len(paid_dups) == 1 and one("SELECT COUNT(*) FROM Payment WHERE InvoiceId = ?", str(paid_dups[0]["data"]["InvoiceId"]))[0][0] == 1)

    # 7. no PO in a non-exempt category = planted
    found = {int(r[0]) for r in one("SELECT InvoiceId FROM Invoice WHERE PoId IS NULL AND MatchStatus = 'No PO'")}
    exempt_ok = one("""SELECT COUNT(*) FROM Invoice i JOIN Vendor v ON v.VendorId = i.VendorId WHERE i.PoId IS NULL AND v.Category <> 'Utilities'
                       AND i.MatchStatus <> 'No PO'""")[0][0] == 0
    check("No-PO invoices found by SQL = planted; only utilities are exempt", found == {f["data"]["InvoiceId"] for f in facts["no_po_invoice"]} and exempt_ok)

    # 8. vendor status: invoices received on/after the vendor's hold/block date are on hold, and no PO was raised after it
    found = {int(r[0]) for r in one("""SELECT i.InvoiceId FROM Invoice i JOIN Vendor v ON v.VendorId = i.VendorId
                                        WHERE v.StatusDate IS NOT NULL AND i.ReceivedDate >= v.StatusDate AND i.PoId IS NOT NULL""")}
    planted = {f["data"]["InvoiceId"] for f in facts.get("vendor_status_hold", [])}
    check("Invoices from held/blocked vendors = planted (and at least 3)", found == planted and len(found) >= 3, sorted(found ^ planted))
    check("No PO raised to a vendor after it was put on hold/blocked",
          one("SELECT COUNT(*) FROM PurchaseOrder p JOIN Vendor v ON v.VendorId = p.VendorId WHERE v.StatusDate IS NOT NULL AND p.OrderDate >= v.StatusDate")[0][0] == 0)

    # 9. payments: held invoices unpaid, paid invoices paid once, amount = gross - discount, discount only on 2% terms
    check("On-hold invoices have no payment", one("SELECT COUNT(*) FROM Invoice i JOIN Payment p ON p.InvoiceId = i.InvoiceId WHERE i.Status = 'On hold'")[0][0] == 0)
    check("Every Paid invoice has exactly one payment",
          one("SELECT COUNT(*) FROM Invoice i WHERE i.Status = 'Paid' AND (SELECT COUNT(*) FROM Payment p WHERE p.InvoiceId = i.InvoiceId) <> 1")[0][0] == 0
          and one("SELECT COUNT(*) FROM Payment p JOIN Invoice i ON i.InvoiceId = p.InvoiceId WHERE i.Status <> 'Paid'")[0][0] == 0)
    rows = one("SELECT p.PaymentId, p.Amount, p.DiscountTaken, i.GrossAmount, i.PaymentTerms, p.PaymentRunDate, i.InvoiceDate FROM Payment p JOIN Invoice i ON i.InvoiceId = p.InvoiceId")
    bad = [r[0] for r in rows if D(r[1]) + D(r[2]) != D(r[3]) or (D(r[2]) != 0 and not r[4].startswith("2%"))]
    check("Payment = gross - discount; discounts only on 2%/14-day terms", not bad, bad[:5])
    from datetime import date
    bad = [r[0] for r in rows if D(r[2]) != 0 and (date.fromisoformat(r[5]) - date.fromisoformat(r[6])).days > 14]
    check("Discounts only taken when paid within 14 days", not bad, bad[:5])
    check("Payments only on/before the data's as-of date", one("SELECT MAX(PaymentRunDate) FROM Payment")[0][0] <= key["asOf"])

    # 10. persona totals = SQL sum over their scope
    for p in key["personas"]:
        for y, v in p["SpendNetUSD"].items():
            if not p["Scope"]:
                ok = v == "0"
            else:
                s = one(f"""SELECT NetAmountUSD FROM Invoice WHERE Status IN ('Paid','Approved') AND substr(InvoiceDate,1,4) = ?
                            AND CostCenterId IN ({','.join('?' * len(p['Scope']))})""", y, *p["Scope"])
                ok = sum((D(r[0]) for r in s), Decimal(0)) == D(v)
            check(f"Spend total for {p['PersonaId']} {y} matches SQL", ok)

    # 11. budgets and contracts as keyed
    for f in facts["budget_overrun"]:
        b = one("SELECT BudgetUSD FROM Budget WHERE CostCenterId = ? AND FiscalYear = '2026'", f["data"]["CostCenterId"])[0][0]
        s = one("SELECT NetAmountUSD FROM Invoice WHERE Status IN ('Paid','Approved') AND substr(InvoiceDate,1,4) = '2026' AND CostCenterId = ?", f["data"]["CostCenterId"])
        spend = sum((D(r[0]) for r in s), Decimal(0))
        check(f"Budget overrun {f['data']['CostCenterId']} matches SQL", spend > D(b) and spend == D(f["data"]["SpendYtdUSD"]))
    over = []
    for cid, cc_e, cc_d, vid, cur, val in one("SELECT ContractId, EntityId, DeptId, VendorId, Currency, AnnualValue FROM Contract"):
        s = one("""SELECT i.NetAmount FROM Invoice i JOIN PurchaseOrder p ON p.PoId = i.PoId WHERE p.ContractId = ? AND i.Status IN ('Paid','Approved')
                   AND substr(i.InvoiceDate,1,4) = '2026'""", cid)
        if sum((D(r[0]) for r in s), Decimal(0)) > D(val):
            over.append(cid)
    planted = sorted(f["data"]["ContractId"] for f in facts["contract_overrun"])
    check("Contracts over annual value in 2026 (contract currency) = planted", sorted(over) == planted, (over, planted))
    exp = sorted(r[0] for r in one("SELECT ContractId FROM Contract WHERE julianday(EndDate) - julianday(?) BETWEEN 0 AND 60", key["asOf"]))
    check("Contracts expiring within 60 days = planted", exp == sorted(f["data"]["ContractId"] for f in facts["contract_expiring"]), exp)

    # 12. permissions: employees never see data facts; finance sees everything; hidden facts name the right people
    data_facts = [f for f in key["facts"] if f["kind"] != "policy" and f["kind"] != "time_zones"]
    check("Finance sees every data fact", all("finance" in f["visibleTo"] for f in data_facts))
    check("Employee persona sees no data fact", all("employee" not in f["visibleTo"] for f in data_facts))
    for pid in ("it-director", "mfg-manager-de", "marketing-director"):
        vis = sum(pid in f["visibleTo"] for f in data_facts)
        hid = sum(pid in f["hiddenFrom"] for f in data_facts)
        check(f"{pid} has both visible ({vis}) and hidden ({hid}) facts for leak tests", vis >= 3 and hid >= 10)

    # 13. documents exist where the database says they are
    missing = [p for (p,) in one("SELECT DocumentPath FROM Invoice WHERE DocumentPath IS NOT NULL UNION ALL SELECT DocumentPath FROM Contract")
               if not os.path.isfile(os.path.join(out, "sharepoint", p))]
    check("Every DocumentPath file exists", not missing, missing[:3])
    planted_inv = {f["data"]["InvoiceId"] for f in key["facts"] if isinstance(f["data"], dict) and "InvoiceId" in f["data"]}
    no_doc = [i for i in planted_inv if one("SELECT DocumentPath FROM Invoice WHERE InvoiceId = ?", str(i))[0][0] is None]
    check("Every planted invoice has a PDF", not no_doc, no_doc[:5])
    return res


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "out")
    res = checks(out)
    for name, ok, detail in res:
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  {detail}" if not ok and detail else ""))
    failed = sum(not ok for _, ok, _ in res)
    print(f"\n{len(res) - failed}/{len(res)} checks passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
