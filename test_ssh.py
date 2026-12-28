import asyncio
from vornet_agent.network.ssh_driver import ssh_test_connection, ssh_get_running_config

# ===== GANTI SESUAI MIKROTIK FISIK =====
device = {
    "ssh_host": "192.168.88.1",     # <-- IP MikroTik kamu
    "ssh_port": 22,
    "ssh_user": "admin",
    "ssh_password": "vornet123",    # <-- password yang tadi di-set
    "vendor": "mikrotik_routeros",
}

async def main():
    print("=== TEST CONNECTION ===")
    r = await ssh_test_connection(device)
    print("ok:", r.ok)
    print("stdout:", r.stdout[:300])
    print("stderr:", r.stderr[:500])

    if r.ok:
        print("\n=== GET RUNNING CONFIG ===")
        c = await ssh_get_running_config(device)
        print("ok:", c.ok)
        print("len:", len(c.stdout))
        print("first 300:", c.stdout[:300])

if __name__ == "__main__":
    asyncio.run(main())