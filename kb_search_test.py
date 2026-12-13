"""Save, promote, search test with knowledgebase_search (Meko's advice, 13 Dec).

Meko confirmed that promoted memories missing from context_search is a known
bug, and said to use knowledgebase_search for now. This script checks that
the workaround really finds promoted patterns, and how fast. It works only
in the throwaway datapack fake-alert-shield-day0-test.

1. Searches for the test memory promoted on 10 Dec.
2. Adds a new test memory, promotes it, then searches for it at once,
   after 30 s, after 2 min and after 5 min (knowledgebase_search), plus one
   context_search to confirm the bug is still there.

Takes about 6 minutes. Free on Standard Tier. Results go to
day0_output/kb_search_test.json with secrets removed.

Run (PowerShell, inside the repo folder):
    python kb_search_test.py
"""

import asyncio
import json
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from day0_checks import parse, redact, root_cause

load_dotenv()

API_KEY = os.getenv("MEKO_API_KEY", "").strip()
MEKO_URL = os.getenv("MEKO_MCP_URL", "https://mcp.mekodata.ai/mcp")
OUT_FILE = Path("day0_output") / "kb_search_test.json"
TEST_DATAPACK = "ced1d568-62fc-4983-9cc3-c9399b009a54"
AGENT = "shield-curator"

OLD_QUERY = "forged GTBank credit alert screenshot reused at two shops"
NEW_TEXT = ("KB TEST PATTERN 2 (synthetic, ignore): the same Access Bank transfer "
            "receipt with session ID ending 4471 was shown at a boutique and a "
            "phone shop within one hour, both for NGN 120,000.")
NEW_QUERY = "Access Bank receipt session ID 4471 shown at boutique and phone shop"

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
    return data, ms, is_error


def kb_hits(data) -> list:
    if isinstance(data, dict):
        for key in ("results", "knowledge_base", "hits", "items"):
            value = data.get(key)
            if isinstance(value, list):
                return value
            if isinstance(value, dict):
                inner = kb_hits(value)
                if inner:
                    return inner
    return data if isinstance(data, list) else []


def mentions(hits: list, needle: str) -> bool:
    return any(needle.lower() in json.dumps(hit).lower() for hit in hits)


async def kb_search(session, conv_id, step, query, needle):
    data, ms, err = await call(session, step, "knowledgebase_search", {
        "query": query, "conversation_id": conv_id, "datapack_id": TEST_DATAPACK,
        "agent_id": AGENT, "limit": 5})
    hits = kb_hits(data)
    found = mentions(hits, needle)
    log[-1]["found_target"] = found
    print(f"  {step}: knowledgebase_search {'ERROR' if err else ''} {len(hits)} hits, "
          f"target {'FOUND' if found else 'not found'} ({ms} ms)")
    return found


async def run(session) -> None:
    conv, _, _ = await call(session, "1", "conversation_create",
                            {"agent_id": AGENT, "title": "KB search test", "datapack_id": TEST_DATAPACK})
    conv_id = conv.get("id") if isinstance(conv, dict) else None
    if not conv_id:
        print("  No conversation id; stopping.")
        return

    print("1. Old promoted memory (10 Dec)")
    await kb_search(session, conv_id, "1a", OLD_QUERY, "GTBank")

    print("2. New memory: add, promote, search")
    await call(session, "2a", "memory_add", {"conversation_id": conv_id, "agent_id": AGENT,
                                             "datapack_id": TEST_DATAPACK, "text": NEW_TEXT})
    memory_id = None
    for attempt in range(6):
        listing, _, _ = await call(session, f"2b.{attempt + 1}", "memory_get_all", {
            "conversation_id": conv_id, "agent_id": AGENT, "datapack_id": TEST_DATAPACK})
        rows = listing.get("memories") if isinstance(listing, dict) else None
        for row in rows or []:
            if isinstance(row, dict) and "4471" in str(row.get("data", "")):
                memory_id = row.get("id")
        if memory_id:
            break
        await asyncio.sleep(10)
    if not memory_id:
        print("  New memory not listed after about 60 s; stopping.")
        return
    promoted, ms, err = await call(session, "2c", "memory_promote", {
        "conversation_id": conv_id, "memory_ids": [memory_id], "agent_id": AGENT,
        "datapack_id": TEST_DATAPACK})
    print(f"  2c: memory_promote {'ERROR' if err else 'ok'} ({ms} ms): {json.dumps(promoted)[:120]}")

    start = time.perf_counter()
    for step, wait in (("3a", 0), ("3b", 30), ("3c", 120), ("3d", 300)):
        remaining = wait - (time.perf_counter() - start)
        if remaining > 0:
            print(f"  waiting until {wait} s after promote ...")
            await asyncio.sleep(remaining)
        await kb_search(session, conv_id, f"{step} (+{wait}s)", NEW_QUERY, "4471")

    ctx, ms, _ = await call(session, "3e", "context_search", {
        "query": NEW_QUERY, "conversation_id": conv_id, "datapack_id": TEST_DATAPACK, "limit": 5})
    found = mentions([ctx], "4471")
    log[-1]["found_target"] = found
    print(f"  3e: context_search target {'FOUND' if found else 'not found'} ({ms} ms)")


async def main() -> int:
    if not API_KEY:
        print("No MEKO_API_KEY found in .env.")
        return 1
    try:
        async with streamablehttp_client(MEKO_URL, headers={"Authorization": f"Bearer {API_KEY}"},
                                         timeout=60) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                await run(session)
    except Exception as error:
        print(f"Stopped early: {root_cause(error)}")
        log.append({"step": "fatal", "exception": root_cause(error)})
    OUT_FILE.parent.mkdir(exist_ok=True)
    OUT_FILE.write_text(json.dumps(log, indent=2, default=str), encoding="utf-8")
    print(f"\nSaved {len(log)} results to {OUT_FILE}. Tell the Contextcon Agent: kb test done.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
