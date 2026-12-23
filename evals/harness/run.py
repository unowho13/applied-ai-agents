"""Run one agent's shared question set as one persona on one platform, score it, write a scorecard.

    python evals/harness/run.py --suite procurement-qa --persona lena --platform azure
    python evals/harness/run.py --suite procurement-qa --persona lena --platform copilot-studio
    python evals/harness/run.py --suite procurement-qa --persona tom --platform transcript --answers tom-cps.json
    python evals/harness/compare.py evals/procurement-qa/build/azure-lena-*.json evals/procurement-qa/build/copilot-studio-lena-*.json

Results go to evals/<suite>/build/<platform>-<persona>-<date>.json/.md (git-ignored): answers stay on your PC.
Exit code 0 only when every question passed.
"""
import argparse
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import adapters  # noqa: E402
import score  # noqa: E402

EVALS = os.path.dirname(HERE)


def load(suite):
    folder = os.path.join(EVALS, suite)
    qs = [json.loads(line) for line in open(os.path.join(folder, "questions.jsonl"), encoding="utf-8") if line.strip()]
    cfg = json.load(open(os.path.join(folder, "suite.json"), encoding="utf-8"))
    return folder, qs, cfg


def run(qs, persona, adapter, show=False):
    rows = []
    for q in qs:
        if persona not in q["expect"]:
            continue
        try:
            text, extra, secs = adapters.timed(adapter, q)
        except Exception as e:  # one failing question must not lose the whole run
            text, extra, secs = adapters.error_answer(e), {"error": type(e).__name__}, None
        ok, reasons = score.score(q["expect"][persona], text)
        if not text.strip() or text == adapters.CARD_ONLY:  # no real answer is never a pass, not even a leak check
            ok, reasons = False, ["no answer" if not text.strip() else "no answer: sign-in or consent card only"]
        rows.append(dict(id=q["id"], category=q["category"], persona=persona, passed=ok, reasons=reasons,
                         seconds=None if adapter.name == "transcript" else secs, answer=text, **extra))
        print(f"  {'PASS' if ok else 'FAIL'}  {q['id']}" + (f"  ({'; '.join(reasons)})" if reasons else ""))
        if not ok and show:
            print("        answer: " + " ".join(text.split())[:400])
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", default="procurement-qa")
    ap.add_argument("--persona", required=True)
    ap.add_argument("--platform", required=True, choices=["transcript", "azure", "copilot-studio"])
    ap.add_argument("--env", default="dev")
    ap.add_argument("--answers", help="transcript platform: JSON of question id -> answer text")
    ap.add_argument("--show", action="store_true", help="print the answer under each failed question")
    ap.add_argument("--only", help="comma-separated question ids or categories to run (default: all)")
    a = ap.parse_args(argv)
    folder, qs, cfg = load(a.suite)
    if a.only:
        keep = {x.strip() for x in a.only.split(",")}
        qs = [q for q in qs if q["id"] in keep or q["category"] in keep]
    upn = cfg["personas"][a.persona]
    if a.platform == "transcript":
        adapter = adapters.Transcript(a.answers)
    elif a.platform == "azure":
        adapter = adapters.Azure(a.env, upn)
    else:
        adapter = adapters.CopilotStudio(cfg["copilotStudio"][a.env], upn)
    print(f"{a.suite} as {a.persona} on {a.platform}:")
    rows = run(qs, a.persona, adapter, show=a.show)
    md = score.scorecard(rows)
    out = os.path.join(folder, "build")
    os.makedirs(out, exist_ok=True)
    stem = os.path.join(out, f"{a.platform}-{a.persona}-{datetime.date.today().isoformat()}")
    if a.only:  # a partial re-run must not overwrite the full scorecard
        stem += "-only-" + "-".join(x.strip() for x in a.only.split(","))[:60]
    json.dump({"suite": a.suite, "platform": a.platform, "persona": a.persona, "date": datetime.date.today().isoformat(),
               "summary": score.summary(rows), "rows": rows}, open(stem + ".json", "w", encoding="utf-8"), indent=1)
    open(stem + ".md", "w", encoding="utf-8").write(md + "\n")
    print("\n" + md + f"\n\nSaved {stem}.md")
    return 0 if all(r["passed"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
