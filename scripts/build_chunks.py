"""Split the site's content into small passages for search (Site Q&A on AWS).

Same sources as the site assistant (build_knowledge.collect), but instead of one pack that goes into every prompt,
it writes one small text file per section. Bedrock Knowledge Bases indexes each file as one passage (chunking NONE),
so what the model sees is decided here, in tested code, not by a default splitter.

    agents/<agent>/build/passages/*.txt  one passage each: source title, URL, section, text
    agents/<agent>/build/pages.md        what the site is, and every page with its URL (goes into every prompt, small)
    agents/<agent>/build/knowledge.md    the full pack (used only to check dollar figures)

Run: python3 scripts/build_chunks.py site-qa-aws [--summary]
"""
import argparse, json, os, re, shutil, statistics, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_knowledge as bk  # noqa: E402

HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
FAQ = re.compile(r"frequently asked questions > ", re.I)


def sections(text):
    """[(heading path, body)] split at every heading. Text before the first heading has an empty path."""
    out, path, body = [], [], []

    def flush():
        t = "\n".join(body).strip()
        if t:
            out.append((" > ".join(h for _, h in path), t))
        body.clear()

    for line in text.split("\n"):
        m = HEADING.match(line)
        if m:
            flush()
            level = len(m.group(1))
            path[:] = [p for p in path if p[0] < level] + [(level, m.group(2).strip())]
        else:
            body.append(line)
    flush()
    return out


def split_long(text, limit):
    """Pieces of at most `limit` characters, cut between paragraphs, then lines, then sentences, then words."""
    if len(text) <= limit:
        return [text]
    for sep in ("\n\n", "\n", ". ", " "):
        parts = text.split(sep)
        if len(parts) > 1:
            break
    else:
        return [text[i:i + limit] for i in range(0, len(text), limit)]
    pieces, cur = [], ""
    for i, p in enumerate(parts):
        p = p + (sep if sep == ". " and i < len(parts) - 1 else "")
        joined = f"{cur}{'' if sep == '. ' else sep}{p}" if cur else p
        if len(joined) <= limit:
            cur = joined
            continue
        if cur:
            pieces.append(cur)
        cur = ""
        if len(p) > limit:
            *full, cur = split_long(p, limit)
            pieces += full
        else:
            cur = p
    if cur.strip():
        pieces.append(cur)
    return [p.strip() for p in pieces if p.strip()]


def passages(docs, target, limit):
    """Small neighbouring sections of a page are joined up to `target` characters; long ones are cut at `limit`.
    Each FAQ question stays its own passage: joined to an unrelated question, its answer was not found by search."""
    out = []
    for d in docs:
        items, alone = [], False  # alone: the last item is an FAQ answer, so nothing may join it
        for head, body in sections(d["text"]):
            faq = bool(FAQ.search(head))
            for piece in split_long(body, limit):
                block = (f"[{head}]\n" if head else "") + piece
                if items and not faq and not alone and len(items[-1]) + len(block) + 2 <= target:
                    items[-1] += "\n\n" + block
                else:
                    items.append(block)
                alone = faq
        for n, text in enumerate(items):
            header = f"Source: {d['title']}\nURL: {d['url']}\n"
            if d.get("note"):
                header += d["note"] + "\n"
            out.append({"name": f"{slug(d['url'], d['title'])}-{n:03d}", "url": d["url"], "text": f"{header}\n{text}"})
    names = [p["name"] for p in out]
    if len(set(names)) != len(names):
        raise SystemExit("two passages have the same name")
    return out


def slug(url, title):
    base = re.sub(r"^https?://[^/]+/?", "", url).strip("/") or "home"
    kind = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:24].strip("-")
    return re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")[:60] + "--" + kind


def collect(cfg):
    docs = bk.collect(cfg)
    for d in docs:
        # Prices are split over several passages and each one must carry the date they were checked.
        m = re.match(r"Prices were last checked on \S+", d["text"])
        if m:
            d["note"] = m.group(0) + ". List prices in US dollars; discounts are not included."
    return docs


def build(agent, out_dir=None):
    adir = os.path.join(bk.ROOT, "agents", agent)
    cfg = json.load(open(os.path.join(adir, "agent.json"), encoding="utf-8"))
    s = cfg["search"]
    docs = collect(cfg)
    ps = passages(docs, s["targetChars"], s["maxChars"])
    out = out_dir or os.path.join(adir, "build")
    pdir = os.path.join(out, "passages")
    shutil.rmtree(pdir, ignore_errors=True)
    os.makedirs(pdir)
    for p in ps:
        with open(os.path.join(pdir, p["name"] + ".txt"), "w", encoding="utf-8") as f:
            f.write(p["text"])
    pages = "\n".join(f"- {t}: {u}" for t, u in dict.fromkeys((d["title"], d["url"]) for d in docs))
    # What the site is and who runs it, from llms.txt's summary line. "Who built this?" is too short to search well.
    about = next((m.group(1) for d in docs if d["url"].endswith("/llms.txt")
                  and (m := re.search(r"^> (.+)$", d["text"], re.M))), "")
    pages = f"About the site: {about}\n{pages}" if about else pages
    with open(os.path.join(out, "pages.md"), "w", encoding="utf-8") as f:
        f.write(pages + "\n")
    with open(os.path.join(out, "knowledge.md"), "w", encoding="utf-8") as f:
        f.write("\n\n".join(d["text"] for d in docs) + "\n")
    sizes = [bk.est_tokens(p["text"]) for p in ps]
    return {"agent": agent, "pages": len(docs), "passages": len(ps), "medianTokens": int(statistics.median(sizes)),
            "maxTokens": max(sizes), "totalTokens": sum(sizes), "pagesListTokens": bk.est_tokens(pages),
            "perQuestionTokens": s["results"] * int(statistics.mean(sizes)) + bk.est_tokens(pages)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("agent")
    ap.add_argument("--summary", action="store_true", help="print a Markdown table (for the CI job summary)")
    a = ap.parse_args()
    r = build(a.agent)
    if a.summary:
        print(f"### Search passages: {r['agent']}\n\n| Measure | Value |\n|---|---|")
        for k, v in r.items():
            print(f"| {k} | {v:,} |" if isinstance(v, int) else f"| {k} | {v} |")
    else:
        print(json.dumps(r, indent=2))
