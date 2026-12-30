"""Network tools backed by Neon Postgres + optional Secure SSH driver."""

from __future__ import annotations

import difflib
import os
from langchain_core.tools import tool
from langgraph.types import interrupt

from vornet_agent.network import ops_db, ssh_driver


def _use_ssh(dev: dict) -> bool:
    if os.getenv("DEMO_MODE", "false").lower() == "true":
        return False
    mode = os.getenv("NETWORK_DRIVER", "sim").lower()
    return mode == "ssh" and bool(dev.get("ssh_host"))


@tool
async def list_devices() -> str:
    """List all network devices with ID, name, IP, vendor, site, status."""
    rows = ops_db.query_all("SELECT id::text, name, ip, vendor, site, status FROM devices ORDER BY name")
    if not rows:
        return "No devices found."
    return "\n".join(
        f"{r['id']} | {r['name']} | {r['ip']} | {r['vendor']} | {r['site']} | {r['status']}"
        for r in rows
    )


@tool
async def list_alerts(status: str = "open") -> str:
    """List alerts by status ('open' or 'all')."""
    if status == "all":
        rows = ops_db.query_all("SELECT * FROM alerts ORDER BY first_seen_at DESC")
    else:
        rows = ops_db.query_all(
            "SELECT * FROM alerts WHERE status=%s ORDER BY first_seen_at DESC", (status,)
        )
    if not rows:
        return "No alerts found."
    return "\n".join(
        f"[{r['level'].upper()}] {r['id']} @ {r['device_id']} | {r['title']} | {r['description']} | status={r['status']}"
        for r in rows
    )


@tool
async def diagnose_device(device_id: str) -> str:
    """Compact full context for a device: status + abnormal interfaces + alerts + config version."""
    dev = ops_db.query_one(
        "SELECT id::text, name, ip, vendor, site, status, ssh_host, ssh_port, ssh_user, live_config FROM devices WHERE id=%s",
        (device_id,),
    )
    if not dev:
        return f"Device {device_id} not found."

    ifaces = ops_db.query_all(
        "SELECT name, status, rx_errors, tx_utilization, description FROM interfaces WHERE device_id=%s",
        (device_id,),
    )
    bad = [
        i for i in ifaces
        if (i.get("rx_errors") or 0) > 0 or (i.get("status") or "").lower() != "up"
    ]
    alerts = ops_db.query_all(
        "SELECT id::text, level, title, status FROM alerts WHERE device_id=%s ORDER BY first_seen_at DESC LIMIT 5",
        (device_id,),
    )
    latest = ops_db.get_latest_config(device_id)

    lines = [f"Device {dev['id']} ({dev['name']}) status={dev['status']} vendor={dev['vendor']} site={dev['site']}"]
    if bad:
        for i in bad:
            lines.append(
                f"  ABNORMAL {i['name']}: status={i['status']} rx_errors={i['rx_errors']} "
                f"util={i['tx_utilization']}% desc={i['description']}"
            )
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
async def get_running_config(device_id: str) -> str:
    """Read live running config ONCE for a device (SSH if enabled, else DB)."""
    dev = ops_db.query_one(
        "SELECT id::text, name, ip, vendor, ssh_host, ssh_port, ssh_user, live_config FROM devices WHERE id=%s",
        (device_id,),
    )
    if not dev:
        return f"Device {device_id} not found."

    if _use_ssh(dev):
        res = await ssh_driver.ssh_get_running_config(dev)
        if not res.ok:
            return f"SSH read failed: {res.stderr}"
        content = res.stdout
    else:
        content = dev.get("live_config") or ""

    if not content:
        return f"No live config for {device_id}."

    lines = content.splitlines()
    shown = "\n".join(lines[:60])
    suffix = f"\n... ({len(lines)-60} lines truncated)" if len(lines) > 60 else ""
    latest = ops_db.get_latest_config(device_id)
    v = latest["version"] if latest else 0
    return f"# {device_id} live config (snapshot v{v})\n{shown}{suffix}"


@tool
async def propose_and_apply_config_change(device_id: str, new_commands: str, reason: str) -> str:
    """Propose config change; requires human approval via interrupt(); auto-backup + verify + rollback."""
    dev = ops_db.query_one(
        "SELECT id::text, name, ip, vendor, ssh_host, ssh_port, ssh_user, live_config FROM devices WHERE id=%s",
        (device_id,),
    )
    if not dev:
        return f"Device {device_id} not found."

    if _use_ssh(dev):
        cur = await ssh_driver.ssh_get_running_config(dev)
        if not cur.ok:
            return f"SSH read failed: {cur.stderr}"
        old_cfg = cur.stdout
    else:
        old_cfg = dev.get("live_config") or ""
        if not old_cfg:
            return f"Device {device_id} has no live config."

    if new_commands.strip().startswith("hostname"):
        new_cfg = new_commands
    else:
        new_cfg = old_cfg.rstrip() + "\n" + new_commands.strip() + "\n"

    if new_cfg.strip() == old_cfg.strip():
        ops_db.add_audit("ai", "config_noop", device_id, "config identical; skip", "completed")
        return f"Config {device_id} sudah sama dengan usulan. Tidak ada perubahan diterapkan."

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

    if _use_ssh(dev):
        apply_res = await ssh_driver.ssh_apply_config(dev, new_commands)
        if not apply_res.ok:
            ops_db.add_audit("ai", "config_apply_failed", device_id, apply_res.stderr, "failed")
            return f"Apply SSH gagal: {apply_res.stderr}"

        after = await ssh_driver.ssh_get_running_config(dev)
        if not after.ok:
            rb = await ssh_driver.ssh_apply_config(dev, old_cfg)
            rb_v = ops_db.rollback_config(device_id, backup_v, note="auto-rollback: verify failed")
            ops_db.add_audit(
                "ai-auto", "auto_rollback", device_id,
                f"verify failed; restored v{backup_v} as v{rb_v}; rb_ok={rb.ok}", "rollback"
            )
            return f"Verify gagal setelah apply. Auto-rollback ke v{backup_v} (aktif v{rb_v})."

        new_v = ops_db.update_config_content(device_id, after.stdout or new_cfg, note=f"applied via SSH: {reason}")
    else:
        new_v = ops_db.update_config_content(device_id, new_cfg, note=f"applied by AI: {reason}")

    ops_db.add_audit(
        "ai", "config_applied", device_id,
        f"backup=v{backup_v}, applied=v{new_v}, reason={reason}", "success"
    )
    return f"SUCCESS: config diterapkan pada {device_id}. Auto-backup=v{backup_v}, config baru=v{new_v}.\nDiff:\n{diff}"


@tool
async def rollback_device_config(device_id: str, target_version: int) -> str:
    """Rollback a device configuration to a previous snapshot version."""
    dev = ops_db.query_one(
        "SELECT id::text, name, ip, vendor, ssh_host, ssh_port, ssh_user FROM devices WHERE id=%s",
        (device_id,),
    )
    if not dev:
        return f"Device {device_id} not found."

    row = ops_db.query_one(
        "SELECT content FROM config_snapshots WHERE device_id=%s AND version=%s",
        (device_id, target_version),
    )
    if not row:
        return f"Version {target_version} not found for {device_id}."

    if _use_ssh(dev):
        res = await ssh_driver.ssh_apply_config(dev, row["content"])
        if not res.ok:
            return f"Rollback SSH gagal: {res.stderr}"
        new_v = ops_db.rollback_config(device_id, target_version, note="manual/ai rollback (SSH)")
    else:
        new_v = ops_db.rollback_config(device_id, target_version, note="manual/ai rollback")

    ops_db.add_audit("ai", "config_rollback", device_id, f"restored v{target_version} as v{new_v}", "success")
    return f"SUCCESS: {device_id} rollback ke v{target_version} (aktif sebagai v{new_v})."


@tool
async def get_device_health(device_id: str) -> str:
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
    bad = [
        i for i in ifaces
        if (i.get("rx_errors") or 0) > 0 or (i.get("status") or "").lower() != "up"
    ]
    latest = ops_db.get_latest_config(device_id)
    lines = [f"Device {dev['id']} ({dev['name']}) status={dev['status']} vendor={dev['vendor']} site={dev['site']}"]
    if bad:
        for i in bad:
            lines.append(
                f"  ABNORMAL {i['name']}: status={i['status']} rx_errors={i['rx_errors']} "
                f"util={i['tx_utilization']}% desc={i['description']}"
            )
    else:
        lines.append("  All interfaces healthy.")
    if latest:
        lines.append(f"  latest_config=v{latest['version']} note={latest['note']}")
    return "\n".join(lines)


# ===== BARU: test SSH + helper polling (nggak wajib dipanggil AI) =====

@tool
async def test_device_ssh(device_id: str) -> str:
    """Test SSH connection end-to-end to a device (auth + network + host-key)."""
    dev = ops_db.query_one(
        "SELECT id::text, name, ip, vendor, ssh_host, ssh_port, ssh_user, ssh_password FROM devices WHERE id=%s",
        (device_id,),
    )
    if not dev:
        return f"Device {device_id} not found."
    if not dev.get("ssh_host"):
        return f"Device {device_id} belum punya ssh_host. Register SSH dulu."
    res = await ssh_driver.ssh_test_connection(dev)
    if not res.ok:
        return f"SSH test FAILED untuk {dev['name']}: {res.stderr}"
    return f"SSH test OK untuk {dev['name']}:\n{res.stdout[:400]}"


async def poll_devices_once() -> int:
    """Satu putaran cek health semua device yang ssh_registered=true.

    Return jumlah device yang berhasil dicek. Dipanggil dari scheduler/cron,
    bukan dari AI tool (biar nggak numpuk di conversation).
    """
    try:
        rows = ops_db.query_all(
            "SELECT id::text, name, ip, vendor, ssh_host, ssh_port, ssh_user, ssh_password "
            "FROM devices WHERE ssh_registered=true AND ssh_host IS NOT NULL"
        )
    except Exception:
        return 0

    checked = 0
    for d in rows or []:
        try:
            r = await ssh_driver.ssh_verify_health(d)
            status = "up" if r.get("ok") else "down"
            # Update kolom status + last_seen_at kalau ops_db punya helper-nya.
            updater = getattr(ops_db, "update_device_status", None)
            if callable(updater):
                updater(d["id"], status)
            checked += 1
        except Exception:
            continue
    return checked