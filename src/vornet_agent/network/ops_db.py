"""Postgres/Neon operational DB layer for VORNET Agent."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from vornet_agent.config import settings

logger = logging.getLogger(__name__)

_pool: ConnectionPool | None = None
_cache: dict[tuple, tuple[float, object]] = {}
CACHE_TTL = 30  # detik

_ALLOWED_AUDIT_STATUS = {
    "started", "awaiting_approval", "applied", "rejected",
    "rolled_back", "failed", "completed", "success", "escalated", "error",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            settings.vornet_db_url or settings.effective_lg_db_url,
            min_size=1,
            max_size=5,
            timeout=15,
            kwargs={
                "autocommit": True,
                "row_factory": dict_row,
                "options": "-c statement_timeout=15000",
            },
        )
    return _pool


def query_all(sql: str, params: tuple = ()) -> list[dict]:
    with get_pool().connection() as conn:
        return conn.execute(sql, params).fetchall()


def query_one(sql: str, params: tuple = ()) -> dict | None:
    with get_pool().connection() as conn:
        return conn.execute(sql, params).fetchone()


def query_all_cached(sql: str, params: tuple = (), ttl: int = CACHE_TTL) -> list[dict]:
    key = (sql, params)
    now = time.time()
    hit = _cache.get(key)
    if hit and (now - hit[0]) < ttl:
        return hit[1]  # type: ignore
    data = query_all(sql, params)
    _cache[key] = (now, data)
    return data


def clear_cache() -> None:
    _cache.clear()


def execute(sql: str, params: tuple = ()) -> int:
    with get_pool().connection() as conn:
        cur = conn.execute(sql, params)
        return cur.rowcount


def add_audit(actor: str, action: str, target: str, detail: str, status: str = "success") -> None:
    safe_status = status if status in _ALLOWED_AUDIT_STATUS else "completed"
    try:
        with get_pool().connection() as conn:
            conn.execute(
                "INSERT INTO ai_tasks (task_type, status, summary, result, completed_at) "
                "VALUES (%s,%s,%s,%s::jsonb, now())",
                (
                    action,
                    safe_status,
                    f"{actor} -> {target}",
                    json.dumps({"actor": actor, "target": target, "detail": detail}),
                ),
            )
    except Exception as e:
        logger.warning("add_audit failed (actor=%s action=%s): %s", actor, action, e)


def get_latest_config(device_id: str) -> dict | None:
    return query_one(
        "SELECT version, content, note, created_at FROM config_snapshots "
        "WHERE device_id=%s ORDER BY version DESC LIMIT 1",
        (device_id,),
    )


def backup_config(device_id: str, note: str = "auto-backup before change") -> int:
    latest = get_latest_config(device_id)
    if not latest:
        dev = query_one("SELECT live_config FROM devices WHERE id=%s", (device_id,))
        content = (dev or {}).get("live_config") or ""
        if not content:
            raise ValueError(f"No existing config for device {device_id}")
        execute(
            "INSERT INTO config_snapshots (device_id, version, content, note, source) "
            "VALUES (%s,%s,%s,%s,%s)",
            (device_id, 1, content, "initial baseline (auto)", "system"),
        )
        return 1
    new_v = latest["version"] + 1
    execute(
        "INSERT INTO config_snapshots (device_id, version, content, note, source) "
        "VALUES (%s,%s,%s,%s,%s)",
        (device_id, new_v, latest["content"], note, "ai"),
    )
    return new_v


def update_config_content(device_id: str, new_content: str, note: str) -> int:
    latest = get_latest_config(device_id)
    if not latest:
        # fallback: buat v1 dulu dari live_config lama (jika ada), lalu v2
        dev = query_one("SELECT live_config FROM devices WHERE id=%s", (device_id,))
        old = (dev or {}).get("live_config") or ""
        execute(
            "INSERT INTO config_snapshots (device_id, version, content, note, source) "
            "VALUES (%s,%s,%s,%s,%s)",
            (device_id, 1, old, "initial baseline (auto)", "system"),
        )
        new_v = 2
    else:
        new_v = latest["version"] + 1

    execute(
        "INSERT INTO config_snapshots (device_id, version, content, note, source) "
        "VALUES (%s,%s,%s,%s,%s)",
        (device_id, new_v, new_content, note, "ai"),
    )
    execute("UPDATE devices SET live_config=%s, last_seen_at=now() WHERE id=%s", (new_content, device_id))
    clear_cache()
    return new_v


def rollback_config(device_id: str, version: int, note: str = "manual rollback") -> int:
    row = query_one(
        "SELECT content FROM config_snapshots WHERE device_id=%s AND version=%s",
        (device_id, version),
    )
    if not row:
        raise ValueError(f"Version {version} not found for {device_id}")
    latest = get_latest_config(device_id)
    new_v = (latest["version"] + 1) if latest else 1
    execute(
        "INSERT INTO config_snapshots (device_id, version, content, note, source) "
        "VALUES (%s,%s,%s,%s,%s)",
        (device_id, new_v, row["content"], f"rollback to v{version}: {note}", "ai"),
    )
    execute("UPDATE devices SET live_config=%s, last_seen_at=now() WHERE id=%s", (row["content"], device_id))
    clear_cache()
    return new_v
