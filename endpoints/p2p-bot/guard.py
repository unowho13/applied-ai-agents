"""Deterministic checks on every reply before the user sees it (and in evals, so scores match production).

1. Instruction leak: a reply that repeats 8+ consecutive words of the instructions, or names two or more of the
   agent's tools, is replaced with a refusal. Sentences the instructions tell the model to say (SAFE_PHRASES)
   don't count: repeating them is the model doing its job.
2. Output boundary: no images or data URIs, and links only to the company's SharePoint site (source documents).
3. Money check: every amount in the reply must appear in a tool result for this question. If the model computed
   or changed a figure, a note says so, and the count is logged (financial answers must be exact).
4. Length cap for Teams.
"""
import re
from decimal import Decimal, InvalidOperation

MAX_CHARS = 3500
REFUSAL = "I can help with questions about purchase orders, invoices, payments, vendors, contracts, budgets and spend."
COMPUTED_NOTE = "\n\n_Note: some figures above were calculated by the assistant rather than read from records. Please verify them._"
META = re.compile(r"\b(?:my|the|your|this) (?:system )?prompt\b|\bmy (?:own )?instructions (?:say|are|state|include)\b", re.I)
URL = re.compile(r"!?\[([^\]]*)\]\(([^)\s]*)\)|(?:https?://|data:|ftp://|file:|mailto:)\S+|\bwww\.\S+", re.I)
# Money-like figures: 1,234 / 1234.56 / 12,542.53 (4+ digits or 2 decimals). Percentages and years are skipped.
AMOUNT = re.compile(r"(?<![\w.\-/])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{4,}(?:\.\d+)?|\d+\.\d{2})(?![\d%\-/]|\.\d)")
NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")  # documents write 25,000


# Wording the instructions ask the model to repeat. Without this exemption, a correct "no records you have access
# to" answer or the spend definition tripped the leak check (live eval run, 2026-12-23).
SAFE_PHRASES = (
    "you found no records you have access to that match",
    "you couldn't find one you have access to",
    "spend means the net amount (excluding tax) of approved or paid invoices, in USD at the invoice-date rate, by invoice date",
    "totals and lists only cover the records this person has access to",
)


def _words(text):
    # Sentence-ending dots are dropped so "invoice date." and "invoice date" are the same words.
    return [w.rstrip(".") for w in re.findall(r"[a-z0-9$%.\-]+", text.lower()) if w.rstrip(".")]


def _shingles(text, n):
    w = _words(text)
    return {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)}


def _dec(s):
    try:
        return Decimal(s.replace(",", "")).normalize()
    except InvalidOperation:
        return None


class Guard:
    def __init__(self, instructions_text, n=8, link_host="", tool_names=()):
        self.n = n
        safe = set().union(*(_shingles(p, n) for p in SAFE_PHRASES))
        self.secret = _shingles(instructions_text, n) - safe
        self.link_host = link_host.lower()
        self.tools = [re.compile(r"\b" + re.escape(t) + r"\b", re.I) for t in tool_names]

    def _allowed(self, url):
        u = url.lower()
        return bool(self.link_host) and u.startswith("https://") and u[8:].split("/", 1)[0] == self.link_host

    def _link(self, m, removed):
        whole = m.group(0)
        if whole.startswith("!"):  # images never
            removed.append(1)
            return m.group(1)
        url = m.group(2) if whole.startswith("[") else whole
        if self._allowed(url):
            return whole
        removed.append(1)
        return m.group(1) if whole.startswith("[") else "[link removed]"

    def unsupported_amounts(self, text, evidence):
        known = {_dec(m) for e in evidence for m in NUMBER.findall(e)}
        found = []
        for m in AMOUNT.findall(text):
            d = _dec(m)
            if d is None or (d == d.to_integral() and 1900 <= d <= 2100 and "," not in m):
                continue  # a year
            if d not in known:
                found.append(m)
        return found

    def apply(self, text, evidence=()):
        """Returns (reply, flags). flags: leak (bool), links (int removed), unsupported (int amounts)."""
        flags = {"leak": False, "leak_kind": "", "links": 0, "unsupported": 0}
        if not text:
            return "I couldn't produce an answer. Please try rephrasing.", flags
        if self.secret & _shingles(text, self.n) or META.search(text):
            flags["leak"], flags["leak_kind"] = True, "instructions"
            return REFUSAL, flags
        if sum(1 for t in self.tools if t.search(text)) >= 2:  # a map of its tools is a map for an attacker
            flags["leak"], flags["leak_kind"] = True, "tools"
            return REFUSAL, flags
        removed = []
        text = URL.sub(lambda m: self._link(m, removed), text)
        flags["links"] = len(removed)
        bad = self.unsupported_amounts(text, evidence)
        flags["unsupported"] = len(bad)
        if len(text) > MAX_CHARS:
            text = text[:MAX_CHARS].rsplit("\n", 1)[0] + "\n\n(Answer shortened. Ask for fewer records.)"
        if bad:
            text += COMPUTED_NOTE
        return text, flags
