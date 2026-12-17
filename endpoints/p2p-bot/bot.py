"""P2P Internal Azure Agent (slice 2: sign-in skeleton). Microsoft 365 Agents SDK app.

Teams sign-in (SSO) gives the bot the user's own token. 'whoami' shows who you are signed in as;
'sqlwho' proves the on-behalf-of exchange works by connecting to SQL AS YOU (row-level security
decides what you can count). No model, no tools yet: those are slice 3.
Logs never contain what a user typed.
"""
import logging
from os import environ

from microsoft_agents.activity import load_configuration_from_env
from microsoft_agents.authentication.msal import MsalConnectionManager
from microsoft_agents.hosting.core import (AgentApplication, Authorization, MemoryStorage, TurnContext, TurnState)
from microsoft_agents.hosting.fastapi import CloudAdapter

import sqlaccess
from helpers import command_of, upn_of

log = logging.getLogger("p2p-bot")
HANDLER = "P2P"
INSTANCE = (environ.get("WEBSITE_INSTANCE_ID") or "local")[:8]
KNOWN = ("whoami", "sqlwho")

cfg = load_configuration_from_env(environ)
STORAGE = MemoryStorage()  # slice 2 only: sign-in state is lost if the app scales to a 2nd instance
CONNECTIONS = MsalConnectionManager(**cfg)
ADAPTER = CloudAdapter(connection_manager=CONNECTIONS)
AUTH = Authorization(STORAGE, CONNECTIONS, **cfg)
APP = AgentApplication[TurnState](storage=STORAGE, adapter=ADAPTER, authorization=AUTH, **cfg)


@APP.conversation_update("membersAdded")
async def welcome(context: TurnContext, _state: TurnState):
    await context.send_activity("Hi. I'm the P2P agent (setup build). Say 'whoami' or 'sqlwho'.")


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
            await context.send_activity("Setup build: I only understand 'whoami' and 'sqlwho' so far.")
    except Exception as e:  # never echo user text
        # Log the class and, for database/driver errors only, the first 300 chars of the driver's message
        # (SQL error numbers and login/network reasons). HTTP errors carry URLs, so those log the class only.
        detail = ""
        if type(e).__module__.split(".")[0] in ("mssql_python", "pyodbc") or cmd == "sqlwho":
            detail = " | " + " ".join(str(e).split())[:300]
        log.warning("turn failed: %s%s", type(e).__name__, detail)
        await context.send_activity(f"That failed ({type(e).__name__}). It's logged for the admin.")
