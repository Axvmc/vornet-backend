"""Long-term memory (Postgres/Neon)."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncIterator, Iterator

from langgraph.store.postgres import PostgresStore
from langgraph.store.postgres.aio import AsyncPostgresStore

from vornet_agent.config import settings

logger = logging.getLogger(__name__)


def _db_url() -> str:
    url = settings.effective_lg_db_url
    if not url:
        raise RuntimeError("Database URL not configured in .env")
    return url


@contextlib.contextmanager
def generate_sync_store() -> Iterator[object]:
    with PostgresStore.from_conn_string(_db_url()) as store:
        store.setup()
        logger.info("long-term memory: postgres (sync)")
        yield store


@contextlib.asynccontextmanager
async def generate_store() -> AsyncIterator[object]:
    async with AsyncPostgresStore.from_conn_string(_db_url()) as store:
        await store.setup()
        logger.info("long-term memory: postgres (neon)")
        yield store
