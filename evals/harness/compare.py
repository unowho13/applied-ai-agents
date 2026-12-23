"""Side-by-side comparison of saved runs (same suite, any platforms or personas): one table, one row per question.

    python evals/harness/compare.py evals/procurement-qa/build/azure-tom-2026-12-23.json \
        evals/procurement-qa/build/copilot-studio-tom-2026-12-23.json

Prints Markdown and writes it next to the first file as compare-<date>.md. Exit code 0 only when every run passed.
"""
import datetime
import json
import os
import sys


def label(run):
    return f"{run['platform']} / {run['persona']}"


def compare(runs):
    ids = []
    for run in runs:
        for r in run["rows"]:
            if r["id"] not in ids:
                ids.append(r["id"])
    cols = [label(r) for r in runs]
    out = ["| Measure | " + " | ".join(cols) + " |", "| --- |" + " --- |" * len(cols)]

    def line(name, vals):
        out.append(f"| {name} | " + " | ".join("" if v is None else str(v) for v in vals) + " |")

    sums = [r["summary"] for r in runs]
    line("Passed", [f"{s['passed']}/{s['total']}" for s in sums])
    cats = sorted({c for s in sums for c in s["byCategory"]})
    for c in cats:
        line(f"&nbsp;&nbsp;{c}", [s["byCategory"].get(c) for s in sums])
    line("Median seconds", [s.get("medianSeconds") for s in sums])
    line("Cost per answer (USD)", [s.get("costPerAnswerUsd") for s in sums])
    line("Credits if unlicensed (est.)", [s.get("creditsEst") for s in sums])
    out += ["", "| Question | " + " | ".join(cols) + " |", "| --- |" + " --- |" * len(cols)]
    for qid in ids:
        cells = []
        for run in runs:
            r = next((x for x in run["rows"] if x["id"] == qid), None)
            cells.append("" if r is None else ("PASS" if r["passed"] else "FAIL: " + "; ".join(r["reasons"]).replace("|", "/")))
        out.append(f"| {qid} | " + " | ".join(cells) + " |")
    return "\n".join(out)


def main(paths):
    if len(paths) < 2:
        sys.exit(__doc__)
    runs = [json.load(open(p, encoding="utf-8")) for p in paths]
    md = compare(runs)
    dest = os.path.join(os.path.dirname(paths[0]), f"compare-{datetime.date.today().isoformat()}.md")
    open(dest, "w", encoding="utf-8").write(md + "\n")
    print(md + f"\n\nSaved {dest}")
    return 0 if all(r["summary"]["passed"] == r["summary"]["total"] for r in runs) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
