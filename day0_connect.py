"""Day 0, step 5: connect to the shield-events database, and re-check search.

1. Compares this laptop's public IP with the one on the database allow-list.
2. Connects to shield-events (address and login user from Meko's
   amp_compute_list on 10 Dec) and reads the Postgres version, database name
   and size. Read-only: it creates nothing.
3. Runs context_search once more in the throwaway datapack, to see whether
   the promoted test memory is searchable now that time has passed.

Results go to day0_output/day0_connect.json with secrets removed.

Run (PowerShell, inside the repo folder):
    python day0_connect.py
"""

import asyncio
import json
import os
import ssl
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from day0_checks import parse, redact, root_cause

load_dotenv()

API_KEY = os.getenv("MEKO_API_KEY", "").strip()
MEKO_URL = os.getenv("MEKO_MCP_URL", "https://mcp.mekodata.ai/mcp")
PG_PASSWORD = os.getenv("AMP_CLOUD_ADMIN_PASSWORD", "").strip()
OUT_FILE = Path("day0_output") / "day0_connect.json"

# From amp_compute_list, 10 Dec 2026 (address is host:port).
PG_HOST, PG_PORT = "ep-c14ae6e0.db.mekodata.ai", 20026
PG_USERS = ("admin", "cloud_admin")
ALLOWED_IP = "102.89.33.237"
TEST_DATAPACK = "ced1d568-62fc-4983-9cc3-c9399b009a54"

log: list[dict] = []


def connect_test() -> None:
    import pg8000.dbapi

    for user in PG_USERS:
        for label, ctx in (("ssl", ssl.create_default_context()), ("no-ssl", None)):
            for database in ("postgres", "neondb"):
                start = time.perf_counter()
                try:
                    conn = pg8000.dbapi.connect(user=user, password=PG_PASSWORD, host=PG_HOST,
                                                port=PG_PORT, database=database,
                                                ssl_context=ctx, timeout=20)
                    cur = conn.cursor()
                    cur.execute("select version(), current_database(), "
                                "pg_size_pretty(pg_database_size(current_database()))")
                    version, db_name, size = cur.fetchone()
                    start_q = time.perf_counter()
                    cur.execute("select 1")
                    cur.fetchone()
                    query_ms = round((time.perf_counter() - start_q) * 1000)
                    conn.close()
                    ms = round((time.perf_counter() - start) * 1000)
                    log.append({"step": "2", "connect": "ok", "user": user, "mode": label,
                                "database": db_name, "version": version, "size": size,
                                "connect_ms": ms, "simple_query_ms": query_ms})
                    print(f"  connected as {user} ({label}, database {db_name}): {version[:45]}")
                    print(f"  connect {ms} ms, simple query {query_ms} ms, size {size}")
                    return
                except Exception as error:
                    log.append({"step": "2", "connect": "failed", "user": user, "mode": label,
                                "database": database, "error": root_cause(error)[:300]})
                    print(f"  {user}/{label}/{database} failed: {root_cause(error)[:110]}")


async def search_again() -> None:
    headers = {"Authorization": f"Bearer {API_KEY}"}
    async with streamablehttp_client(MEKO_URL, headers=headers, timeout=60) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            conv = parse(await session.call_tool("conversation_create", {
                "agent_id": "shield-curator", "title": "Day 0 search re-check",
                "datapack_id": TEST_DATAPACK}))
            conv_id = conv.get("id") if isinstance(conv, dict) else None
            for source in ("auto", "knowledge_base"):
                start = time.perf_counter()
                data = parse(await session.call_tool("context_search", {
                    "query": "forged bank alert screenshot reused at several shops",
                    "conversation_id": conv_id, "datapack_id": TEST_DATAPACK,
                    "limit": 5, "force_source": source}))
                ms = round((time.perf_counter() - start) * 1000)
                log.append({"step": "3", "force_source": source, "ms": ms, "response": redact(data)})
                hits = data.get("results", {}) if isinstance(data, dict) else {}
                kb = len(hits.get("knowledge_base") or []) if isinstance(hits, dict) else 0
                print(f"  context_search ({source}): {kb} knowledge base hits, {ms} ms")


def main() -> int:
    print("1. Public IP check")
    my_ip = httpx.get("https://api.ipify.org", timeout=10).text.strip()
    same = my_ip == ALLOWED_IP
    log.append({"step": "1", "ip_now": my_ip, "ip_allowed": ALLOWED_IP, "same": same})
    print(f"  now {my_ip}, allow-list {ALLOWED_IP}: {'same' if same else 'CHANGED'}")

    print("2. Connect to shield-events")
    if not PG_PASSWORD:
        print("  AMP_CLOUD_ADMIN_PASSWORD missing from .env.")
    else:
        connect_test()

    print("3. Search the promoted test memory again")
    try:
        asyncio.run(search_again())
    except Exception as error:
        print(f"  search failed: {root_cause(error)}")
        log.append({"step": "3", "exception": root_cause(error)})

    OUT_FILE.parent.mkdir(exist_ok=True)
    OUT_FILE.write_text(json.dumps(log, indent=2, default=str), encoding="utf-8")
    print(f"\nSaved {len(log)} results to {OUT_FILE}")
    print("Tell the Contextcon Agent: connect done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
