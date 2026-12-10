"""Day 0, step 4: finish the checks that day0_checks.py could not.

1. Promotes the Day 0 test memory in the throwaway datapack (one-way), then
   lists promoted memories and runs context_search again.
2. Finds the shield-events database endpoint and connects to it from this
   laptop: reads the Postgres version, database name and size. It creates
   nothing in the database.

Passwords never leave .env. Results go to day0_output/day0_finish.json with
secrets removed.

Run (PowerShell, inside the repo folder):
    python -m pip install -r requirements.txt
    python day0_finish.py
"""

import asyncio
import json
import os
import ssl
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from day0_checks import find, parse, redact, root_cause

load_dotenv()

MEKO_URL = os.getenv("MEKO_MCP_URL", "https://mcp.mekodata.ai/mcp")
API_KEY = os.getenv("MEKO_API_KEY", "").strip()
PG_PASSWORD = os.getenv("AMP_CLOUD_ADMIN_PASSWORD", "").strip()
OUT_FILE = Path("day0_output") / "day0_finish.json"

# From day0_checks.py results, 10 Dec 2026.
TEST_DATAPACK = "ced1d568-62fc-4983-9cc3-c9399b009a54"
TEST_MEMORY = "0be30d62-5397-44a8-9001-7d5ce12b0349"
SIGNALS_DATAPACK = "e748b51e-3e55-4d0b-8763-4c46c5a3667d"
CLUSTER_ID = "d65da42e-48c8-4198-9a7a-bab69082cf7f"
BRANCH_ID = "bb22ee69-6d9c-4189-b451-667f27cca6e1"

log: list[dict] = []


async def call(session, step, tool, args):
    start = time.perf_counter()
    try:
        result = await session.call_tool(tool, args)
        data, is_error = parse(result), bool(getattr(result, "isError", False))
    except Exception as error:
        data, is_error = {"exception": root_cause(error)}, True
    ms = round((time.perf_counter() - start) * 1000)
    log.append({"step": step, "tool": tool, "ms": ms, "error": is_error,
                "args": redact(args), "response": redact(data)})
    print(f"  {step}: {tool} {'ERROR' if is_error else 'ok'} ({ms} ms)")
    return data


def connect_test(host: str, port: int) -> None:
    """Read-only Postgres check: version, database name, size."""
    import pg8000.dbapi

    for label, ssl_context in (("ssl", ssl.create_default_context()), ("no-ssl", None)):
        for database in ("postgres", "neondb"):
            start = time.perf_counter()
            try:
                conn = pg8000.dbapi.connect(user="cloud_admin", password=PG_PASSWORD, host=host,
                                            port=port, database=database,
                                            ssl_context=ssl_context, timeout=20)
                cur = conn.cursor()
                cur.execute("select version(), current_database(), "
                            "pg_size_pretty(pg_database_size(current_database()))")
                version, db_name, size = cur.fetchone()
                conn.close()
                ms = round((time.perf_counter() - start) * 1000)
                log.append({"step": "6", "connect": "ok", "mode": label, "database": db_name,
                            "version": version, "size": size, "ms": ms})
                print(f"  6: connected ({label}, database {db_name}, {ms} ms): {version[:40]}")
                return
            except Exception as error:
                log.append({"step": "6", "connect": "failed", "mode": label,
                            "database": database, "error": root_cause(error)[:300]})
                print(f"  6: {label}/{database} failed: {root_cause(error)[:120]}")


async def run(session) -> tuple[str | None, int | None]:
    print("1. Conversation for the trace")
    conv = await call(session, "1", "conversation_create",
                      {"agent_id": "shield-curator", "title": "Day 0 finish", "datapack_id": TEST_DATAPACK})
    conv_id = find(conv, "id", "conversation_id")
    if not conv_id:
        return None, None

    print("2. Promote the test memory (one-way)")
    await call(session, "2", "memory_promote", {"conversation_id": conv_id, "memory_ids": [TEST_MEMORY],
                                                "agent_id": "shield-curator", "datapack_id": TEST_DATAPACK})
    await asyncio.sleep(15)
    print("3. Check where it went")
    await call(session, "3a", "memory_get_all", {"conversation_id": conv_id, "datapack_id": TEST_DATAPACK,
                                                 "promoted": True})
    await call(session, "3b", "datapack_describe", {"datapack_id": TEST_DATAPACK, "include_status": True,
                                                    "conversation_id": conv_id})
    print("4. context_search after promote")
    for n in (1, 2):
        await call(session, f"4.{n}", "context_search", {
            "query": "forged bank alert screenshot reused at several shops",
            "conversation_id": conv_id, "datapack_id": TEST_DATAPACK, "limit": 5})

    print("5. Database endpoint")
    computes = await call(session, "5", "amp_compute_list", {
        "cluster_id": CLUSTER_ID, "branch_id": BRANCH_ID, "datapack_id": SIGNALS_DATAPACK,
        "conversation_id": conv_id})
    host = find(computes, "external_host", "host", "hostname", "endpoint", "address")
    port = find(computes, "external_port", "port")
    return host, int(port) if str(port or "").isdigit() else 5432


async def main() -> int:
    if not API_KEY:
        print("No MEKO_API_KEY found in .env.")
        return 1
    host = port = None
    try:
        async with streamablehttp_client(MEKO_URL, headers={"Authorization": f"Bearer {API_KEY}"},
                                         timeout=60) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                host, port = await run(session)
    except Exception as error:
        print(f"Stopped early: {root_cause(error)}")
        log.append({"step": "fatal", "exception": root_cause(error)})

    print("6. Connect to the database from this laptop")
    if not host:
        print("  No endpoint host found yet; see day0_finish.json.")
    elif not PG_PASSWORD:
        print("  AMP_CLOUD_ADMIN_PASSWORD missing from .env.")
    else:
        connect_test(str(host), port or 5432)

    OUT_FILE.parent.mkdir(exist_ok=True)
    OUT_FILE.write_text(json.dumps(log, indent=2, default=str), encoding="utf-8")
    print(f"\nSaved {len(log)} results to {OUT_FILE}")
    print("Tell the Contextcon Agent: finish done.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
