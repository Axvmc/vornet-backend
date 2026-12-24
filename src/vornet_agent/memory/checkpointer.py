"""Short-term memory (thread state) - Postgres checkpointer for Neon."""

from __future__ import annotations

import logging

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg_pool import ConnectionPool

from vornet_agent.config import settings

logger = logging.getLogger(__name__)

_pool: ConnectionPool | None = None
_saver: PostgresSaver | None = None


def get_checkpointer():
    global _pool, _saver
    if _saver is not None:
        return _saver

    if settings.is_server_managed:
        return None

    db_url = settings.effective_lg_db_url
    if not db_url:
        raise RuntimeError("Database URL not configured")

    _pool = ConnectionPool(
        db_url,
        min_size=1,
        max_size=5,
        kwargs={"autocommit": True, "prepare_threshold": 0},
    )
    _saver = PostgresSaver(_pool)
    _saver.setup()
    logger.info("checkpointer: postgres (neon)")
    return _saver
