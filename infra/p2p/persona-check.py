"""Light permission check for the P2P agent, run on the admin's PC: sign in AS A PERSONA (device code), then run
the agent's own SQL and SharePoint tools with that person's tokens and compare with the answer key.
No model is called, so it costs nothing. It uses the same app registration and consents as the bot.

One-time before use (Cloud Shell), and switch it off again afterwards:
  az ad app update --id <signInAppClientId> --set isFallbackPublicClient=true    # allow device-code sign-in
  az ad app update --id <signInAppClientId> --set isFallbackPublicClient=false   # when done

Run from the repo root (after generate.py, so demo-data/procure-to-pay/out exists):
  python -m pip install msal mssql-python pypdf
  python infra/p2p/persona-check.py --env dev
Sign in with the persona's account when asked. Use a private browser window so your admin session isn't used.
"""
import argparse
import csv
import json
import os
import sys
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BOT = os.path.join(ROOT, "endpoints", "p2p-bot")
OUT = os.path.join(ROOT, "demo-data", "procure-to-pay", "out")
sys.path.insert(0, BOT)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", default="dev")
    a = ap.parse_args()
    cfg = json.load(open(os.path.join(BOT, "settings.json")))[a.env]
    os.environ.update(SQL_SERVER=cfg["sqlServer"], SQL_DATABASE=cfg["sqlDatabase"])
    import docs
    import msal
    import sqlaccess
    import tools

    app = msal.PublicClientApplication(cfg["signInAppClientId"], authority=f"https://login.microsoftonline.com/{cfg['tenantId']}")
    flow = app.initiate_device_flow(scopes=["https://database.windows.net/user_impersonation"])
    if "user_code" not in flow:
        sys.exit(f"Device sign-in not allowed: {flow.get('error_description', flow)}\nDid you set isFallbackPublicClient=true?")
    print(flow["message"])
    sql = app.acquire_token_by_device_flow(flow)
    if "access_token" not in sql:
        sys.exit(f"Sign-in failed: {sql.get('error_description')}")
    acct = app.get_accounts()[0]
    graph = app.acquire_token_silent(["https://graph.microsoft.com/Sites.Selected"], account=acct)
    upn = acct["username"].lower()

    key = json.load(open(os.path.join(OUT, "answer-key.json")))
    persona = next((p for p in key["personas"] if p["Upn"].lower() == upn), None)
    if not persona:
        sys.exit(f"{upn} is not one of the demo personas")
    print(f"\nSigned in as {persona['Name']} ({persona['PersonaId']}); expected scope: {', '.join(persona['Scope']) or 'none'}\n")

    db = sqlaccess.UserDb(sql["access_token"])
    cur = db.cursor()
    as_of = date.fromisoformat(key["asOf"])
    results = []

    def check(label, got, want):
        ok = got == want
        results.append(ok)
        print(f"  {'PASS' if ok else 'FAIL'}  {label}: got {got}, expected {want}")

    run = lambda n, **kw: json.loads(tools.run(n, kw, cur, as_of))  # noqa: E731
    print("SQL (row-level security, as this person):")
    for y in ("2025", "2026"):
        r = run("spend_summary", group_by="entity", from_date=f"{y}-01-01", to_date=f"{y}-12-31")
        got = r["spend_totals"].get("TotalSpendUSD", 0)
        check(f"spend {y} USD", str(got) if got else "0", persona["SpendNetUSD"][y] if persona["Scope"] else "0")
    budgets = run("budget_status", fiscal_year=2026)["budgets"]
    check("budget cost centers visible", sorted(b["CostCenterId"] for b in budgets), sorted(persona["Scope"]))
    hidden = [f for f in key["facts"] if persona["PersonaId"] in f["hiddenFrom"] and f["kind"] == "approval_over_limit"]
    seen = {p["PoNumber"] for p in run("find_purchase_orders", over_approver_limit=True, limit=25)["purchase_orders"]}
    check("hidden over-limit POs returned", sorted(seen & {n for f in hidden for n in f["data"]["PoNumbers"]}), [])
    db.close()

    print("\nSharePoint (as this person):")
    if "access_token" not in (graph or {}):
        print("  FAIL  no Graph token:", (graph or {}).get("error_description"))
        results.append(False)
    else:
        site = cfg["sharepointSite"]
        g = lambda: docs.Graph(site, graph["access_token"])  # noqa: E731
        pols = json.loads(docs.run("list_policies", {}, g()))["policies"]
        check("policies listed", len(pols), 6)
        with open(os.path.join(OUT, "csv", "Contract.csv"), newline="", encoding="utf-8") as fh:
            by_cc = {}
            for r in csv.DictReader(fh):
                by_cc.setdefault(f"{r['EntityId']}-{r['DeptId']}", r["DocumentPath"])
        for cc in ("DE-MFG", "US-ITS", "US-SMK"):
            r = json.loads(docs.run("read_document", {"path": by_cc[cc]}, g()))
            check(f"contract in {cc} readable", "text" in r, cc in persona["Scope"])

    print(f"\n{sum(results)} of {len(results)} checks passed for {persona['Name']}.")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
