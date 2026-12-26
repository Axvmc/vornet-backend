"""Middleware in execution order."""

from __future__ import annotations

import os

from langchain.agents.middleware import (
    ModelCallLimitMiddleware,
    ModelFallbackMiddleware,
    SummarizationMiddleware,
    ToolCallLimitMiddleware,
    ToolRetryMiddleware,
)

_PROVIDER = os.getenv("MODEL_PROVIDER", "groq")
_TRIAGE_MODEL = os.getenv("TRIAGE_MODEL_NAME", "openai/gpt-oss-20b")
_SUMMARY_MODEL_ID = f"{_PROVIDER}:{_TRIAGE_MODEL}"

MIDDLEWARE = [
    SummarizationMiddleware(
        model=_SUMMARY_MODEL_ID,
        trigger=("tokens", int(os.getenv("SUMMARY_TRIGGER_TOKENS", "4000"))),
        keep=("messages", int(os.getenv("SUMMARY_KEEP_MESSAGES", "10"))),
    ),
    # Failover: primary (gpt-oss-120b) kena 429/error -> coba 20b -> llama 70b
    ModelFallbackMiddleware(
        "groq:openai/gpt-oss-20b",
        "groq:llama-3.3-70b-versatile",
    ),
    ModelCallLimitMiddleware(run_limit=8),
    ToolCallLimitMiddleware(run_limit=12),
    ToolRetryMiddleware(max_retries=2),
]

__all__ = ["MIDDLEWARE"]