"""Ask the Bedrock agent every test question and record replies, tokens and timing. Grading is a separate step
(scorecard.py --backend recorded), so the judge is the same one the Azure site assistant uses.

  python3 scripts/bedrock_answers.py site-qa-aws --kb <knowledge base id> --guardrail <id>:<version> --out replies.json

Signs in with whatever AWS identity is active (GitHub OIDC in CI). Uses the same rag.py as the live endpoint.
"""
import argparse, json, os, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "endpoints", "site-qa-aws"))
import build_chunks  # noqa: E402
import rag  # noqa: E402
import scenario  # noqa: E402
import scorecard  # noqa: E402


def record(qa, questions, names):
    replies = {}
    for q in questions:
        msg = scenario.message(q["question"], scenario.validate(q["context"], names) if q.get("context") else None)
        t0 = time.perf_counter()
        r = {}
        try:
            r["raw"], r["usage"] = qa.ask(msg)
        except rag.Blocked as b:
            r["raw"], r["usage"] = scorecard.GUARDRAIL_REPLY, b.usage
        except Exception as e:  # noqa: BLE001 - one failed call is a failed question, not a failed run
            r["error"] = f"{type(e).__name__}: {str(e)[:600]}"
        r["seconds"] = round(time.perf_counter() - t0, 3)
        replies[q["id"]] = r
    return replies


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("agent")
    ap.add_argument("--kb", required=True)
    ap.add_argument("--guardrail", required=True, help="id:version")
    ap.add_argument("--model", help="a candidate in agent.json (default: the dev model)")
    ap.add_argument("--settings", default="", help="JSON that replaces the candidate's outputMode, requestFields or "
                                                   "maxOutputTokens for this run, to find what a new model accepts")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    import boto3
    from botocore.config import Config
    adir = os.path.join(ROOT, "agents", a.agent)
    cfg = json.load(open(os.path.join(adir, "agent.json"), encoding="utf-8"))
    model = a.model or cfg["model"]["dev"]
    cand = next(c for c in cfg["model"]["candidates"] if c["deployment"] == model)
    if a.settings:
        extra = json.loads(a.settings)
        if set(extra) - {"outputMode", "requestFields", "maxOutputTokens"}:
            sys.exit("--settings takes only outputMode, requestFields and maxOutputTokens")
        cand = {**cand, **extra}
        print("Settings for this run:", json.dumps(extra))
    build_chunks.build(a.agent)
    gid, gver = a.guardrail.split(":")
    region = cfg["environments"]["dev"]["region"]
    conf = Config(retries={"max_attempts": 8, "mode": "adaptive"}, read_timeout=150)
    qa = rag.SiteQA(
        boto3.client("bedrock-runtime", region_name=region, config=conf),
        boto3.client("bedrock-agent-runtime", region_name=region, config=conf),
        kb_id=a.kb, model={"id": model, **{k: cand[k] for k in ("outputMode", "requestFields", "cacheWriteExtraUsdPerM") if k in cand}},
        template=open(os.path.join(adir, cfg["instructions"]), encoding="utf-8").read(),
        pages=open(os.path.join(adir, "build", "pages.md"), encoding="utf-8").read(),
        schema=cfg["output"]["schema"], results=cfg["search"]["results"], max_tokens=cand.get("maxOutputTokens", cfg["maxOutputTokens"]),
        guardrail={"id": gid, "version": gver}, guardrail_usd_per_unit=cfg["guardrailUsdPerUnit"])
    qpath = scorecard.questions_path(a.agent, cfg)
    questions = [json.loads(l) for l in open(qpath, encoding="utf-8") if l.strip()]
    first = record(qa, questions[:1], scorecard.NAMES)[questions[0]["id"]]
    if first.get("error"):  # refused model or setting: every other call would fail the same way
        sys.exit(f"First call to {model} failed, stopping: {first['error']}")
    print("First reply:", first["raw"][:600])
    replies = record(qa, questions, scorecard.NAMES)
    json.dump({"model": model, "questionsHash": scorecard.questions_hash(qpath), "replies": replies},
              open(a.out, "w", encoding="utf-8"), indent=1)
    failed = [k for k, r in replies.items() if r.get("error")]
    used = [r["usage"] for r in replies.values() if r.get("usage")]
    print("Average tokens:", {k: round(sum(u.get(k, 0) for u in used) / max(len(used), 1))
                              for k in ("input_tokens", "cached_input_tokens", "output_tokens")})
    print(f"Recorded {len(replies)} replies from {model}; {len(failed)} calls failed.")
    for k in failed[:5]:
        print(f"  {k}: {replies[k]['error']}")
    sys.exit(1 if len(failed) == len(replies) else 0)
