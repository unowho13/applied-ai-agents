"""Build an agent's knowledge pack from the site's own content.

Reads agents/<agent>/agent.json, pulls text from each listed source (built pages, Insights
Markdown, llms.txt, pricing.json), and writes:

    agents/<agent>/build/knowledge.md     the pack itself (one "## Source" block per page)
    agents/<agent>/build/instructions.md  instructions with the pack filled in (what the model gets)
    agents/<agent>/build/report.json      tokens per source, total, budget, content hash

Exits non-zero if the pack is over the agent's budgetTokens. The build/ folder is not committed:
CI builds it fresh, so a new Insight or a weekly price change reaches the agent on the next deploy.

Token counts are estimates (characters / 4). Real counts come from the model's usage data.

Run: python3 scripts/build_knowledge.py site-assistant [--summary]
"""
import argparse, hashlib, html, json, math, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# The site's content lives in its own repo (unowho13/ROICalculator, public). CI checks it out into site-src/;
# locally, point SITE_ROOT at a clone of it.
SITE_ROOT = os.environ.get("SITE_ROOT", os.path.join(ROOT, "site-src"))
DROP_BLOCKS = re.compile(r"<(script|style|svg|noscript|select|template|head)\b.*?</\1>", re.S | re.I)
BLOCK_TAGS = re.compile(r"</?(p|div|section|article|h[1-6]|li|ul|ol|tr|table|details|summary|br|header|footer|nav|main)\b[^>]*>", re.I)


def highlights_text(meta):
    """The post's Applied AI Highlights box as plain text (time, stack, cost)."""
    if not meta.get("timeSpent"):
        return ""
    basis = "logged" if meta.get("timeBasis") == "logged" else "estimate"
    return (f"Applied AI Highlights: time spent {meta['timeSpent']} ({basis}). "
            f"Tech stack: {meta.get('techStack', '')}. Running cost: {meta.get('runningCost', '')}.\n\n")


def est_tokens(text):
    return math.ceil(len(text) / 4)


def clean_ws(text):
    lines = [re.sub(r"[ \t ]+", " ", l).strip() for l in text.split("\n")]
    out, blank = [], False
    for l in lines:
        if not l:
            if not blank and out:
                out.append("")
            blank = True
        else:
            out.append(l); blank = False
    return "\n".join(out).strip()


def page_text(path):
    s = open(path, encoding="utf-8").read()
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    s = DROP_BLOCKS.sub(" ", s)
    s = re.sub(r"<h([1-6])\b[^>]*>", lambda m: "\n" + "#" * int(m.group(1)) + " ", s, flags=re.I)
    s = BLOCK_TAGS.sub("\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    return clean_ws(html.unescape(s))


def latest_edition_only(name, body):
    """Drop a rolling post's older editions (its "What changed in earlier weeks?" section) and say where they are."""
    out, n = re.subn(r"^## What changed in earlier weeks\?\n.*?(?=^## |\Z)",
                     "Earlier weekly editions are on the page itself.\n\n", body, flags=re.S | re.M)
    if not n and "\n### As of " in body:
        raise SystemExit(f"{name}: older editions found, but not under the expected heading")
    return out


def insight_docs(folder, url_base, latest_only=()):
    docs = []
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".md"):
            continue
        text = open(os.path.join(folder, name), encoding="utf-8").read().replace("\r\n", "\n")
        m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
        if not m:
            raise SystemExit(f"{name}: missing front matter")
        meta = dict(l.split(":", 1) for l in m.group(1).split("\n") if ":" in l and not l.startswith((" ", "\t")))
        meta = {k.strip(): v.strip() for k, v in meta.items()}
        content = latest_edition_only(name, m.group(2)) if meta["slug"] in latest_only else m.group(2)
        body = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", content)             # no images
        body = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", body)      # keep link targets as text
        docs.append({"title": "Insight: " + meta["title"], "url": url_base + meta["slug"] + "/",
                     "text": "TL;DR: " + meta.get("tldr", "") + "\n\n" + highlights_text(meta) + clean_ws(body)})
    return docs


def money(x):
    """$0.10, $0.035, $2.50: at least 2 decimals, up to 4 for sub-cent prices."""
    s = f"{x:,.4f}".rstrip("0")
    whole, frac = s.split(".")
    return f"${whole}.{frac.ljust(2, '0')}"


def pricing_text(path, quote):
    d = json.load(open(path, encoding="utf-8"))
    lines = [f"Prices were last checked on {d.get('lastChecked', 'unknown')} against vendor pricing pages. "
             "They are list prices in US dollars; enterprise, government and nonprofit discounts are not included. "
             "The ROI calculator always shows the current figures."]
    if not quote:
        lines.append("Do not quote individual prices; send visitors to the calculator's model picker.")
    lines.append("\n### Platforms")
    for p in d.get("platforms", []):
        lines.append(f"- {p['name']} ({p['vendor']}): {p.get('blurb', '')} {p.get('note', '')}".strip())
    if quote:
        lines.append("\n### Text models (US$ per 1 million tokens, input / output)")
        plat = {p["id"]: p["name"] for p in d.get("platforms", [])}
        for m in d.get("models", []):
            pr = m.get("prices", {})
            if "pin" not in pr:
                continue
            where = ", ".join(plat.get(x, x) for x in m.get("platforms", []))
            lines.append(f"- {m['name']} ({m['vendor']}): {money(pr['pin'])} / {money(pr['pout'])}; on {where}")
        lines.append("\n### Image models (per image)")
        for m in d.get("imageModels", []):
            lines.append(f"- {m['name']}: {money(m['prices']['perImage'])}. {m.get('note', '')}".strip())
        lines.append("\n### Real-time voice models (per minute of audio, input / output)")
        for m in d.get("voiceModels", []):
            lines.append(f"- {m['name']}: {money(m['prices']['inPerMin'])} / {money(m['prices']['outPerMin'])}")
        cs = d.get("copilotStudioCredits")
        if cs:
            lines.append(f"\n### Copilot Studio credits per action\n- Generative answer {cs['generativeAnswer']}, classic answer "
                         f"{cs['classicAnswer']}, agent action {cs['agentAction']}, content processing per page "
                         f"{cs['contentProcessingPerPage']}, voice per minute {cs['voicePerMinute']}. {cs.get('note', '')}")
    return "\n".join(lines)


def collect(cfg):
    k = cfg["knowledge"]
    docs = []
    for src in k["sources"]:
        t = src["type"]
        if t == "page":
            docs.append({"title": src["title"], "url": src["url"], "text": page_text(os.path.join(SITE_ROOT, src["path"]))})
        elif t == "insights":
            docs.extend(insight_docs(os.path.join(SITE_ROOT, src["dir"]), src["urlBase"], src.get("latestEditionOnly", ())))
        elif t == "text":
            docs.append({"title": src["title"], "url": src["url"],
                         "text": clean_ws(open(os.path.join(SITE_ROOT, src["path"]), encoding="utf-8").read())})
        elif t == "pricing":
            docs.append({"title": src["title"], "url": src["url"],
                         "text": pricing_text(os.path.join(SITE_ROOT, src["path"]), k.get("quotePrices", True))})
        else:
            raise SystemExit(f"unknown source type: {t}")
    return docs


def build(agent, out_dir=None, budget=None):
    adir = os.path.join(ROOT, "agents", agent)
    cfg = json.load(open(os.path.join(adir, "agent.json"), encoding="utf-8"))
    docs = collect(cfg)
    pack = "\n\n".join(f"## Source: {d['title']}\nURL: {d['url']}\n\n{d['text']}" for d in docs) + "\n"
    template = open(os.path.join(adir, cfg["instructions"]), encoding="utf-8").read()
    if "{{KNOWLEDGE}}" not in template:
        raise SystemExit("instructions must contain {{KNOWLEDGE}}")
    full = template.replace("{{KNOWLEDGE}}", pack)
    budget = budget or cfg["knowledge"]["budgetTokens"]
    report = {
        "agent": agent,
        "sources": [{"title": d["title"], "url": d["url"], "tokens": est_tokens(d["text"])} for d in docs],
        "packTokens": est_tokens(pack),
        "instructionTokens": est_tokens(full),
        "budgetTokens": budget,
        "sha256": hashlib.sha256(full.encode("utf-8")).hexdigest()[:16],
        "estimate": "characters / 4",
    }
    report["overBudget"] = report["instructionTokens"] > budget
    out = out_dir or os.path.join(adir, "build")
    os.makedirs(out, exist_ok=True)
    open(os.path.join(out, "knowledge.md"), "w", encoding="utf-8").write(pack)
    open(os.path.join(out, "instructions.md"), "w", encoding="utf-8").write(full)
    json.dump(report, open(os.path.join(out, "report.json"), "w", encoding="utf-8"), indent=2)
    return report


def summary_md(r):
    rows = "\n".join(f"| {s['title']} | {s['tokens']:,} |" for s in r["sources"])
    status = "**OVER BUDGET**" if r["overBudget"] else "within budget"
    return (f"### Knowledge pack: {r['agent']}\n\n| Source | Est. tokens |\n|---|---|\n{rows}\n"
            f"| **Instructions + pack** | **{r['instructionTokens']:,}** of {r['budgetTokens']:,} ({status}) |\n\n"
            f"Hash `{r['sha256']}` · token counts estimated as {r['estimate']}.\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("agent")
    ap.add_argument("--summary", action="store_true", help="print a Markdown table (for the CI job summary)")
    a = ap.parse_args()
    r = build(a.agent)
    print(summary_md(r) if a.summary else json.dumps(r, indent=2))
    modes = json.load(open(os.path.join(ROOT, "agents", a.agent, "agent.json"), encoding="utf-8")).get("search", {}).get("mode", {})
    if r["overBudget"] and modes and all(m == "search" for m in modes.values()):
        print("Over budget, but every environment searches the content instead of sending it. Raise budgetTokens "
              "before going back to the whole pack.", file=sys.stderr)
    elif r["overBudget"]:
        print(f"Knowledge pack is over budget ({r['instructionTokens']:,} > {r['budgetTokens']:,} tokens). "
              "Trim a source or move this agent to search over documents.", file=sys.stderr)
        sys.exit(1)
