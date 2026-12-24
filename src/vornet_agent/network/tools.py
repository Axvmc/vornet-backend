"""Network tools backed by Neon Postgres."""

from __future__ import annotations

import difflib
from langchain_core.tools import tool
from langgraph.types import interrupt

from vornet_agent.network import ops_db


@tool
def list_devices() -> str:
    """List all network devices with ID, name, IP, vendor, site, status."""
    rows = ops_db.query_all("SELECT id::text, name, ip, vendor, site, status FROM devices ORDER BY name")
    if not rows:
        return "No devices found."
    return "\n".join(
        f"{r['id']} | {r['name']} | {r['ip']} | {r['vendor']} | {r['site']} | {r['status']}"
        for r in rows
    )


@tool
def list_alerts(status: str = "open") -> str:
    """List alerts by status ('open' or 'all')."""
    if status == "all":
        rows = ops_db.query_all("SELECT * FROM alerts ORDER BY first_seen_at DESC")
    else:
        rows = ops_db.query_all("SELECT * FROM alerts WHERE status=%s ORDER BY first_seen_at DESC", (status,))
    if not rows:
        return "No alerts found."
    return "\n".join(
        f"[{r['level'].upper()}] {r['id']} @ {r['device_id']} | {r['title']} | {r['description']} | status={r['status']}"
        for r in rows
    )


@tool
def diagnose_device(device_id: str) -> str:
    """Compact full context for a device: status + abnormal interfaces + alerts + config version."""
    dev = ops_db.query_one(
        "SELECT id::text, name, ip, vendor, site, status, live_config FROM devices WHERE id=%s",
        (device_id,),
    )
    if not dev:
        return f"Device {device_id} not found."

    ifaces = ops_db.query_all(
        "SELECT name, status, rx_errors, tx_utilization, description FROM interfaces WHERE device_id=%s",
        (device_id,),
    )
    bad = [i for i in ifaces if i["rx_errors"] > 0 or i["status"] != "up"]
    alerts = ops_db.query_all(
        "SELECT id::text, level, title, status FROM alerts WHERE device_id=%s ORDER BY first_seen_at DESC LIMIT 5",
        (device_id,),
    )
    latest = ops_db.get_latest_config(device_id)

    lines = [f"Device {dev['id']} ({dev['name']}) status={dev['status']} vendor={dev['vendor']} site={dev['site']}"]
    if bad:
        for i in bad:
            lines.append(f"  ABNORMAL {i['name']}: status={i['status']} rx_errors={i['rx_errors']} util={i['tx_utilization']}% desc={i['description']}")
    else:
        lines.append("  All interfaces healthy.")
    if alerts:
        for a in alerts:
            lines.append(f"  [{a['level'].upper()}] {a['id']} | {a['title']} | {a['status']}")
    else:
        lines.append("  No alerts.")
    if latest:
        lines.append(f"  latest_config=v{latest['version']} note={latest['note']}")
    return "\n".join(lines)


@tool
def get_running_config(device_id: str) -> str:
    """Read live running config ONCE for a device."""
    dev = ops_db.query_one("SELECT live_config FROM devices WHERE id=%s", (device_id,))
    if not dev or not dev.get("live_config"):
        return f"No live config for {device_id}."
    lines = dev["live_config"].splitlines()
    shown = "\n".join(lines[:60])
    suffix = f"\n... ({len(lines)-60} lines truncated)" if len(lines) > 60 else ""
    latest = ops_db.get_latest_config(device_id)
    v = latest["version"] if latest else 0
    return f"# {device_id} live config (snapshot v{v})\n{shown}{suffix}"


@tool
def propose_and_apply_config_change(device_id: str, new_commands: str, reason: str) -> str:
    """Propose config change; requires human approval via interrupt(); auto-backup + verify."""
    dev = ops_db.query_one("SELECT live_config FROM devices WHERE id=%s", (device_id,))
    if not dev or not dev.get("live_config"):
        return f"Device {device_id} not found or has no live config."

    old_cfg = dev["live_config"]
    if new_commands.strip().startswith("hostname"):
        new_cfg = new_commands
    else:
        new_cfg = old_cfg.rstrip() + "\n" + new_commands.strip() + "\n"

    diff = "\n".join(difflib.unified_diff(
        old_cfg.splitlines(), new_cfg.splitlines(),
        fromfile=f"{device_id} (running)", tofile=f"{device_id} (proposed)", lineterm="",
    ))

    decision = interrupt({
        "type": "config_approval",
        "device_id": device_id,
        "reason": reason,
        "diff": diff,
        "question": "Setujui perubahan konfigurasi ini? Reply 'approved' atau 'rejected'.",
    })

    if str(decision).strip().lower() not in ("approved", "approve", "yes", "ya"):
        ops_db.add_audit("human", "config_rejected", device_id, f"reason={reason}", "rejected")
        return f"Perubahan config pada {device_id} DITOLAK operator."

    backup_v = ops_db.backup_config(device_id, note=f"auto-backup before change: {reason}")
    new_v = ops_db.update_config_content(device_id, new_cfg, note=f"applied by AI: {reason}")
    ops_db.add_audit("ai", "config_applied", device_id, f"backup=v{backup_v}, applied=v{new_v}, reason={reason}", "success")
    return f"SUCCESS: config diterapkan pada {device_id}. Auto-backup=v{backup_v}, config baru=v{new_v}.\nDiff:\n{diff}"


@tool
def rollback_device_config(device_id: str, target_version: int) -> str:
    """Rollback a device configuration to a previous snapshot version."""
    try:
        new_v = ops_db.rollback_config(device_id, target_version, note="manual/ai rollback")
        ops_db.add_audit("ai", "config_rollback", device_id, f"restored v{target_version} as v{new_v}", "success")
        return f"SUCCESS: {device_id} rollback ke v{target_version} (aktif sebagai v{new_v})."
    except Exception as exc:
        return f"Rollback gagal: {exc}"

@tool
def get_device_health(device_id: str) -> str:
    """Get device status, abnormal interfaces, and latest config version."""
    dev = ops_db.query_one(
        "SELECT id::text, name, status, vendor, site FROM devices WHERE id=%s",
        (device_id,),
    )
    if not dev:
        return f"Device {device_id} not found."
    ifaces = ops_db.query_all(
        "SELECT name, status, rx_errors, tx_utilization, description FROM interfaces WHERE device_id=%s",
        (device_id,),
    )
    bad = [i for i in ifaces if i["rx_errors"] > 0 or i["status"] != "up"]
    latest = ops_db.get_latest_config(device_id)
    lines = [f"Device {dev['id']} ({dev['name']}) status={dev['status']} vendor={dev['vendor']} site={dev['site']}"]
    if bad:
        for i in bad:
            lines.append(f"  ABNORMAL {i['name']}: status={i['status']} rx_errors={i['rx_errors']} util={i['tx_utilization']}% desc={i['description']}")
    else:
        lines.append("  All interfaces healthy.")
    if latest:
        lines.append(f"  latest_config=v{latest['version']} note={latest['note']}")
    return "\n".join(lines)
