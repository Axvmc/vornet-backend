"""Alert tools backed by Neon Postgres."""

from __future__ import annotations
from langchain_core.tools import tool
from vornet_agent.network import ops_db


@tool
def resolve_alert(alert_id: str) -> str:
    """Mark alert as resolved."""
    n = ops_db.execute("UPDATE alerts SET status='resolved', resolved_at=now() WHERE id=%s", (alert_id,))
    return f"Alert {alert_id} resolved." if n else f"Alert {alert_id} not found."


@tool
def escalate_alert(alert_id: str) -> str:
    """Escalate alert to human (physical/ISP/hardware issue)."""
    n = ops_db.execute("UPDATE alerts SET status='escalated' WHERE id=%s", (alert_id,))
    return f"Alert {alert_id} escalated." if n else f"Alert {alert_id} not found."
