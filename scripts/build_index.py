"""Build the search index for an agent that searches the site instead of receiving all of it.

    agents/<agent>/build/index.json   passages, and their vectors when an embedding model is given
    agents/<agent>/build/search-instructions.md   the instructions with the page list in place of the full pack

  python3 scripts/build_index.py site-assistant                 keywords only (no Azure, used by the unit tests)
  python3 scripts/build_index.py site-assistant --embed dev     with vectors from that environment's Foundry project

Repeated text is left out of the index, not off the site: the site map's copy of every Insight summary, and FAQ answers
that appear on both calculators. A second copy takes a place in the results that another passage could have used.
"""
import argparse, json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_chunks  # noqa: E402
import build_knowledge as bk  # noqa: E402
import site_search  # noqa: E402


def drop_insight_list(docs):
    """llms.txt without its Insights section (each Insight's TL;DR, which the Insight itself already has)."""
    for d in docs:
        if d["url"].endswith("/llms.txt"):
            d["text"], n = re.subn(r"^## Insights\n.*?(?=^## |\Z)", "", d["text"], flags=re.S | re.M)
            if n != 1:
                raise SystemExit("llms.txt: expected one Insights section")
    return docs


def body(text):
    return text.split("\n\n", 1)[-1]


def shingles(text, n=8):
    w = re.findall(r"\w+", body(text).lower())
    return {tuple(w[i:i + n]) for i in range(len(w) - n + 1)}


def drop_repeats(ps, share=0.7):
    """Drop a passage when most of its text is already in an earlier passage from another page."""
    kept, sets = [], []
    for p in ps:
        s = shingles(p["text"])
        if len(s) >= 15 and any(k["url"] != p["url"] and len(s & t) >= share * len(s) for k, t in zip(kept, sets)):
            continue
        kept.append(p)
        sets.append(s)
    return kept


def first_sentence(text):
    return re.split(r"(?<=[a-z0-9)])[.;](?:\s|$)", text.strip(), maxsplit=1)[0].strip()


def page_list(cfg, docs):
    """Every page with its description and, for a build, its time and running cost. A question about everything on the
    site ("compare all your agents") can't be answered from a few passages, so this goes into every prompt."""
    meta = {}
    for src in cfg["knowledge"]["sources"]:
        if src["type"] != "insights":
            continue
        folder = os.path.join(bk.SITE_ROOT, src["dir"])
        for name in sorted(os.listdir(folder)):
            if name.endswith(".md"):
                with open(os.path.join(folder, name), encoding="utf-8") as f:
                    front = f.read().replace("\r\n", "\n").split("\n---\n", 1)[0]
                m = {k.strip(): v.strip() for k, v in (l.split(":", 1) for l in front.split("\n") if ":" in l and l[0] not in " \t-")}
                meta[src["urlBase"] + m["slug"] + "/"] = m
    about = next((m.group(1) for d in docs if d["url"].endswith("/llms.txt")
                  and (m := re.search(r"^> (.+)$", d["text"], re.M))), "")
    lines = [f"About the site: {about}"] if about else []
    for title, url in dict.fromkeys((d["title"], d["url"]) for d in docs):
        m, line = meta.get(url, {}), f"- {url} | {title}"
        if m.get("description"):
            line += f" | {m['description']}"
        for label, key in (("Time", "timeSpent"), ("Cost", "runningCost")):
            if m.get(key):
                line += f" {label}: {first_sentence(m[key])}."
        lines.append(line)
    return "\n".join(lines)


def build(agent, embed=None, out_dir=None):
    adir = os.path.join(bk.ROOT, "agents", agent)
    with open(os.path.join(adir, "agent.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    s = cfg["search"]
    docs = drop_insight_list(build_chunks.collect(cfg))
    everything = build_chunks.passages(docs, s["targetChars"], s["maxChars"])
    ps = drop_repeats(everything)
    texts = [p["text"] for p in ps]
    vectors = None
    if embed:
        vectors = [site_search.pack_vector(v) for i in range(0, len(texts), 64) for v in embed(texts[i:i + 64])]
    out = out_dir or os.path.join(adir, "build")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "index.json"), "w", encoding="utf-8") as f:
        json.dump({"passages": texts, "vectors": vectors, "model": s["embeddingModel"], "dimensions": s["dimensions"]}, f)
    with open(os.path.join(adir, cfg["instructions"]), encoding="utf-8") as f:
        template = f.read()
    full = site_search.instructions(template, page_list(cfg, docs))
    with open(os.path.join(out, "search-instructions.md"), "w", encoding="utf-8") as f:
        f.write(full)
    mean = sum(map(bk.est_tokens, texts)) / len(texts)
    return {"agent": agent, "pages": len(docs), "passages": len(ps), "repeatsLeftOut": len(everything) - len(ps),
            "vectors": bool(vectors), "instructionTokens": bk.est_tokens(full), "indexTokens": round(mean * len(texts)),
            "perQuestionTokens": bk.est_tokens(full) + round(mean * s["results"])}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("agent")
    ap.add_argument("--embed", metavar="ENV", help="add vectors, using this environment's Foundry project (dev or prod)")
    a = ap.parse_args()
    fn = None
    if a.embed:
        with open(os.path.join(bk.ROOT, "agents", a.agent, "agent.json"), encoding="utf-8") as f:
            c = json.load(f)
        fn = site_search.embedder(c["environments"][a.embed]["projectEndpoint"], c["search"]["embeddingModel"], c["search"]["dimensions"])
    print(json.dumps(build(a.agent, fn), indent=2))
