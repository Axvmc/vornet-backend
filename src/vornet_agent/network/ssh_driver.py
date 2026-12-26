"""Secure SSH driver: key-based, strict host-key, bastion (ProxyJump), allowlist.

Dipakai untuk eksekusi nyata ke Router/Switch/AP.
Kalau NETWORK_DRIVER=sim, sistem tetap pakai simulasi DB (ops_db.live_config).
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from pathlib import Path

import asyncssh

from vornet_agent.config import settings

# Allowlist perintah read-only per vendor
READ_ALLOWLIST: dict[str, list[str]] = {
    "mikrotik_routeros": [
        "/interface print",
        "/interface print detail",
        "/export compact",
        "/ip address print",
        "/ip route print",
        "/system resource print",
        "/system identity print",
        "/log print",
    ],
    "cisco_ios": [
        "show running-config",
        "show ip interface brief",
        "show interfaces",
        "show ip route",
        "show version",
        "show logging",
        "show cdp neighbors detail",
        "show lldp neighbors detail",
    ],
    "linux": [
        "cat /etc/config/network",
        "cat /etc/config/wireless",
        "ip addr show",
        "ip route show",
        "uptime",
    ],
}

RUNNING_CONFIG_CMD: dict[str, str] = {
    "mikrotik_routeros": "/export compact",
    "cisco_ios": "show running-config",
    "linux": "cat /etc/config/network",
}

WRITE_BLOCKED_TOKENS = {"reload", "reboot", "erase", "format", "factory-reset"}


@dataclass
class SshResult:
    ok: bool
    stdout: str = ""
    stderr: str = ""


def _ssh_key_path() -> str | None:
    p = os.getenv("SSH_KEY_PATH") or getattr(settings, "ssh_key_path", "")
    if p and Path(p).exists():
        return str(p)
    return None


def _known_hosts() -> str | None:
    p = os.getenv("SSH_KNOWN_HOSTS") or getattr(settings, "ssh_known_hosts", "")
    if p and Path(p).exists():
        return str(p)
    return None


async def _open(device: dict) -> asyncssh.SSHClientConnection:
    bastion_host = os.getenv("BASTION_HOST") or getattr(settings, "bastion_host", "")
    bastion_port = int(os.getenv("BASTION_PORT", "22"))
    bastion_user = os.getenv("BASTION_USER", "vornet-agent")

    kwargs: dict = dict(
        port=int(device.get("ssh_port") or 22),
        username=device.get("ssh_user") or "vornet",
        client_keys=[_ssh_key_path()] if _ssh_key_path() else None,
        known_hosts=_known_hosts(),
        connect_timeout=15,
    )
    if bastion_host:
        # ProxyJump via bastion
        kwargs["tunnel"] = f"{bastion_user}@{bastion_host}:{bastion_port}"

    return await asyncssh.connect(device["ssh_host"], **kwargs)


async def ssh_read(device: dict, command: str) -> SshResult:
    vendor = device.get("vendor", "")
    allowed = READ_ALLOWLIST.get(vendor, [])
    if not any(command.strip().startswith(a) for a in allowed):
        return SshResult(False, "", f"Command not in allowlist for vendor {vendor}")

    try:
        async with await _open(device) as conn:
            res = await asyncio.wait_for(conn.run(command, check=False), timeout=30)
            return SshResult(True, res.stdout or "", res.stderr or "")
    except Exception as e:
        return SshResult(False, "", f"SSH read failed: {e}")


async def ssh_get_running_config(device: dict) -> SshResult:
    vendor = device.get("vendor", "")
    cmd = RUNNING_CONFIG_CMD.get(vendor, "")
    if not cmd:
        return SshResult(False, "", f"Unknown vendor: {vendor}")
    try:
        async with await _open(device) as conn:
            res = await asyncio.wait_for(conn.run(cmd, check=False), timeout=30)
            return SshResult(True, res.stdout or "", res.stderr or "")
    except Exception as e:
        return SshResult(False, "", f"SSH get running-config failed: {e}")


async def ssh_apply_config(device: dict, commands: str) -> SshResult:
    """Apply config. HARUS dipanggil setelah approval manusia + backup."""
    lower = commands.lower()
    for token in WRITE_BLOCKED_TOKENS:
        if token in lower:
            return SshResult(False, "", f"Blocked token in config: {token}")

    vendor = device.get("vendor", "")
    try:
        async with await _open(device) as conn:
            if vendor == "cisco_ios":
                res = await asyncio.wait_for(
                    conn.run(f"configure terminal\n{commands}\nend\nwrite memory\n", check=False),
                    timeout=60,
                )
            else:
                res = await asyncio.wait_for(conn.run(commands, check=False), timeout=60)
            return SshResult(True, res.stdout or "", res.stderr or "")
    except Exception as e:
        return SshResult(False, "", f"SSH apply failed: {e}")


async def ssh_verify_health(device: dict) -> dict:
    vendor = device.get("vendor", "")
    checks = {
        "mikrotik_routeros": "/interface print",
        "cisco_ios": "show ip interface brief",
        "linux": "ip addr show",
    }
    cmd = checks.get(vendor)
    if not cmd:
        return {"ok": False, "detail": "no health check for vendor"}
    res = await ssh_read(device, cmd)
    return {"ok": res.ok, "detail": (res.stdout[:500] if res.ok else res.stderr)}
