"""P2P Internal Azure Agent. Microsoft 365 Agents SDK app.

Teams sign-in (SSO) gives the bot the user's own token. Every question is answered by gpt-4.1-mini with fixed
read-only tools that query SQL AS THE USER (on-behalf-of token), so row-level security decides what they see.
'whoami' and 'sqlwho' stay as admin checks. Logs never contain what a user typed: only tool names, token counts,
cost and guard flags.
"""
import asyncio
import json
import logging
import time
from datetime import date
from os import environ

from microsoft_agents.activity import Activity, load_configuration_from_env
from microsoft_agents.authentication.msal import MsalConnectionManager
from microsoft_agents.hosting.core import (AgentApplication, Authorization, MemoryStorage, TurnContext, TurnState)
from microsoft_agents.hosting.fastapi import CloudAdapter

import agent
import docs
import limits
import sqlaccess
from guard import Guard
from helpers import command_of, upn_of

log = logging.getLogger("p2p-bot")
HANDLER = "P2P"
INSTANCE = (environ.get("WEBSITE_INSTANCE_ID") or "local")[:8]
KNOWN = ("whoami", "sqlwho")  # admin checks; anything else is a question for the model

cfg = load_configuration_from_env(environ)
def _storage():
    """Sign-in (OAuth flow) state must survive across instances and restarts: Teams' token-exchange call often
    lands on a different request than the message that started sign-in. Blob storage via the Function's own
    identity in Azure; in-memory only for local tests."""
    url = environ.get("USAGE_BLOB_ENDPOINT")
    if not url:
        return MemoryStorage()
    from azure.identity.aio import DefaultAzureCredential as AsyncCredential
    from microsoft_agents.storage.blob import BlobStorage, BlobStorageConfig
    return BlobStorage(BlobStorageConfig(container_name="p2p-bot-state", url=url,
                                         credential=AsyncCredential(exclude_interactive_browser_credential=True)))


STORAGE = _storage()
CONNECTIONS = MsalConnectionManager(**cfg)
ADAPTER = CloudAdapter(connection_manager=CONNECTIONS)
AUTH = Authorization(STORAGE, CONNECTIONS, **cfg)
APP = AgentApplication[TurnState](storage=STORAGE, adapter=ADAPTER, authorization=AUTH, **cfg)


MODEL = environ.get("MODEL_DEPLOYMENT", "gpt-4.1-mini")
AS_OF = date.fromisoformat(environ.get("DATA_AS_OF", "2026-11-30"))  # the demo data's "today"
FILE_TYPES = ("application/vnd.microsoft.teams.file.download.info", "image/", "application/pdf", "application/octet-stream")
_cache = {}


def _credential():
    if "cred" not in _cache:
        from azure.identity import DefaultAzureCredential  # the Function's system identity in Azure
        _cache["cred"] = DefaultAzureCredential(exclude_interactive_browser_credential=True)
    return _cache["cred"]


def _model():
    if "model" not in _cache:
        from azure.ai.projects import AIProjectClient
        project = AIProjectClient(endpoint=environ["PROJECT_ENDPOINT"], credential=_credential())
        _cache["model"] = project.get_openai_client().with_options(max_retries=2, timeout=60)
    return _cache["model"]


def _limits():
    if "limits" not in _cache:
        _cache["limits"] = limits.Limits(limits.BlobCounters(environ["USAGE_BLOB_ENDPOINT"], _credential()))
    return _cache["limits"]


def _guard():
    if "guard" not in _cache:
        _cache["guard"] = Guard(agent.instructions(AS_OF), link_host=environ.get("SHAREPOINT_SITE", "").split(":")[0],
                                tool_names=[t["name"] for t in agent.all_tools()])
    return _cache["guard"]


def _has_file(activity):
    return any(str(getattr(a, "content_type", "") or "").startswith(FILE_TYPES) for a in (activity.attachments or []))


@APP.conversation_update("membersAdded")
async def welcome(context: TurnContext, _state: TurnState):
    await context.send_activity("Hi. I'm the Corvane P2P assistant. Ask me about purchase orders, invoices, payments, "
                                "vendors, contracts, budgets or spend. I only show records you're allowed to see, and I can't change anything.")


@APP.error
async def on_error(context: TurnContext, err: Exception):
    # Logged at warning level so it shows in App Insights; class name only, never user text.
    log.warning("turn error on instance %s: %s", INSTANCE, type(err).__name__)
    await context.send_activity(f"Something went wrong ({type(err).__name__}). It's logged for the admin.")


@APP.activity("message", auth_handlers=[HANDLER])
async def on_message(context: TurnContext, _state: TurnState):
    cmd = command_of(context.activity.text)
    log.warning("turn: command=%s instance=%s", cmd if cmd in KNOWN else "other", INSTANCE)  # never the text itself
    try:
        tok = await APP.auth.get_token(context, HANDLER)
        if cmd == "whoami":
            await context.send_activity(f"You are signed in as {upn_of(tok.token) or 'unknown'}.")
        elif cmd == "sqlwho":
            ex = await APP.auth.exchange_token(context, [sqlaccess.SQL_SCOPE], HANDLER)
            user, pos = sqlaccess.who_am_i(ex.token)
            await context.send_activity(f"SQL sees me as {user}; I can see {pos} purchase orders.")
        else:
            await ask(context, tok.token)
    except Exception as e:  # never echo user text
        # Log the class and, for database/driver errors only, the first 300 chars of the driver's message
        # (SQL error numbers and login/network reasons). HTTP errors carry URLs, so those log the class only.
        detail = ""
        if type(e).__module__.split(".")[0] in ("mssql_python", "pyodbc") or cmd == "sqlwho":
            detail = " | " + " ".join(str(e).split())[:300]
        log.warning("turn failed: %s%s", type(e).__name__, detail)
        await context.send_activity(f"That failed ({type(e).__name__}). It's logged for the admin.")


async def ask(context: TurnContext, user_token):
    t0 = time.perf_counter()
    m = {"event": "p2p_question", "instance": INSTANCE}
    try:
        reason = limits.switch_state()
        if not reason:
            reason = await asyncio.to_thread(_limits().check, upn_of(user_token))
        if reason:
            m["blocked"] = reason
            await context.send_activity(limits.MESSAGES[reason])
            return
        if _has_file(context.activity):
            m["file_ignored"] = True
            await context.send_activity("I can't open files or images here. I only read purchasing records.")
        question = (context.activity.text or "").strip()[:2000]
        if not question:
            return
        await context.send_activity(Activity(type="typing"))
        # Two on-behalf-of tokens for the same person: one for SQL, one for SharePoint (Graph).
        ex = await APP.auth.exchange_token(context, [sqlaccess.SQL_SCOPE], HANDLER)
        gx = await APP.auth.exchange_token(context, [docs.GRAPH_SCOPE], HANDLER)
        db = sqlaccess.UserDb(ex.token)
        graph = lambda: docs.Graph(environ["SHAREPOINT_SITE"], gx.token)  # noqa: E731
        try:
            text, usage = await asyncio.to_thread(agent.answer, question, _model(), MODEL, db.cursor, AS_OF, graph)
        finally:
            db.close()
        reply, flags = _guard().apply(text, usage.evidence)
        total = await asyncio.to_thread(_limits().record, usage.cost_usd)
        m.update(model_calls=usage.model_calls, tools=usage.tools, input_tokens=usage.input_tokens,
                 cached_input_tokens=usage.cached_input_tokens, output_tokens=usage.output_tokens,
                 cost_usd=usage.cost_usd, day_cost_usd=total, **{"guard_" + k: v for k, v in flags.items()})
        await context.send_activity(reply)
    finally:
        m["ms"] = int((time.perf_counter() - t0) * 1000)
        log.warning("p2p_metrics %s", json.dumps(m))  # no question text, no user name
