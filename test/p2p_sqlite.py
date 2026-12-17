"""Test double for the P2P SQL database: the generated CSVs in SQLite, with row-level security emulated per
persona (same rules as security.sql), and the tools' T-SQL translated to SQLite. Lets the tools run offline
against the real demo data and the answer key. Amounts are floats here (decimal in Azure SQL), so compare
money with a cent of tolerance."""
import csv
import os
import re
import sqlite3
from decimal import Decimal

sqlite3.register_adapter(Decimal, float)

RLS = {  # table -> filter over the persona's visible cost centers (cc), mirroring p2p.PurchasingAccess
    "PurchaseOrder": "CostCenterId IN ({cc})",
    "PurchaseOrderLine": "PoId IN (SELECT PoId FROM PurchaseOrder WHERE CostCenterId IN ({cc}))",
    "GoodsReceipt": "PoId IN (SELECT PoId FROM PurchaseOrder WHERE CostCenterId IN ({cc}))",
    "Invoice": "CostCenterId IN ({cc})",
    "Payment": "InvoiceId IN (SELECT InvoiceId FROM Invoice WHERE CostCenterId IN ({cc}))",
    "Contract": "EntityId || '-' || DeptId IN ({cc})",
    "Budget": "CostCenterId IN ({cc})",
}


def _val(v):
    if v == "":
        return None
    if re.fullmatch(r"-?\d+", v):
        return int(v)
    if re.fullmatch(r"-?\d+\.\d+", v):
        return float(v)
    return v


def load_all(csv_dir):
    con = sqlite3.connect(":memory:")
    for f in sorted(os.listdir(csv_dir)):
        name = f[:-4]
        with open(os.path.join(csv_dir, f), newline="", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        cols = rows[0]
        con.execute(f"CREATE TABLE {name} ({', '.join(cols)})")
        con.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(cols))})", [[_val(v) for v in r] for r in rows[1:]])
    return con


def persona_db(src, scope):
    """A database as one persona sees it: schema 'p2p' holds the RLS-filtered copies."""
    con = sqlite3.connect(":memory:")
    con.execute("ATTACH DATABASE ':memory:' AS p2p")
    cc = ", ".join(f"'{c}'" for c in scope) or "''"
    tables = [r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    for t in tables:
        cols = [r[1] for r in src.execute(f"PRAGMA table_info({t})")]
        con.execute(f"CREATE TABLE p2p.{t} ({', '.join(cols)})")
    # copy full tables first so RLS sub-selects can refer to them, then filter
    for t in tables:
        rows = src.execute(f"SELECT * FROM {t}").fetchall()
        if rows:
            con.executemany(f"INSERT INTO p2p.{t} VALUES ({', '.join('?' * len(rows[0]))})", rows)
    full_po = src.execute("SELECT PoId, CostCenterId FROM PurchaseOrder").fetchall()
    full_inv = src.execute("SELECT InvoiceId, CostCenterId FROM Invoice").fetchall()
    con.execute("CREATE TEMP TABLE PurchaseOrder (PoId, CostCenterId)")
    con.executemany("INSERT INTO temp.PurchaseOrder VALUES (?, ?)", full_po)
    con.execute("CREATE TEMP TABLE Invoice (InvoiceId, CostCenterId)")
    con.executemany("INSERT INTO temp.Invoice VALUES (?, ?)", full_inv)
    for t, cond in RLS.items():
        con.execute(f"DELETE FROM p2p.{t} WHERE NOT ({cond.format(cc=cc)})")
    con.commit()
    return con


def translate(sql):
    sql = re.sub(r"OFFSET 0 ROWS FETCH NEXT (\S+) ROWS ONLY", r"LIMIT \1", sql)
    sql = re.sub(r"%\((\w+)\)s", r":\1", sql)
    return sql.replace("%%", "%")


class Cursor:
    """DB-API cursor that accepts the tools' T-SQL + pyformat params."""

    def __init__(self, con):
        self.cur = con.cursor()
        self.sql_seen = []

    def execute(self, sql, params=None):
        self.sql_seen.append(sql)
        self.cur.execute(translate(sql), params or {})

    @property
    def description(self):
        return self.cur.description

    def fetchall(self):
        return self.cur.fetchall()
