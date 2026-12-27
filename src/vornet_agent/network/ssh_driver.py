"""Secure SSH driver: key + password auth, bastion (ProxyJump), allowlist, rollback.

Dipakai untuk eksekusi nyata ke Router/Switch/AP.
Kalau NETWORK_DRIVER=sim, sistem tetap pakai simulasi DB (ops_db.live_config).
"""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass
from pathlib import Path

import asyncssh

from vornet_agent.config import settings

# ===== Allowlist perintah read-only per vendor =====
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

HEALTH_CHECK_CMD: dict[str, str] = {
    "mikrotik_routeros": "/interface print",
    "cisco_ios": "show ip interface brief",
    "linux": "ip addr show",
}

TEST_CONN_CMD: dict[str, str] = {
    "mikrotik_routeros": "/system identity print",
    "cisco_ios": "show version | include Version",
    "linux": "echo ok",
}

# Token yang diblok di command write
WRITE_BLOCKED_TOKENS = {
    "reload", "reboot", "erase", "format", "factory-reset",
    "reset-configuration", "system reset", "write erase",
}

# Karakter chaining yang tidak boleh ada di read command (cegah bypass)
CHAIN_TOKENS = (";", "&&", "||", "|", "`", "$(", "\n", "\r")


@dataclass
class SshResult:
    ok: bool
    stdout: str = ""
    stderr: str = ""


# ===== Config helpers =====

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


def _password_for(device: dict) -> str | None:
    """Prioritas: field device → env SSH_PASSWORD → settings → None."""
    if "ssh_password" in device and device["ssh_password"] is not None:
        return str(device["ssh_password"])
    env_pw = os.getenv("SSH_PASSWORD")
    if env_pw is not None:
        return env_pw
    pw = getattr(settings, "ssh_password", "")
    return pw if pw else None


def _is_strict_host_key() -> bool:
    """True → wajib known_hosts. False → skip check (lab/demo)."""
    if os.getenv("SSH_INSECURE", "").lower() in ("1", "true", "yes"):
        return False
    if os.getenv("DEMO_MODE", "").lower() == "true":
        return False
    # Default: strict kalau known_hosts ada, kalau nggak ada → permissive (backward compat)
    return _known_hosts() is not None


# ===== Connection =====

async def _open(device: dict) -> asyncssh.SSHClientConnection:
    """Buka koneksi SSH. Support key + password + bastion (ProxyJump)."""
    host = device.get("ssh_host") or device.get("ip")
    if not host:
        raise ValueError("device has no ssh_host / ip")

    port = int(device.get("ssh_port") or 22)
    user = device.get("ssh_user") or "vornet"
    password = _password_for(device)
    key_path = _ssh_key_path()
    known_hosts = _known_hosts()

    if not password and not key_path:
        raise RuntimeError(
            "SSH auth tidak tersedia: isi SSH_KEY_PATH atau SSH_PASSWORD "
            "(atau kolom ssh_password di device)."
        )

    if _is_strict_host_key() and not known_hosts:
        raise RuntimeError(
            "Strict host key aktif tapi SSH_KNOWN_HOSTS belum diset. "
            "Set SSH_KNOWN_HOSTS=/path/known_hosts atau SSH_INSECURE=true untuk lab."
        )

    connect_kwargs: dict = dict(
        port=port,
        username=user,
        password=password,
        client_keys=[key_path] if key_path else None,
        known_hosts=known_hosts,  # None → skip check (hanya kalau _is_strict_host_key False)
        connect_timeout=15,
    )

    bastion_host = os.getenv("BASTION_HOST") or getattr(settings, "bastion_host", "")
    if bastion_host:
        bastion_port = int(os.getenv("BASTION_PORT", "22"))
        bastion_user = os.getenv("BASTION_USER", "vornet-agent")
        # Password bastion dari env terpisah (default sama dengan device pass)
        bastion_pw = os.getenv("BASTION_PASSWORD") or password
        bastion = await asyncssh.connect(
            bastion_host,
            port=bastion_port,
            username=bastion_user,
            password=bastion_pw,
            client_keys=[key_path] if key_path else None,
            known_hosts=known_hosts,
            connect_timeout=15,
        )
        # FIX: bukan string "user@host:port" — pakai connection object (ProxyJump)
        return await bastion.connect(host, **connect_kwargs)

    return await asyncssh.connect(host, **connect_kwargs)


# ===== Allowlist check =====

def _is_allowed_read(vendor: str, command: str) -> bool:
    cmd = command.strip()
    if not cmd:
        return False
    # Block chaining untuk cegah bypass (/interface print; /system reboot)
    for bad in CHAIN_TOKENS:
        if bad in cmd:
            return False
    allowed = READ_ALLOWLIST.get(vendor, [])
    for a in allowed:
        if cmd == a or cmd.startswith(a + " "):
            return True
    return False


# ===== Read / Config =====

async def ssh_read(device: dict, command: str) -> SshResult:
    vendor = device.get("vendor", "")
    if not _is_allowed_read(vendor, command):
        return SshResult(False, "", f"Command not in allowlist for vendor {vendor}: {command!r}")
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
            res = await asyncio.wait_for(conn.run(cmd, check=False), timeout=60)
            return SshResult(True, res.stdout or "", res.stderr or "")
    except Exception as e:
        return SshResult(False, "", f"SSH get running-config failed: {e}")


def _check_write_safety(commands: str) -> SshResult | None:
    lower = commands.lower()
    for token in WRITE_BLOCKED_TOKENS:
        if token in lower:
            return SshResult(False, "", f"Blocked token in config: {token}")
    return None


async def _run_cisco_config(conn: asyncssh.SSHClientConnection, commands: str, timeout: float = 60.0) -> tuple[str, str]:
    """Cisco IOS butuh interactive shell (PTY) untuk config mode."""
    async with conn.create_process(term_type="dumb", encoding="utf-8") as proc:
        proc.stdin.write("configure terminal\n")
        await proc.stdin.drain()
        await asyncio.sleep(0.3)
        for line in commands.splitlines():
            if line.strip():
                proc.stdin.write(line + "\n")
                await proc.stdin.drain()
                await asyncio.sleep(0.05)
        proc.stdin.write("end\n")
        await proc.stdin.drain()
        await asyncio.sleep(0.2)
        proc.stdin.write("write memory\n")
        await proc.stdin.drain()
        try:
            out = await asyncio.wait_for(proc.read(), timeout=timeout)
        except asyncio.TimeoutError:
            out = ""
        return out, ""


async def _run_mikrotik_config(conn: asyncssh.SSHClientConnection, commands: str, timeout: float = 60.0) -> tuple[str, str]:
    """MikroTik RouterOS: exec channel terima multiline command."""
    res = await asyncio.wait_for(conn.run(commands, check=False), timeout=timeout)
    return res.stdout or "", res.stderr or ""


async def ssh_apply_config(device: dict, commands: str) -> SshResult:
    """Apply config. HARUS dipanggil setelah approval manusia + backup."""
    blocked = _check_write_safety(commands)
    if blocked:
        return blocked

    vendor = device.get("vendor", "")
    try:
        async with await _open(device) as conn:
            if vendor == "cisco_ios":
                stdout, stderr = await _run_cisco_config(conn, commands)
            else:
                stdout, stderr = await _run_mikrotik_config(conn, commands)
            return SshResult(True, stdout, stderr)
    except Exception as e:
        return SshResult(False, "", f"SSH apply failed: {e}")


async def ssh_rollback_config(device: dict, backup_config: str) -> SshResult:
    """Push backup config balik ke device.

    Catatan:
    - MikroTik: `/export compact` output bisa di-replay via ssh_apply_config.
    - Cisco: sebaiknya pakai `configure replace`, tapi untuk demo kita replay juga.
    """
    if not backup_config.strip():
        return SshResult(False, "", "Empty backup config")
    # Skip kalau backup berisi baris komentar / header export yang bukan command
    lines = [l for l in backup_config.splitlines() if l.strip() and not l.strip().startswith("#")]
    if not lines:
        return SshResult(False, "", "Backup config kosong setelah filter komentar")
    return await ssh_apply_config(device, "\n".join(lines))


async def ssh_verify_health(device: dict) -> dict:
    """Cek SSH + output health command beneran ada isinya."""
    vendor = device.get("vendor", "")
    cmd = HEALTH_CHECK_CMD.get(vendor)
    if not cmd:
        return {"ok": False, "detail": f"no health check for vendor {vendor}"}
    res = await ssh_read(device, cmd)
    if not res.ok:
        return {"ok": False, "detail": res.stderr, "vendor": vendor, "command": cmd}
    healthy = bool(res.stdout.strip())
    return {
        "ok": healthy,
        "detail": res.stdout[:500],
        "vendor": vendor,
        "command": cmd,
        "output_len": len(res.stdout),
    }


async def ssh_test_connection(device: dict) -> SshResult:
    """Test SSH connection end-to-end (auth + network + host-key)."""
    vendor = device.get("vendor", "")
    cmd = TEST_CONN_CMD.get(vendor, "echo ok")
    try:
        async with await _open(device) as conn:
            res = await asyncio.wait_for(conn.run(cmd, check=False), timeout=15)
            return SshResult(True, res.stdout or "", res.stderr or "")
    except Exception as e:
        return SshResult(False, "", f"SSH test failed: {e}")