import asyncio, os, json
import asyncpg
from vornet_agent.network.ssh_driver import ssh_test_connection, ssh_get_running_config

async def main():
    conn = await asyncpg.connect(os.environ["VORNET_DATABASE_URL"])
    row = await conn.fetchrow(
        "SELECT id::text, name, ip, vendor, ssh_host, ssh_port, ssh_user, ssh_password, ssh_registered "
        "FROM devices WHERE name = 'mikrotik-lab'"
    )
    await conn.close()
    if not row:
        print("Device tidak ditemukan")
        return
    print(f"Device: {row['name']} | registered={row['ssh_registered']}")
    device = {
        "ssh_host": row["ssh_host"] or row["ip"],
        "ssh_port": row["ssh_port"] or 22,
        "ssh_user": row["ssh_user"],
        "ssh_password": row["ssh_password"],
        "vendor": row["vendor"],
    }
    r = await ssh_test_connection(device)
    print("TEST:", r.ok, "| stdout:", r.stdout[:200], "| err:", r.stderr[:300])

    if r.ok:
        c = await ssh_get_running_config(device)
        print("CONFIG len:", len(c.stdout))

if __name__ == "__main__":
    asyncio.run(main())