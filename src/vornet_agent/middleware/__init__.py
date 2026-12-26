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

# Model kecil untuk summarization (hemat token & cepat)
_PROVIDER = os.getenv("MODEL_PROVIDER", "groq")
_TRIAGE_MODEL = os.getenv("TRIAGE_MODEL_NAME", "openai/gpt-oss-20b")
_SUMMARY_MODEL_ID = f"{_PROVIDER}:{_TRIAGE_MODEL}"

MIDDLEWARE = [
    # 1) Ringkas konteks lama kalau token > 4000; sisakan 10 pesan terakhir utuh
    SummarizationMiddleware(
        model=_SUMMARY_MODEL_ID,
        trigger=("tokens", int(os.getenv("SUMMARY_TRIGGER_TOKENS", "4000"))),
        keep=("messages", int(os.getenv("SUMMARY_KEEP_MESSAGES", "10"))),
    ),
    # 2) Failover: primary (120b) kena limit/error -> 20b -> llama 70b
    ModelFallbackMiddleware(
        "groq:openai/gpt-oss-20b",
        "groq:llama-3.3-70b-versatile",
    ),
    # 3) Batas iterasi supaya tidak loop & boros token
    ModelCallLimitMiddleware(run_limit=8),
    ToolCallLimitMiddleware(run_limit=12),
    # 4) Retry kalau tool gagal sementara
    ToolRetryMiddleware(max_retries=2),
]

__all__ = ["MIDDLEWARE"]