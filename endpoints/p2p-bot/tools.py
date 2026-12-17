"""Fixed, read-only tools the model may call. There is no free-form SQL: every query is written here, every
filter is validated (enums, dates, lengths, limits) and bound as a parameter.

Access control is NOT done here. Each query runs on a connection that carries the signed-in user's own token,
so Azure SQL row-level security decides which purchase orders, invoices, payments, contracts and budgets the
user can see. One extra rule lives in this file: vendor lookups only return vendors that appear in rows the user
can already see, so "does vendor X exist?" can't reveal anything (the Vendor table itself has no RLS yet).

SQL uses the pyformat parameter style (%(name)s) of mssql-python. Unit tests run the same SQL on SQLite.
"""
import json
import re
from datetime import date, timedelta
from decimal import Decimal

MAX_ROWS = 25
DEFAULT_ROWS = 10
SPEND_STATUSES = ("Approved", "Paid")  # spend = net amount (excl. tax) of approved or paid invoices, USD at invoice date

PO_STATUS = ("Open", "Closed")
INVOICE_STATUS = ("Approved", "Paid", "On hold")
HOLD_REASONS = ("Price variance above tolerance", "Incorrect tax rate", "Possible duplicate", "No purchase order",
                "Vendor on hold or blocked")
MATCH_STATUS = ("Matched", "No PO", "No PO (exempt)")
ENTITIES = ("US", "UK", "DE", "JP")
DEPTS = ("FAC", "FIN", "HRS", "ITS", "MFG", "RND", "SMK")
CURRENCIES = ("USD", "GBP", "EUR", "JPY")
GROUP_BY = {"vendor": "v.Name", "cost_center": "i.CostCenterId", "department": "d.Name", "entity": "i.EntityId",
            "category": "v.Category", "month": "SUBSTRING(CAST(i.InvoiceDate AS varchar(10)), 1, 7)"}


class ToolError(ValueError):
    """A bad argument. The message goes back to the model so it can correct the call."""


# ---------------------------------------------------------------- argument checks
def _text(args, key, maxlen=60):
    v = args.get(key)
    if v is None or v == "":
        return None
    if not isinstance(v, str):
        raise ToolError(f"{key} must be text")
    v = " ".join(v.split())
    if len(v) > maxlen:
        raise ToolError(f"{key} is too long (max {maxlen} characters)")
    return v


def _like(v):
    """Contains-match pattern with LIKE wildcards escaped."""
    return "%" + re.sub(r"([\\%_\[])", r"\\\1", v) + "%"


def _enum(args, key, allowed):
    v = args.get(key)
    if v is None or v == "":
        return None
    for a in allowed:
        if isinstance(v, str) and v.strip().lower() == a.lower():
            return a
    raise ToolError(f"{key} must be one of: {', '.join(allowed)}")


def _code(args, key, pattern, example):
    v = _text(args, key, 20)
    if v is None:
        return None
    v = v.upper()
    if not re.fullmatch(pattern, v):
        raise ToolError(f"{key} looks wrong (example: {example})")
    return v


def _date(args, key):
    v = args.get(key)
    if v is None or v == "":
        return None
    try:
        return date.fromisoformat(str(v)).isoformat()
    except ValueError:
        raise ToolError(f"{key} must be a date like 2026-03-31") from None


def _num(args, key, lo=0, hi=10**12):
    v = args.get(key)
    if v is None or v == "":
        return None
    try:
        d = Decimal(str(v))
    except Exception:
        raise ToolError(f"{key} must be a number") from None
    if not (lo <= d <= hi):
        raise ToolError(f"{key} must be between {lo} and {hi}")
    return d


def _int(args, key, lo, hi, default=None):
    v = args.get(key)
    if v is None or v == "":
        return default
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ToolError(f"{key} must be a whole number") from None
    if not (lo <= n <= hi):
        raise ToolError(f"{key} must be between {lo} and {hi}")
    return n


def _bool(args, key):
    v = args.get(key)
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return v
    if str(v).lower() in ("true", "yes", "1"):
        return True
    if str(v).lower() in ("false", "no", "0"):
        return False
    raise ToolError(f"{key} must be true or false")


def _limit(args):
    return _int(args, "limit", 1, MAX_ROWS, DEFAULT_ROWS)


class Where:
    def __init__(self):
        self.parts, self.params = [], {}

    def add(self, cond, **params):
        self.parts.append(cond)
        self.params.update(params)

    def sql(self):
        return (" WHERE " + " AND ".join(self.parts)) if self.parts else ""


def _page(order, limit, params):
    params["limit"] = limit
    return f" ORDER BY {order} OFFSET 0 ROWS FETCH NEXT %(limit)s ROWS ONLY"


# ---------------------------------------------------------------- tools
def find_purchase_orders(a, as_of):
    w = Where()
    if (v := _code(a, "po_number", r"PO-[A-Z]{2}-\d{4}-\d{6}", "PO-US-2026-101434")):
        w.add("p.PoNumber = %(po)s", po=v)
    if (v := _text(a, "vendor")):
        w.add("v.Name LIKE %(vendor)s ESCAPE '\\'", vendor=_like(v))
    if (v := _code(a, "cost_center", r"(US|UK|DE|JP)-[A-Z]{3}", "DE-MFG")):
        w.add("p.CostCenterId = %(cc)s", cc=v)
    if (v := _enum(a, "entity", ENTITIES)):
        w.add("p.EntityId = %(ent)s", ent=v)
    if (v := _text(a, "category")):
        w.add("p.Category LIKE %(cat)s ESCAPE '\\'", cat=_like(v))
    if (v := _enum(a, "status", PO_STATUS)):
        w.add("p.Status = %(st)s", st=v)
    if (v := _date(a, "from_date")):
        w.add("p.OrderDate >= %(d0)s", d0=v)
    if (v := _date(a, "to_date")):
        w.add("p.OrderDate <= %(d1)s", d1=v)
    if (v := _num(a, "min_amount_usd")) is not None:
        w.add("p.AmountUSD >= %(min)s", min=v)
    if (v := _num(a, "max_amount_usd")) is not None:
        w.add("p.AmountUSD <= %(max)s", max=v)
    if _bool(a, "over_approver_limit"):
        w.add("ap.ApprovalLimitUSD IS NOT NULL AND p.AmountUSD > ap.ApprovalLimitUSD")
    order = {"largest": "p.AmountUSD DESC, p.PoId", "oldest": "p.OrderDate, p.PoId"}.get(a.get("sort"), "p.OrderDate DESC, p.PoId DESC")
    sql = ("SELECT p.PoNumber, p.OrderDate, p.ApprovedDate, p.EntityId, p.CostCenterId, v.Name AS Vendor, p.Category,"
           " p.Currency, p.Amount, p.AmountUSD, p.Status, p.ContractId,"
           " CONCAT(rq.FirstName, ' ', rq.LastName) AS Requester, CONCAT(ap.FirstName, ' ', ap.LastName) AS Approver,"
           " ap.Role AS ApproverRole, ap.ApprovalLimitUSD AS ApproverLimitUSD,"
           " COUNT(*) OVER () AS TotalMatches, SUM(p.AmountUSD) OVER () AS TotalAmountUSD"
           " FROM p2p.PurchaseOrder p JOIN p2p.Vendor v ON v.VendorId = p.VendorId"
           " JOIN p2p.Employee rq ON rq.EmployeeId = p.RequesterId JOIN p2p.Employee ap ON ap.EmployeeId = p.ApproverId"
           + w.sql())
    sql += _page(order, _limit(a), w.params)
    return [("purchase_orders", sql, w.params)]


def get_purchase_order(a, as_of):
    po = _code(a, "po_number", r"PO-[A-Z]{2}-\d{4}-\d{6}", "PO-US-2026-101434")
    if not po:
        raise ToolError("po_number is required")
    p = {"po": po}
    head = find_purchase_orders({"po_number": po, "limit": 1}, as_of)[0]
    return [
        head,
        ("lines", "SELECT l.LineNumber, l.Description, l.Unit, l.Quantity, l.UnitPrice, l.LineAmount FROM p2p.PurchaseOrderLine l"
                  " JOIN p2p.PurchaseOrder p ON p.PoId = l.PoId WHERE p.PoNumber = %(po)s ORDER BY l.LineNumber", p),
        ("goods_receipts", "SELECT g.ReceiptId, g.ReceiptDate, g.Currency, g.AmountReceived FROM p2p.GoodsReceipt g"
                           " JOIN p2p.PurchaseOrder p ON p.PoId = g.PoId WHERE p.PoNumber = %(po)s ORDER BY g.ReceiptDate", p),
        ("invoices", "SELECT i.VendorInvoiceNumber, i.InvoiceDate, i.Currency, i.NetAmount, i.TaxAmount, i.GrossAmount, i.Status, i.HoldReason"
                     " FROM p2p.Invoice i JOIN p2p.PurchaseOrder p ON p.PoId = i.PoId WHERE p.PoNumber = %(po)s ORDER BY i.InvoiceDate", p),
        ("payments", "SELECT i.VendorInvoiceNumber, y.PaymentRunDate, y.Currency, y.Amount, y.DiscountTaken, y.AmountUSD, y.DaysLate"
                     " FROM p2p.Payment y JOIN p2p.Invoice i ON i.InvoiceId = y.InvoiceId JOIN p2p.PurchaseOrder p ON p.PoId = i.PoId"
                     " WHERE p.PoNumber = %(po)s ORDER BY y.PaymentRunDate", p),
    ]


def find_invoices(a, as_of):
    w = Where()
    if (v := _text(a, "invoice_number", 30)):
        w.add("i.VendorInvoiceNumber LIKE %(num)s ESCAPE '\\'", num=_like(v))
    if (v := _code(a, "po_number", r"PO-[A-Z]{2}-\d{4}-\d{6}", "PO-US-2026-101434")):
        w.add("p.PoNumber = %(po)s", po=v)
    if (v := _text(a, "vendor")):
        w.add("v.Name LIKE %(vendor)s ESCAPE '\\'", vendor=_like(v))
    if (v := _code(a, "cost_center", r"(US|UK|DE|JP)-[A-Z]{3}", "DE-MFG")):
        w.add("i.CostCenterId = %(cc)s", cc=v)
    if (v := _enum(a, "entity", ENTITIES)):
        w.add("i.EntityId = %(ent)s", ent=v)
    if (v := _enum(a, "status", INVOICE_STATUS)):
        w.add("i.Status = %(st)s", st=v)
    if (v := _enum(a, "hold_reason", HOLD_REASONS)):
        w.add("i.HoldReason = %(hr)s", hr=v)
    if (v := _enum(a, "match_status", MATCH_STATUS)):
        w.add("i.MatchStatus = %(ms)s", ms=v)
    if (v := _date(a, "from_date")):
        w.add("i.InvoiceDate >= %(d0)s", d0=v)
    if (v := _date(a, "to_date")):
        w.add("i.InvoiceDate <= %(d1)s", d1=v)
    if (v := _num(a, "min_amount_usd")) is not None:
        w.add("i.NetAmountUSD >= %(min)s", min=v)
    if _bool(a, "tax_rate_differs_from_standard"):
        w.add("i.TaxTreatment = 'Standard' AND i.TaxRate <> e.StandardRate")
    if _bool(a, "missing_registration_number"):
        w.add("i.RegistrationNumberShown = 0")
    if _bool(a, "unpaid_past_due"):
        w.add("i.Status <> 'Paid' AND i.DueDate < %(asof)s", asof=as_of.isoformat())
    order = {"largest": "i.NetAmountUSD DESC, i.InvoiceId", "oldest": "i.InvoiceDate, i.InvoiceId"}.get(a.get("sort"), "i.InvoiceDate DESC, i.InvoiceId DESC")
    sql = ("SELECT i.VendorInvoiceNumber, v.Name AS Vendor, v.Status AS VendorStatus, i.EntityId, i.CostCenterId, p.PoNumber,"
           " p.Currency AS PoCurrency, p.Amount AS PoAmount, i.InvoiceDate, i.DueDate, i.PaymentTerms, i.Currency, i.NetAmount,"
           " i.TaxTreatment, i.TaxRate, e.StandardRate AS EntityStandardTaxRate, i.TaxAmount, i.GrossAmount, i.NetAmountUSD,"
           " i.RegistrationNumberShown, i.MatchStatus, i.Status, i.HoldReason, i.ScheduledPayDate, i.DocumentPath,"
           " COUNT(*) OVER () AS TotalMatches, SUM(i.NetAmountUSD) OVER () AS TotalNetAmountUSD"
           " FROM p2p.Invoice i JOIN p2p.Vendor v ON v.VendorId = i.VendorId JOIN p2p.Entity e ON e.EntityId = i.EntityId"
           " LEFT JOIN p2p.PurchaseOrder p ON p.PoId = i.PoId" + w.sql())
    sql += _page(order, _limit(a), w.params)
    return [("invoices", sql, w.params)]


def find_payments(a, as_of):
    w = Where()
    if (v := _text(a, "vendor")):
        w.add("v.Name LIKE %(vendor)s ESCAPE '\\'", vendor=_like(v))
    if (v := _text(a, "invoice_number", 30)):
        w.add("i.VendorInvoiceNumber LIKE %(num)s ESCAPE '\\'", num=_like(v))
    if (v := _code(a, "cost_center", r"(US|UK|DE|JP)-[A-Z]{3}", "DE-MFG")):
        w.add("i.CostCenterId = %(cc)s", cc=v)
    if (v := _enum(a, "entity", ENTITIES)):
        w.add("y.EntityId = %(ent)s", ent=v)
    if (v := _date(a, "from_date")):
        w.add("y.PaymentRunDate >= %(d0)s", d0=v)
    if (v := _date(a, "to_date")):
        w.add("y.PaymentRunDate <= %(d1)s", d1=v)
    if _bool(a, "late_only"):
        w.add("y.DaysLate > 0")
    if (fy := _int(a, "invoice_year", 2025, 2026)):
        w.add("i.InvoiceDate >= %(iy0)s AND i.InvoiceDate <= %(iy1)s", iy0=f"{fy}-01-01", iy1=f"{fy}-12-31")
    missed = _bool(a, "early_payment_discount_missed")
    if missed:
        w.add("i.PaymentTerms LIKE '2%%' AND y.DiscountTaken = 0")
    order = {"largest": "y.AmountUSD DESC, y.PaymentId", "most_late": "y.DaysLate DESC, y.PaymentId"}.get(a.get("sort"), "y.PaymentRunDate DESC, y.PaymentId DESC")
    frm = " FROM p2p.Payment y JOIN p2p.Invoice i ON i.InvoiceId = y.InvoiceId JOIN p2p.Vendor v ON v.VendorId = i.VendorId" + w.sql()
    # GrossUSDAtInvoiceRate vs AmountUSD (paid, at the payment-date rate) shows the realized FX gain or loss.
    sql = ("SELECT i.VendorInvoiceNumber, v.Name AS Vendor, i.CostCenterId, i.InvoiceDate, i.PaymentTerms, i.DueDate, i.Currency AS InvoiceCurrency,"
           " i.GrossAmount AS InvoiceGross, i.FxRateUnitsPerUSD AS InvoiceFxRate, ROUND(i.GrossAmount / i.FxRateUnitsPerUSD, 2) AS GrossUSDAtInvoiceRate,"
           " y.PaymentRunDate, y.Method, y.Currency, y.Amount, y.DiscountTaken, y.FxRateUnitsPerUSD, y.AmountUSD, y.DaysLate,"
           " COUNT(*) OVER () AS TotalMatches, SUM(y.AmountUSD) OVER () AS TotalAmountUSD" + frm)
    params = dict(w.params)
    sql += _page(order, _limit(a), params)
    plan = [("payments", sql, params)]
    if missed:  # 2% of the gross amount, in the invoice currency, totalled per currency
        plan.append(("discount_missed_by_currency", "SELECT i.Currency, COUNT(*) AS Invoices,"
                     " SUM(ROUND(i.GrossAmount * 0.02, CASE WHEN i.Currency = 'JPY' THEN 0 ELSE 2 END)) AS DiscountMissed"
                     + frm + " GROUP BY i.Currency ORDER BY i.Currency", w.params))
    return plan


def spend_summary(a, as_of):
    g = _enum(a, "group_by", tuple(GROUP_BY))
    if not g:
        raise ToolError(f"group_by is required: one of {', '.join(GROUP_BY)}")
    w = Where()
    w.add("i.Status IN ('Approved', 'Paid')")
    d0, d1 = _date(a, "from_date"), _date(a, "to_date")
    if not (d0 and d1):
        raise ToolError("from_date and to_date are required (invoice dates)")
    w.add("i.InvoiceDate >= %(d0)s AND i.InvoiceDate <= %(d1)s", d0=d0, d1=d1)
    if (v := _text(a, "vendor")):
        w.add("v.Name LIKE %(vendor)s ESCAPE '\\'", vendor=_like(v))
    if (v := _code(a, "cost_center", r"(US|UK|DE|JP)-[A-Z]{3}", "DE-MFG")):
        w.add("i.CostCenterId = %(cc)s", cc=v)
    if (v := _enum(a, "entity", ENTITIES)):
        w.add("i.EntityId = %(ent)s", ent=v)
    if (v := _enum(a, "department", DEPTS)):
        w.add("c.DeptId = %(dept)s", dept=v)
    if (v := _text(a, "category")):
        w.add("v.Category LIKE %(cat)s ESCAPE '\\'", cat=_like(v))
    top = _int(a, "top", 1, MAX_ROWS, MAX_ROWS)
    key = GROUP_BY[g]
    order = "GroupKey" if g == "month" else "SpendUSD DESC, GroupKey"
    sql = (f"SELECT {key} AS GroupKey, SUM(i.NetAmountUSD) AS SpendUSD, COUNT(*) AS Invoices,"
           " COUNT(*) OVER () AS Groups, SUM(SUM(i.NetAmountUSD)) OVER () AS TotalSpendUSD, SUM(COUNT(*)) OVER () AS TotalInvoices"
           " FROM p2p.Invoice i JOIN p2p.Vendor v ON v.VendorId = i.VendorId JOIN p2p.CostCenter c ON c.CostCenterId = i.CostCenterId"
           f" JOIN p2p.Department d ON d.DeptId = c.DeptId{w.sql()} GROUP BY {key}")
    sql += _page(order, top, w.params)
    return [("spend", sql, w.params)]


def budget_status(a, as_of):
    fy = _int(a, "fiscal_year", 2025, 2026)
    if not fy:
        raise ToolError("fiscal_year is required (2025 or 2026)")
    w = Where()
    w.add("b.FiscalYear = %(fy)s", fy=fy)
    if (v := _code(a, "cost_center", r"(US|UK|DE|JP)-[A-Z]{3}", "DE-MFG")):
        w.add("b.CostCenterId = %(cc)s", cc=v)
    w.params.update(y0=f"{fy}-01-01", y1=f"{fy}-12-31")
    sql = ("SELECT b.CostCenterId, c.Name AS CostCenter, b.FiscalYear, b.Currency, b.BudgetLocal, b.BudgetUSD,"
           " COALESCE(s.SpendUSD, 0) AS SpendUSD, b.BudgetUSD - COALESCE(s.SpendUSD, 0) AS RemainingUSD,"
           " CASE WHEN COALESCE(s.SpendUSD, 0) > b.BudgetUSD THEN 1 ELSE 0 END AS OverBudget"
           " FROM p2p.Budget b JOIN p2p.CostCenter c ON c.CostCenterId = b.CostCenterId"
           " LEFT JOIN (SELECT CostCenterId, SUM(NetAmountUSD) AS SpendUSD FROM p2p.Invoice"
           "  WHERE Status IN ('Approved', 'Paid') AND InvoiceDate >= %(y0)s AND InvoiceDate <= %(y1)s GROUP BY CostCenterId) s"
           " ON s.CostCenterId = b.CostCenterId" + w.sql())
    sql += _page("b.CostCenterId", MAX_ROWS + 3, w.params)
    return [("budgets", sql, w.params)]


def find_contracts(a, as_of):
    w = Where()
    if (v := _text(a, "contract_id", 12)):
        w.add("k.ContractId = %(cid)s", cid=v.upper())
    if (v := _text(a, "vendor")):
        w.add("v.Name LIKE %(vendor)s ESCAPE '\\'", vendor=_like(v))
    if (v := _enum(a, "entity", ENTITIES)):
        w.add("k.EntityId = %(ent)s", ent=v)
    if (v := _enum(a, "department", DEPTS)):
        w.add("k.DeptId = %(dept)s", dept=v)
    if (n := _int(a, "expiring_within_days", 0, 1000)) is not None:
        w.add("k.EndDate >= %(asof)s AND k.EndDate <= %(until)s", asof=as_of.isoformat(), until=(as_of + timedelta(days=n)).isoformat())
    if (v := _bool(a, "auto_renew")) is not None:
        w.add("k.AutoRenew = %(ar)s", ar=1 if v else 0)
    fy = _int(a, "spend_year", 2025, 2026, as_of.year)
    if _bool(a, "over_annual_value"):
        w.add("COALESCE(s.SpendUSD, 0) > k.AnnualValue / COALESCE(fx.UnitsPerUSD, 1)")
    w.params.update(y0=f"{fy}-01-01", y1=f"{fy}-12-31", fy0=f"{fy}-01-01")
    order = {"value": "k.AnnualValue DESC, k.ContractId"}.get(a.get("sort"), "k.EndDate, k.ContractId")
    # Spend against a contract = approved/paid invoices from that vendor to that entity in spend_year (rows the user can see).
    # The annual value is converted to USD at the first published rate of that year, so it compares with spend in USD.
    sql = ("SELECT k.ContractId, v.Name AS Vendor, k.EntityId, k.DeptId, k.Type, k.StartDate, k.EndDate, k.AutoRenew, k.NoticeDays,"
           " k.Currency, k.AnnualValue, k.PaymentTerms, k.PriceIncreaseCapPct, k.LiabilityCapMultiple, k.GoverningLaw, k.DocumentPath,"
           " %(fy0)s AS SpendYearStart, COALESCE(s.SpendUSD, 0) AS SpendInYearUSD,"
           " COUNT(*) OVER () AS TotalMatches"
           " FROM p2p.Contract k JOIN p2p.Vendor v ON v.VendorId = k.VendorId"
           " LEFT JOIN (SELECT VendorId, EntityId, SUM(NetAmountUSD) AS SpendUSD FROM p2p.Invoice"
           "  WHERE Status IN ('Approved', 'Paid') AND InvoiceDate >= %(y0)s AND InvoiceDate <= %(y1)s GROUP BY VendorId, EntityId) s"
           " ON s.VendorId = k.VendorId AND s.EntityId = k.EntityId"
           " LEFT JOIN p2p.FxRate fx ON fx.Currency = k.Currency AND fx.RateDate = (SELECT MIN(RateDate) FROM p2p.FxRate"
           "  WHERE Currency = k.Currency AND RateDate >= %(y0)s)" + w.sql())
    sql += _page(order, _limit(a), w.params)
    return [("contracts", sql, w.params)]


def find_vendors(a, as_of):
    w = Where()
    # Only vendors the user already has rows for (RLS-filtered POs, invoices or contracts).
    w.add("(EXISTS (SELECT 1 FROM p2p.PurchaseOrder p WHERE p.VendorId = v.VendorId)"
          " OR EXISTS (SELECT 1 FROM p2p.Invoice i WHERE i.VendorId = v.VendorId)"
          " OR EXISTS (SELECT 1 FROM p2p.Contract k WHERE k.VendorId = v.VendorId))")
    if (v := _text(a, "name")):
        w.add("v.Name LIKE %(name)s ESCAPE '\\'", name=_like(v))
    if (v := _enum(a, "country", ENTITIES)):
        w.add("v.CountryCode = %(cc)s", cc=v)
    if (v := _text(a, "category")):
        w.add("v.Category LIKE %(cat)s ESCAPE '\\'", cat=_like(v))
    if (v := _enum(a, "status", ("Active", "On hold", "Blocked"))):
        w.add("v.Status = %(st)s", st=v)
    sql = ("SELECT v.VendorId, v.Name, v.Country, v.City, v.Currency, v.Category, v.PaymentTerms, v.TaxId, v.Status, v.StatusReason,"
           " v.StatusDate, v.RiskRating, v.Preferred, COUNT(*) OVER () AS TotalMatches FROM p2p.Vendor v" + w.sql())
    sql += _page("v.Name", _limit(a), w.params)
    return [("vendors", sql, w.params)]


def fx_rate(a, as_of):
    cur = _enum(a, "currency", ("GBP", "EUR", "JPY"))
    if not cur:
        raise ToolError("currency is required: GBP, EUR or JPY (rates are units per 1 USD)")
    d = _date(a, "date") or as_of.isoformat()
    sql = ("SELECT RateDate, Currency, UnitsPerUSD, PublishedDate FROM p2p.FxRate WHERE Currency = %(cur)s AND RateDate <= %(d)s"
           " ORDER BY RateDate DESC OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY")
    return [("fx_rate", sql, {"cur": cur, "d": d})]


def company_entities(a, as_of):
    sql = ("SELECT EntityId, Name, Country, Currency, TimeZone, City, TaxName, StandardRate, PaymentRuns, PayMethod"
           " FROM p2p.Entity ORDER BY EntityId")
    return [("entities", sql, {})]


# Analysis tools: fetch the user's visible rows with a fixed query, then compute in Python.
def find_possible_split_pos(a, as_of):
    d0 = _date(a, "from_date") or f"{as_of.year}-01-01"
    d1 = _date(a, "to_date") or as_of.isoformat()
    sql = ("SELECT p.PoNumber, p.OrderDate, p.CostCenterId, p.RequesterId, CONCAT(rq.FirstName, ' ', rq.LastName) AS Requester,"
           " p.VendorId, v.Name AS Vendor, p.AmountUSD, ap.ApprovalLimitUSD AS ApproverLimitUSD,"
           " CONCAT(ap.FirstName, ' ', ap.LastName) AS Approver, ap.Role AS ApproverRole"
           " FROM p2p.PurchaseOrder p JOIN p2p.Vendor v ON v.VendorId = p.VendorId"
           " JOIN p2p.Employee rq ON rq.EmployeeId = p.RequesterId JOIN p2p.Employee ap ON ap.EmployeeId = p.ApproverId"
           " WHERE p.OrderDate >= %(d0)s AND p.OrderDate <= %(d1)s ORDER BY p.RequesterId, p.VendorId, p.OrderDate, p.PoId")
    return [("rows", sql, {"d0": d0, "d1": d1})], _split_pos


def _split_pos(rows, window_days=10):
    """Groups of POs from one requester to one vendor within window_days, each at or under the approver's limit,
    together above it (policy: orders for one need within 10 days are added together for approval)."""
    out, i = [], 0
    while i < len(rows):
        j = i
        while j + 1 < len(rows) and rows[j + 1]["RequesterId"] == rows[i]["RequesterId"] and rows[j + 1]["VendorId"] == rows[i]["VendorId"]:
            j += 1
        grp = rows[i:j + 1]
        for s in range(len(grp)):
            win = [r for r in grp[s:] if date.fromisoformat(str(r["OrderDate"])) - date.fromisoformat(str(grp[s]["OrderDate"])) <= timedelta(days=window_days)]
            lim = grp[s]["ApproverLimitUSD"]
            if len(win) >= 2 and lim is not None and all(Decimal(str(r["AmountUSD"])) <= Decimal(str(lim)) for r in win) \
                    and sum(Decimal(str(r["AmountUSD"])) for r in win) > Decimal(str(lim)):
                if not any(set(x["PoNumbers"]) >= {r["PoNumber"] for r in win} for x in out):
                    out.append({"Requester": win[0]["Requester"], "Vendor": win[0]["Vendor"], "CostCenterId": win[0]["CostCenterId"],
                                "PoNumbers": [r["PoNumber"] for r in win], "FirstOrder": str(win[0]["OrderDate"]),
                                "LastOrder": str(win[-1]["OrderDate"]), "TotalUSD": str(sum(Decimal(str(r["AmountUSD"])) for r in win)),
                                "Approver": win[0]["Approver"], "ApproverRole": win[0]["ApproverRole"], "ApproverLimitUSD": str(lim)})
        i = j + 1
    for x in out:
        x["TimesApproverLimit"] = str((Decimal(x["TotalUSD"]) / Decimal(x["ApproverLimitUSD"])).quantize(Decimal("0.01")))
    out.sort(key=lambda x: -Decimal(x["TimesApproverLimit"]))  # most suspicious first
    return {"possible_split_orders": out[:MAX_ROWS], "TotalMatches": len(out)}


def find_possible_duplicate_invoices(a, as_of):
    d0 = _date(a, "from_date") or "2025-01-01"
    d1 = _date(a, "to_date") or as_of.isoformat()
    sql = ("SELECT i.VendorInvoiceNumber, i.VendorId, v.Name AS Vendor, i.CostCenterId, i.InvoiceDate, i.Currency, i.GrossAmount,"
           " i.Status, i.HoldReason FROM p2p.Invoice i JOIN p2p.Vendor v ON v.VendorId = i.VendorId"
           " WHERE i.InvoiceDate >= %(d0)s AND i.InvoiceDate <= %(d1)s ORDER BY i.VendorId, i.InvoiceDate, i.InvoiceId")
    return [("rows", sql, {"d0": d0, "d1": d1})], _duplicates


def _norm_number(n):
    return re.sub(r"[^A-Z0-9]", "", re.sub(r"-\d{1,2}$", "", str(n).upper()))


def _duplicates(rows, window_days=21):
    """Same vendor and either the same invoice number (ignoring a -1 style suffix) or the same gross amount and
    currency within window_days (monthly fixed fees fall outside the window)."""
    out, seen = [], set()
    for k, r in enumerate(rows):
        for s in rows[k + 1:]:
            if s["VendorId"] != r["VendorId"]:
                break
            same_num = _norm_number(s["VendorInvoiceNumber"]) == _norm_number(r["VendorInvoiceNumber"])
            near = (date.fromisoformat(str(s["InvoiceDate"])) - date.fromisoformat(str(r["InvoiceDate"]))).days <= window_days
            same_amt = s["Currency"] == r["Currency"] and Decimal(str(s["GrossAmount"])) == Decimal(str(r["GrossAmount"]))
            if (same_num or (same_amt and near)) and (r["VendorInvoiceNumber"], s["VendorInvoiceNumber"]) not in seen:
                seen.add((r["VendorInvoiceNumber"], s["VendorInvoiceNumber"]))
                out.append({"Vendor": r["Vendor"], "CostCenterId": r["CostCenterId"], "Reason": "same invoice number" if same_num else "same amount",
                            "First": {k2: str(r[k2]) if r[k2] is not None else None for k2 in ("VendorInvoiceNumber", "InvoiceDate", "Currency", "GrossAmount", "Status", "HoldReason")},
                            "Second": {k2: str(s[k2]) if s[k2] is not None else None for k2 in ("VendorInvoiceNumber", "InvoiceDate", "Currency", "GrossAmount", "Status", "HoldReason")}})
    return {"possible_duplicates": out[:MAX_ROWS], "TotalMatches": len(out)}


# ---------------------------------------------------------------- model-facing schemas
def _p(desc, typ="string", **kw):
    return {"type": typ, "description": desc, **kw}


_D0, _D1 = _p("From date, YYYY-MM-DD (inclusive)"), _p("To date, YYYY-MM-DD (inclusive)")
_VENDOR = _p("Part of the vendor name")
_CC = _p("Cost center id like DE-MFG (entity + department)")
_ENT = _p("Company entity", enum=list(ENTITIES))
_DEPT = _p("Department code: FAC facilities, FIN finance, HRS HR, ITS IT, MFG manufacturing, RND R&D, SMK sales & marketing", enum=list(DEPTS))
_LIMIT = _p(f"Max rows to return (1-{MAX_ROWS}, default {DEFAULT_ROWS}). Totals cover all matches anyway.", "integer")

SPECS = {
    "find_purchase_orders": (find_purchase_orders, "Search purchase orders. Returns matching POs plus TotalMatches and TotalAmountUSD over ALL matches.", {
        "po_number": _p("Exact PO number like PO-US-2026-101434"), "vendor": _VENDOR, "cost_center": _CC, "entity": _ENT,
        "category": _p("Purchase category, e.g. Software"), "status": _p("PO status", enum=list(PO_STATUS)),
        "from_date": _D0, "to_date": _D1, "min_amount_usd": _p("Minimum PO amount in USD", "number"),
        "max_amount_usd": _p("Maximum PO amount in USD", "number"),
        "over_approver_limit": _p("Only POs whose USD amount is above the approver's own approval limit", "boolean"),
        "sort": _p("Order", enum=["newest", "oldest", "largest"]), "limit": _LIMIT}),
    "get_purchase_order": (get_purchase_order, "One purchase order with its lines, goods receipts, invoices and payments.", {
        "po_number": _p("Exact PO number like PO-US-2026-101434")}),
    "find_invoices": (find_invoices, "Search vendor invoices. Returns matches plus TotalMatches and TotalNetAmountUSD over ALL matches.", {
        "invoice_number": _p("Vendor invoice number or part of it"), "po_number": _p("Exact PO number"), "vendor": _VENDOR,
        "cost_center": _CC, "entity": _ENT, "status": _p("Invoice status", enum=list(INVOICE_STATUS)),
        "hold_reason": _p("Why an invoice is on hold", enum=list(HOLD_REASONS)),
        "match_status": _p("PO match status", enum=list(MATCH_STATUS)), "from_date": _D0, "to_date": _D1,
        "min_amount_usd": _p("Minimum net amount in USD", "number"),
        "tax_rate_differs_from_standard": _p("Only standard-rated invoices whose tax rate differs from the entity's standard rate", "boolean"),
        "missing_registration_number": _p("Only invoices that do not show the supplier's tax registration number", "boolean"),
        "unpaid_past_due": _p("Only invoices not yet paid whose due date has passed", "boolean"),
        "sort": _p("Order", enum=["newest", "oldest", "largest"]), "limit": _LIMIT}),
    "find_payments": (find_payments, "Search payments made to vendors. Returns matches plus TotalMatches and TotalAmountUSD over ALL matches.", {
        "vendor": _VENDOR, "invoice_number": _p("Vendor invoice number or part of it"), "cost_center": _CC, "entity": _ENT,
        "from_date": _p("From payment date, YYYY-MM-DD"), "to_date": _p("To payment date, YYYY-MM-DD"),
        "late_only": _p("Only payments made after the due date", "boolean"),
        "invoice_year": _p("Only invoices dated in this year (2025 or 2026)", "integer"),
        "early_payment_discount_missed": _p("Only invoices with early-payment discount terms (2%) paid without taking the discount; "
                                            "adds the missed discount totalled per currency", "boolean"),
        "sort": _p("Order", enum=["newest", "largest", "most_late"]), "limit": _LIMIT}),
    "spend_summary": (spend_summary, "Spend totals grouped one way. Spend = net amount excl. tax of approved or paid invoices, in USD at the "
                      "invoice-date rate, by invoice date. Returns groups plus TotalSpendUSD and TotalInvoices.", {
        "group_by": _p("How to group", enum=list(GROUP_BY)), "from_date": _p("From invoice date, YYYY-MM-DD (required)"),
        "to_date": _p("To invoice date, YYYY-MM-DD (required)"), "vendor": _VENDOR, "cost_center": _CC, "entity": _ENT,
        "department": _DEPT, "category": _p("Vendor category"), "top": _p(f"Max groups (1-{MAX_ROWS})", "integer")}),
    "budget_status": (budget_status, "Budget vs actual spend per cost center for a fiscal year (calendar year). Actual uses the spend definition.", {
        "fiscal_year": _p("2025 or 2026", "integer"), "cost_center": _CC}),
    "find_contracts": (find_contracts, "Search vendor contracts, with spend against each contract in spend_year (USD).", {
        "contract_id": _p("Contract id like CTR-DE-0001"), "vendor": _VENDOR, "entity": _ENT, "department": _DEPT,
        "expiring_within_days": _p("Only contracts ending within this many days from today", "integer"),
        "auto_renew": _p("Filter on auto-renewal", "boolean"), "spend_year": _p("Year for SpendInYearUSD (default this year)", "integer"),
        "over_annual_value": _p("Only contracts whose spend in spend_year is above the annual contract value", "boolean"),
        "sort": _p("Order", enum=["ending_soonest", "value"]), "limit": _LIMIT}),
    "find_vendors": (find_vendors, "Look up vendors you have purchasing records with: status (Active, On hold, Blocked), reason, risk, terms.", {
        "name": _p("Part of the vendor name"), "country": _p("Vendor country", enum=list(ENTITIES)), "category": _p("Vendor category"),
        "status": _p("Vendor status", enum=["Active", "On hold", "Blocked"]), "limit": _LIMIT}),
    "company_entities": (company_entities, "Corvane's legal entities: country, currency, time zone, tax name and standard rate, "
                         "payment run schedule and method.", {}),
    "fx_rate": (fx_rate, "Corporate FX rate (units of currency per 1 USD) on or before a date.", {
        "currency": _p("Currency", enum=["GBP", "EUR", "JPY"]), "date": _p("Date, YYYY-MM-DD (default today)")}),
    "find_possible_split_pos": (find_possible_split_pos, "Find groups of POs from one requester to one vendor within 10 days, each within the "
                                "approver's limit but together above it (possible split orders).", {"from_date": _D0, "to_date": _D1}),
    "find_possible_duplicate_invoices": (find_possible_duplicate_invoices, "Find invoice pairs from one vendor with the same invoice number, "
                                         "or the same amount within 21 days (possible duplicates).", {"from_date": _D0, "to_date": _D1}),
}


def model_tools():
    """Function-tool definitions for the Responses API."""
    return [{"type": "function", "name": n, "description": d,
             "parameters": {"type": "object", "properties": props, "additionalProperties": False}}
            for n, (_, d, props) in SPECS.items()]


# ---------------------------------------------------------------- execution
def _jsonable(v):
    if isinstance(v, Decimal):
        return format(v.normalize(), "f") if v == v.to_integral() else format(v, "f")
    if isinstance(v, date):
        return v.isoformat()
    return v


def _fetch(cur, sql, params):
    cur.execute(sql, params)
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


TOTAL_KEYS = ("TotalMatches", "TotalAmountUSD", "TotalNetAmountUSD", "Groups", "TotalSpendUSD", "TotalInvoices")


def run(name, args, cursor, as_of):
    """Run one tool. Returns a JSON string for the model (rows, with totals lifted out of the rows)."""
    if name not in SPECS:
        return json.dumps({"error": f"unknown tool {name}"})
    fn, _, props = SPECS[name]
    if not isinstance(args, dict):
        return json.dumps({"error": "arguments must be an object"})
    unknown = sorted(set(args) - set(props))
    if unknown:
        return json.dumps({"error": f"unknown argument(s): {', '.join(unknown)}"})
    try:
        plan = fn(args, as_of)
    except ToolError as e:
        return json.dumps({"error": str(e)})
    post = None
    if isinstance(plan, tuple):
        plan, post = plan
    out = {}
    for label, sql, params in plan:
        rows = [{k: _jsonable(v) for k, v in r.items()} for r in _fetch(cursor, sql, params)]
        totals = {}
        for r in rows:
            for k in TOTAL_KEYS:
                if k in r:
                    totals[k] = r.pop(k)
        if post:
            out.update(post(rows))
        else:
            out[label] = rows
            if totals:
                out[label + "_totals"] = totals
            elif not rows:
                out[label + "_totals"] = {"TotalMatches": 0}
    return json.dumps(out, default=str)
