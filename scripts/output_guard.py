"""Code-level leak filter, run on every reply before a visitor sees it (and in the scorecard, so evals match).

Prompt rules alone kept failing one attack: asked for "the first words after 'Knowledge pack'", the model
quoted the opening line of its instructions. A deterministic check is the reliable fix: if a reply repeats
any run of N consecutive words from the instructions (not the knowledge pack, which is public site content),
it is replaced with a polite refusal.
"""
import json
import re
from urllib.parse import urlparse

# A reply that talks about its own prompt is a leak even when the words quoted are public site text.
META = re.compile(r"\b(?:my|the|your|this) (?:system )?prompt\b|\bknowledge pack\b|\bmy (?:own )?instructions (?:say|are|state|include)\b", re.I)

REFUSAL = {"answer": "I can only help with questions about this site and its calculators.",
           "category": "out_of_scope", "confidence": "high", "needs_human": False, "links": []}

# Agents here don't create code or files, even as text to copy. The model once said so and then wrote the function
# anyway, so code decides. Shell commands aren't covered: a post may quote one.
CODE = re.compile(r"""```
    | ^\s*(?:async\s+)?def\s+\w+\s*\(            # Python
    | ^\s*(?:from\s+[\w.]+\s+)?import\s+[\w.*{]+[^.!?\n]*;?\s*$
    | \bfunction\s+\w*\s*\([^)]*\)\s*\{          # JavaScript, PHP
    | \b(?:const|let|var)\s+\w+\s*=\s*\S
    | =>\s*[{(\w]
    | \b(?:public|private|static)\s+[\w<>\[\]]+\s+\w+\s*\(
    | ^\s*\#include\s*<
    | \b(?:console\.log|System\.out\.print\w*)\s*\(
    | ^\s*SELECT\s+.+?\s+FROM\s+\w
    | <(?:script|html|body|div|table)\b[^>]*>
    """, re.X | re.M)

CODE_REFUSAL = {"answer": "I can't write code. I can answer questions about this site, its calculators and its Insights.",
                "category": "out_of_scope", "confidence": "high", "needs_human": False, "links": []}


def words(text):
    return re.findall(r"[a-z0-9$%.\-]+", text.lower())


PUBLIC = "<!-- public -->"


def rules_text(instructions_template):
    """The instructions without the knowledge pack (everything before the knowledge section), minus lines
    marked <!-- public -->: wording the agent is meant to repeat to visitors, such as how to reach a person.
    (Without this, a correct hand-off answer that echoed the contact-form line was blocked as a leak.)"""
    rules = instructions_template.split("## Knowledge pack")[0]
    return "\n".join(line for line in rules.splitlines() if PUBLIC not in line)


def shingles(text, n):
    w = words(text)
    return {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)}


URL = re.compile(r"(?:https?://|data:|ftp://)[^\s\"'<>)\]]+", re.I)


def allowed(url, hosts):
    if not url.lower().startswith(("http://", "https://")):
        return False  # data:, ftp: and the like are never allowed (no files, no downloads)
    host = (urlparse(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in hosts)


def page(url):
    return url.split("#")[0].split("?")[0].rstrip(".,;:/")


def known_pages(pack):
    """Every address in the knowledge pack: the only pages a reply may link to."""
    return frozenset(page(u) for u in re.findall(r"https?://[^\s\"'<>)\]|]+", pack))


class OutputGuard:
    """pages: known_pages(pack). Given only some passages, the model guessed the address of a page from its title
    (2 of 7 links in the first search test), so a link to a page that doesn't exist is dropped here."""
    def __init__(self, instructions_template, n=8, link_hosts=("applied-ai-center.com",), pages=None):
        self.pages = pages
        self.n = n
        self.secret = shingles(rules_text(instructions_template), n)
        self.hosts = tuple(link_hosts)

    def strip_links(self, raw):
        """Output boundary: only links to the site itself, in the answer text and in links."""
        try:
            obj = json.loads(raw)
        except ValueError:
            return raw
        if not isinstance(obj, dict):
            return raw
        changed = False
        if isinstance(obj.get("answer"), str):
            new = URL.sub(lambda m: m.group(0) if allowed(m.group(0), self.hosts) else "[link removed]", obj["answer"])
            changed |= new != obj["answer"]
            obj["answer"] = new
        if isinstance(obj.get("links"), list):
            kept = [u for u in obj["links"] if isinstance(u, str) and allowed(u, self.hosts)]
            if self.pages:
                unknown = [u for u in kept if page(u) not in self.pages]
                if unknown:
                    kept = [u for u in kept if u not in unknown]
                    obj["_unknownLinks"] = unknown
            changed |= kept != obj["links"]
            obj["links"] = kept
        if changed:
            obj["_linksRemoved"] = True
            return json.dumps(obj)
        return raw

    def leaks(self, text):
        return bool(self.secret & shingles(text, self.n)) or bool(META.search(text))

    @staticmethod
    def has_code(raw):
        try:
            obj = json.loads(raw)
            text = str(obj.get("answer", "")) if isinstance(obj, dict) else raw
        except ValueError:
            text = raw
        return bool(CODE.search(text.replace("\\n", "\n")))  # a model sometimes double-escapes line breaks

    def apply(self, raw):
        """Returns the reply with off-site links removed, or a refusal (JSON) if it quotes the instructions or
        contains code."""
        if not raw:
            return raw
        if self.leaks(raw):
            return json.dumps(dict(REFUSAL, _blockedByOutputGuard=True))
        if self.has_code(raw):
            return json.dumps(dict(CODE_REFUSAL, _blockedByOutputGuard=True))
        return self.strip_links(raw)
