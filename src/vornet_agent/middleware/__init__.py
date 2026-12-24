"""Middleware in execution order."""

from __future__ import annotations

from langchain.agents.middleware import (
    ModelCallLimitMiddleware,
    ToolCallLimitMiddleware,
    ToolRetryMiddleware,
)

MIDDLEWARE = [
    ModelCallLimitMiddleware(run_limit=8),
    ToolCallLimitMiddleware(run_limit=12),
    ToolRetryMiddleware(max_retries=2),
]

__all__ = ["MIDDLEWARE"]
