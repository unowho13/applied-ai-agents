"""Azure Functions entry point (Python, Flex Consumption): the Agents SDK FastAPI app behind /api/messages."""
import os
import sys

import azure.functions as func
from fastapi import FastAPI, Request
from microsoft_agents.hosting.fastapi import JwtAuthorizationMiddleware, start_agent_process

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bot import ADAPTER, APP, cfg  # noqa: E402

api = FastAPI()
api.state.agent_configuration = cfg  # token validation settings (the bot identity)
api.add_middleware(JwtAuthorizationMiddleware)


@api.post("/api/messages")
async def messages(request: Request):
    return await start_agent_process(request, APP, ADAPTER)


app = func.AsgiFunctionApp(app=api, http_auth_level=func.AuthLevel.ANONYMOUS)
