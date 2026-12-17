"""The model loop: gpt-4.1-mini (Foundry, Responses API) with the fixed tools in tools.py.

The model never sees credentials or SQL. It asks for a tool by name with arguments; this code validates and
runs it on a connection that carries the signed-in user's token, and hands back the rows as JSON data.
Nothing is stored by Foundry (store=False). Logs carry tool names, token counts and cost only.
"""
import json
import logging
import os
from dataclasses import dataclass, field
from datetime import date

import docs
import tools

log = logging.getLogger("p2p-bot")
HERE = os.path.dirname(os.path.abspath(__file__))
MAX_ROUNDS = 6           # model calls per question (tool rounds + final answer)
MAX_TOOL_CALLS = 10      # tool runs per question
MAX_TOOL_CHARS = 12000   # cap on one tool result sent to the model
# USD per 1M tokens (gpt-4.1-mini global standard). Overridable by app settings if prices change.
PRICE_IN = float(os.environ.get("PRICE_INPUT_PER_M", "0.40"))
PRICE_CACHED = float(os.environ.get("PRICE_CACHED_INPUT_PER_M", "0.10"))
PRICE_OUT = float(os.environ.get("PRICE_OUTPUT_PER_M", "1.60"))


@dataclass
class Usage:
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    model_calls: int = 0
    tools: list = field(default_factory=list)  # tool names only
    evidence: list = field(default_factory=list)  # tool results, for the money check only (never logged)

    def add(self, u):
        if u is None:
            return
        cached = getattr(getattr(u, "input_tokens_details", None), "cached_tokens", 0) or 0
        self.input_tokens += u.input_tokens or 0
        self.cached_input_tokens += cached
        self.output_tokens += u.output_tokens or 0

    @property
    def cost_usd(self):
        fresh = self.input_tokens - self.cached_input_tokens
        return round((fresh * PRICE_IN + self.cached_input_tokens * PRICE_CACHED + self.output_tokens * PRICE_OUT) / 1e6, 6)


def instructions(as_of):
    text = open(os.path.join(HERE, "instructions.md"), encoding="utf-8").read()
    return text.replace("{AS_OF}", as_of.isoformat())


def _clip(s):
    if len(s) <= MAX_TOOL_CHARS:
        return s
    return json.dumps({"truncated": True, "note": "Result too large; ask for fewer rows or use the totals.",
                       "partial": s[:MAX_TOOL_CHARS - 200]})


def all_tools():
    return tools.model_tools() + docs.model_tools()


def answer(question, client, model, cursor_factory, as_of: date, graph_factory=None, max_output_tokens=700):
    """Answer one question. cursor_factory() returns a DB-API cursor on the user's own connection and
    graph_factory() a Graph client with the user's own token; both are opened lazily, only when the model asks
    for data. Returns (text, Usage)."""
    usage = Usage()
    cur = graph = None
    items = [{"role": "user", "content": question}]
    sys_text = instructions(as_of)
    for _ in range(MAX_ROUNDS):
        r = client.responses.create(model=model, instructions=sys_text, input=items, tools=all_tools(),
                                    store=False, max_output_tokens=max_output_tokens, temperature=0)
        usage.model_calls += 1
        usage.add(getattr(r, "usage", None))
        calls = [o for o in (r.output or []) if getattr(o, "type", "") == "function_call"]
        if not calls:
            return (r.output_text or "").strip(), usage
        for c in calls:  # echo the calls back (minimal form; nothing is stored server-side)
            items.append({"type": "function_call", "call_id": c.call_id, "name": c.name, "arguments": c.arguments or "{}"})
        for c in calls:
            if len(usage.tools) >= MAX_TOOL_CALLS:
                out = json.dumps({"error": "tool budget for this question is used up; answer with what you have"})
            else:
                usage.tools.append(c.name)
                try:
                    args = json.loads(c.arguments or "{}")
                except ValueError:
                    args = None
                if args is None:
                    out = json.dumps({"error": "arguments were not valid JSON"})
                elif c.name in docs.SPECS:
                    if graph is None and graph_factory is not None:
                        graph = graph_factory()
                    out = docs.run(c.name, args, graph) if graph is not None else json.dumps({"error": "documents are not available"})
                else:
                    try:
                        if cur is None and c.name in tools.SPECS:
                            cur = cursor_factory()
                        out = tools.run(c.name, args, cur, as_of)
                    except Exception as e:  # database errors: log the driver's reason (no user text), tell the model
                        log.warning("tool %s failed: %s | %s", c.name, type(e).__name__, " ".join(str(e).split())[:300])
                        out = json.dumps({"error": "The purchasing database couldn't answer right now. Say so; don't guess."})
            out = _clip(out)
            usage.evidence.append(out)
            items.append({"type": "function_call_output", "call_id": c.call_id, "output": out})
    return "I couldn't finish that within my step limit. Please ask a narrower question.", usage
