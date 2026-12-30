import asyncio
from vornet_agent.network import ssh_driver

dev = {
    "ssh_host": "HOST_TUNNEL_DI_SINI",
    "ssh_port": 2222,                 # ganti port tunnel lo
    "ssh_user": "admin",              # ganti user MikroTik
    "ssh_password": "PASSWORD_MIKROTIK",
    "vendor": "mikrotik_routeros",
}

async def main():
    res = await ssh_driver.ssh_test_connection(dev)
    print("OK:", res.ok)
    print("STDOUT:", res.stdout[:500])
    print("STDERR:", res.stderr[:500])

asyncio.run(main())