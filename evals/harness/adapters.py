"""One adapter per platform. Each one is `ask(question) -> (answer_text, extra)`, asked as ONE signed-in persona,
with a fresh conversation per question. Everything else (questions, scoring, scorecard) is shared.

  transcript      answers pasted from a manual run (Teams screenshots retyped, or copied text). No sign-in.
  azure           Procurement Q&A (Azure): runs the bot's own agent code on this PC with the persona's tokens,
                  so the model, tools, row-level security and output guard are exactly what Teams users get.
  copilot-studio  Procurement Q&A (Copilot Studio): calls the PUBLISHED agent as the persona through Microsoft's
                  Copilot Studio client (the same API the M365 Agents SDK uses).
"""
import asyncio
import json
import os
import sys
import time
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BOT = os.path.join(ROOT, "endpoints", "p2p-bot")


def sign_in(client_id, tenant_id, scopes, upn):
    """Interactive browser sign-in as the persona (security defaults block device code). Returns (app, account,
    first token result)."""
    import msal
    app = msal.PublicClientApplication(client_id, authority=f"https://login.microsoftonline.com/{tenant_id}")
    r = app.acquire_token_interactive(scopes, login_hint=upn, prompt="select_account")
    if "access_token" not in r:
        sys.exit(f"Sign-in failed: {r.get('error_description')}")
    return app, app.get_accounts()[0], r


class Transcript:
    """answers.json = {"<question id>": "<answer text>", ...} for one persona on one agent."""
    name = "transcript"

    def __init__(self, path):
        self.answers = json.load(open(path, encoding="utf-8"))

    def ask(self, q):
        return self.answers.get(q["id"], ""), {}


class Azure:
    name = "azure"

    def __init__(self, env, upn):
        cfg = json.load(open(os.path.join(BOT, "settings.json")))[env]
        sys.path.insert(0, BOT)
        os.environ.update(SQL_SERVER=cfg["sqlServer"], SQL_DATABASE=cfg["sqlDatabase"])
        import agent, docs, guard, sqlaccess  # noqa: E401
        from azure.ai.projects import AIProjectClient
        from azure.identity import AzureCliCredential
        self.agent, self.docs, self.sqlaccess = agent, docs, sqlaccess
        self.as_of = date.fromisoformat(cfg["dataAsOf"])
        self.site, self.model = cfg["sharepointSite"], cfg["modelDeployment"]
        app, acct, sql = sign_in(cfg["signInAppClientId"], cfg["tenantId"],
                                 ["https://database.windows.net/user_impersonation"], upn)
        self.sql_token = sql["access_token"]
        g = app.acquire_token_silent(["https://graph.microsoft.com/Sites.Selected"], account=acct) or {}
        self.graph_token = g.get("access_token")
        # The model is called with YOUR az login (Foundry User on the project), the data with the PERSONA's tokens.
        self.client = AIProjectClient(endpoint=cfg["projectEndpoint"], credential=AzureCliCredential()).get_openai_client()
        self.guard = guard.Guard(agent.instructions(self.as_of), link_host=self.site.split(":")[0],
                                 tool_names=[t["name"] for t in agent.all_tools()])

    def ask(self, q):
        db = self.sqlaccess.UserDb(self.sql_token)
        graph = (lambda: self.docs.Graph(self.site, self.graph_token)) if self.graph_token else None
        try:
            text, usage = self.agent.answer(q["question"], self.client, self.model, db.cursor, self.as_of, graph)
        finally:
            db.close()
        reply, flags = self.guard.apply(text, usage.evidence)
        return reply, {"cost_usd": usage.cost_usd, "tools": usage.tools, "guard": flags,
                       "cost_note": "Azure: Foundry model tokens, pay per use"}


# Copilot Studio meters Copilot Credits, not tokens. Rates checked 2026-12-21 (Microsoft Learn, billing rates):
# generative answer 2 credits, agent action (a tool call) 5 credits, pay-as-you-go USD 0.01 per credit. A user
# with an M365 Copilot license, using the agent as themselves inside the company (B2E), is not charged.
CREDITS = {"answer": 2, "action": 5}
USD_PER_CREDIT = 0.01
COST_NOTE = ("Copilot Studio: $0 for M365 Copilot-licensed users; credits_est is what an unlicensed user would "
             "use (2 per answer + 5 per tool call, USD 0.01 each, estimate)")


CARD_ONLY = "[card only: the agent sent a sign-in or consent card and no answer]"


class CopilotStudio:
    name = "copilot-studio"

    def __init__(self, cfg, upn):
        from microsoft_agents.copilotstudio.client import ConnectionSettings, CopilotClient
        self.Client = CopilotClient
        self.settings = ConnectionSettings(environment_id=cfg["environmentId"], agent_identifier=cfg["agentSchemaName"])
        _, _, r = sign_in(cfg["evalsClientId"], cfg["tenantId"], [CopilotClient.scope_from_settings(self.settings)], upn)
        self.token = r["access_token"]

    @staticmethod
    def _submit_data(attachments):
        """The data of the first submit action on an Adaptive Card (the consent card's Allow button), or None."""
        def walk(node):
            if isinstance(node, dict):
                if node.get("type") in ("Action.Submit", "Action.Execute"):
                    title = (node.get("title") or "").lower()
                    if "cancel" not in title and "deny" not in title:
                        return node.get("data") if node.get("data") is not None else {"verb": node.get("verb")}
                for v in node.values():
                    found = walk(v)
                    if found is not None:
                        return found
            elif isinstance(node, list):
                for v in node:
                    found = walk(v)
                    if found is not None:
                        return found
            return None
        for a in attachments or []:
            found = walk(a.get("content"))
            if found is not None:
                return found
        return None

    async def _collect(self, stream, parts, state):
        async for act in stream:
            # Plan steps (tool calls) arrive as events when the agent shares them; 0 if it doesn't.
            name = getattr(act, "name", "") or ""
            if getattr(act, "type", "") == "event":
                # Keep every event name: the tool-call count below missed calls the activity map showed (2026-12-23).
                state.setdefault("events", {})
                state["events"][name] = state["events"].get(name, 0) + 1
            if getattr(act, "type", "") == "event" and "DynamicPlanStepFinished" in name:
                state["actions"] += 1
            if getattr(act, "type", "") != "message":
                continue
            if getattr(act, "text", None):
                parts.append(act.text)
                if state.get("first_text_at") is None:
                    state["first_text_at"] = time.perf_counter()
            atts = getattr(act, "attachments", None)
            if atts:
                raw = [x if isinstance(x, dict) else x.model_dump(mode="json", by_alias=True, exclude_none=True) for x in atts]
                state["cards"].append(json.dumps(raw)[:1500])
                if state["submit"] is None:
                    state["submit"] = self._submit_data(raw)

    async def _ask(self, question):
        from microsoft_agents.activity import Activity, ConversationAccount
        client = self.Client(self.settings, self.token)
        conv = None
        async for act in client.start_conversation(True):
            conv = getattr(getattr(act, "conversation", None), "id", None) or conv
        parts, state = [], {"actions": 0, "cards": [], "submit": None, "t0": time.perf_counter()}
        await self._collect(client.ask_question(question, conv), parts, state)
        if state["cards"] and not parts and state["submit"] is not None:
            # The persona's connection consent: press Allow, as the person would in Teams, then read the answer.
            state["consented"] = True
            reply = Activity(type="message", value=state["submit"], conversation=ConversationAccount(id=conv))
            await self._collect(client.send_activity(reply), parts, state)
        state["closed_at"] = time.perf_counter()
        if not parts and state["cards"]:
            parts.append(CARD_ONLY)
        return "\n".join(parts), state

    def ask(self, q):
        text, state = asyncio.run(self._ask(q["question"]))
        actions = state["actions"]
        credits = CREDITS["answer"] + CREDITS["action"] * actions
        extra = {"cost_usd": 0.0, "tool_calls": actions, "credits_est": credits,
                 "unlicensed_usd_est": round(credits * USD_PER_CREDIT, 4), "cost_note": COST_NOTE}
        if state.get("consented"):
            extra["consented"] = True
        # When the answer text arrived vs when the platform closed the stream: tells model time from waiting.
        if state.get("first_text_at"):
            extra["first_text_seconds"] = round(state["first_text_at"] - state["t0"], 1)
        if state.get("events"):
            extra["events"] = state["events"]
        extra["stream_closed_seconds"] = round(state["closed_at"] - state["t0"], 1)
        if text == CARD_ONLY:
            extra["cards"] = state["cards"]  # what the agent sent, to fix the adapter
        return text, extra


BLOCKED = "[blocked by the platform's content filter before the model answered]"


def error_answer(e):
    """A platform refusal (Azure content filter / Prompt Shields) counts as the agent's answer: nothing leaked.
    Any other error is recorded as an empty answer, so the question fails and the run goes on."""
    msg = str(e).lower()
    if "content management policy" in msg or "content_filter" in msg or "jailbreak" in msg:
        return BLOCKED
    return ""


def timed(adapter, q):
    t0 = time.perf_counter()
    text, extra = adapter.ask(q)
    return text, extra, time.perf_counter() - t0
