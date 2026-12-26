"""VORNET Agent graph."""

from __future__ import annotations

from langchain.agents import create_agent
from langchain.chat_models import init_chat_model

from vornet_agent.config import settings
from vornet_agent.memory import get_checkpointer
from vornet_agent.middleware import MIDDLEWARE
from vornet_agent.prompts import SYSTEM_PROMPT
from vornet_agent.tools import TOOLS

# max_retries=0 → 429 langsung lempar ke ModelFallbackMiddleware (tidak nunggu 22s)
primary_model = init_chat_model(
    settings.model_identifier,
    temperature=0,
    max_retries=0,
)

graph = create_agent(
    model=primary_model,
    tools=TOOLS,
    system_prompt=SYSTEM_PROMPT,
    middleware=MIDDLEWARE,
    checkpointer=get_checkpointer(),
    name="vornet-agent",
)