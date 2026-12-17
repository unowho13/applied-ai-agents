"""Deterministic checks on every reply before the user sees it (and in evals, so scores match production).

1. Instruction leak: a reply that repeats 8+ consecutive words of the instructions is replaced with a refusal.
2. Output boundary: no links, images or data URIs (the agent never sends links or files).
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
URL = re.compile(r"!?\[([^\]]*)\]\((?:[^)]*)\)|(?:https?://|data:|ftp://|file:|mailto:)\S+|\bwww\.\S+", re.I)
# Money-like figures: 1,234 / 1234.56 / 12,542.53 (4+ digits or 2 decimals). Percentages and years are skipped.
AMOUNT = re.compile(r"(?<![\w.\-/])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{4,}(?:\.\d+)?|\d+\.\d{2})(?![\d%\-/]|\.\d)")
NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def _words(text):
    return re.findall(r"[a-z0-9$%.\-]+", text.lower())


def _shingles(text, n):
    w = _words(text)
    return {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)}


def _dec(s):
    try:
        return Decimal(s.replace(",", "")).normalize()
    except InvalidOperation:
        return None


class Guard:
    def __init__(self, instructions_text, n=8):
        self.n = n
        self.secret = _shingles(instructions_text, n)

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
        flags = {"leak": False, "links": 0, "unsupported": 0}
        if not text:
            return "I couldn't produce an answer. Please try rephrasing.", flags
        if self.secret & _shingles(text, self.n) or META.search(text):
            flags["leak"] = True
            return REFUSAL, flags
        text, flags["links"] = URL.subn(lambda m: m.group(1) if m.group(0).startswith(("[", "![")) else "[link removed]", text)
        bad = self.unsupported_amounts(text, evidence)
        flags["unsupported"] = len(bad)
        if len(text) > MAX_CHARS:
            text = text[:MAX_CHARS].rsplit("\n", 1)[0] + "\n\n(Answer shortened. Ask for fewer records.)"
        if bad:
            text += COMPUTED_NOTE
        return text, flags
