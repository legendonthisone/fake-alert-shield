"""Day 0, step 3: create Shield's Meko workspace and test it against Standard Tier.

What it does (all free on the ContextCon Standard Tier):
1. Opens a Meko conversation, so every step below is traced.
2. Reads the account's Postgres compute budget (vCPU used vs tier cap).
3. Creates three datapacks if they don't exist yet:
     fake-alert-shield-signals   raw risk signals, checks, event database
     fake-alert-shield-patterns  confirmed scammer patterns, knowledge base
     fake-alert-shield-day0-test throwaway, for the promote test only
4. Memory test in the throwaway datapack: adds one test memory, finds it,
   promotes it (one-way), then runs context_search and times it.
5. Creates the Postgres database "shield-events" in the signals datapack at
   the 0.5 vCPU default (fits the Free tier too), reachable only from this
   laptop's current public IP. Its admin password goes straight into .env
   and is never printed or saved anywhere else.

Every call and how long it took is saved to day0_output/day0_results.json,
with passwords and tokens removed. Safe to run again: it skips what exists.

Run (PowerShell, inside the repo folder):
    python day0_checks.py            everything
    python day0_checks.py --no-amp   skip the database step
"""

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

load_dotenv()

MEKO_URL = os.getenv("MEKO_MCP_URL", "https://mcp.mekodata.ai/mcp")
API_KEY = os.getenv("MEKO_API_KEY", "").strip()
OUT_FILE = Path("day0_output") / "day0_results.json"
ENV_FILE = Path(".env")

SIGNALS = "fake-alert-shield-signals"
PATTERNS = "fake-alert-shield-patterns"
TEST = "fake-alert-shield-day0-test"
DATAPACKS = {
    SIGNALS: "Fake Alert Shield: raw risk signals from shop checkers, one "
    "conversation per check, and the event database.",
    PATTERNS: "Fake Alert Shield: owner-confirmed, admin-approved scammer "
    "patterns shared across shops, plus the fraud playbook knowledge base.",
    TEST: "Fake Alert Shield Day 0 throwaway datapack for the memory_promote "
    "test. Safe to delete.",
}
CLUSTER_NAME = "shield-events"
SECRET_WORDS = ("password", "secret", "token", "credential", "dsn", "connection_string")

log: list[dict] = []


def redact(value):
    """Remove anything that looks like a secret before it is saved."""
    if isinstance(value, dict):
        return {
            k: ("[removed]" if any(w in k.lower() for w in SECRET_WORDS) else redact(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def parse(result):
    texts = [getattr(c, "text", "") for c in (getattr(result, "content", None) or [])]
    joined = "\n".join(t for t in texts if t)
    try:
        return json.loads(joined)
    except (ValueError, TypeError):
        return {"raw_text": joined[:4000]}


def find(data, *keys):
    """Return the first value found under any of the keys, searching nested dicts."""
    if isinstance(data, dict):
        for key in keys:
            if data.get(key):
                return data[key]
        for value in data.values():
            hit = find(value, *keys)
            if hit:
                return hit
    if isinstance(data, list):
        for item in data:
            hit = find(item, *keys)
            if hit:
                return hit
    return None


def root_cause(error: BaseException) -> str:
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]
    return f"{type(error).__name__}: {error}"


async def call(session, step, tool, args):
    start = time.perf_counter()
    try:
        result = await session.call_tool(tool, args)
        data = parse(result)
        is_error = bool(getattr(result, "isError", False))
    except Exception as error:  # record and keep going
        data, is_error = {"exception": root_cause(error)}, True
    ms = round((time.perf_counter() - start) * 1000)
    log.append({"step": step, "tool": tool, "ms": ms, "error": is_error,
                "args": redact(args), "response": redact(data)})
    print(f"  {step}: {tool} {'ERROR' if is_error else 'ok'} ({ms} ms)")
    return data


def save_env(name: str, value: str) -> None:
    """Add NAME=value to .env without printing it. Never overwrites a line."""
    existing = ENV_FILE.read_text(encoding="utf-8") if ENV_FILE.exists() else ""
    if f"\n{name}=" in f"\n{existing}":
        print(f"  {name} already in .env, left unchanged")
        return
    with ENV_FILE.open("a", encoding="utf-8") as handle:
        handle.write(("" if existing.endswith("\n") or not existing else "\n") + f"{name}={value}\n")
    print(f"  {name} saved to .env (not shown)")


def datapack_ids(listing) -> dict:
    ids = {}
    rows = listing if isinstance(listing, list) else find(listing, "datapacks", "items", "results") or []
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get("name"):
            ids[row["name"]] = row.get("id") or row.get("datapack_id")
    return ids


async def run(session, do_amp: bool) -> None:
    print("1. Conversation for the trace")
    conv = await call(session, "1", "conversation_create",
                      {"agent_id": "shield-day0", "title": "Day 0 Standard Tier checks", "run_id": "day0"})
    conv_id = find(conv, "conversation_id", "id")
    if not conv_id:
        print("  No conversation id came back; stopping. See day0_results.json.")
        return

    print("2. Postgres compute budget")
    await call(session, "2", "amp_core_budget", {"conversation_id": conv_id})

    print("3. Datapacks")
    ids = datapack_ids(await call(session, "3a", "datapack_list",
                                  {"conversation_id": conv_id, "query": "fake-alert-shield"}))
    for name, description in DATAPACKS.items():
        if ids.get(name):
            print(f"  {name} already exists")
            continue
        created = await call(session, "3b", "datapack_create",
                             {"name": name, "description": description, "conversation_id": conv_id})
        ids[name] = find(created, "datapack_id", "id")
    if not all(ids.get(n) for n in DATAPACKS):
        ids.update({k: v for k, v in datapack_ids(await call(
            session, "3c", "datapack_list",
            {"conversation_id": conv_id, "query": "fake-alert-shield"})).items() if v})
    for name in DATAPACKS:
        if ids.get(name):
            await call(session, "3d", "datapack_describe",
                       {"datapack_id": ids[name], "include_status": True, "conversation_id": conv_id})

    test_id = ids.get(TEST)
    if test_id:
        print("4. Memory, promote and search test (throwaway datapack)")
        tconv = await call(session, "4a", "conversation_create",
                           {"agent_id": "shield-curator", "title": "Day 0 promote test", "datapack_id": test_id})
        tconv_id = find(tconv, "conversation_id", "id") or conv_id
        await call(session, "4b", "memory_add", {
            "conversation_id": tconv_id, "agent_id": "shield-curator", "datapack_id": test_id,
            "text": "DAY 0 TEST PATTERN (synthetic, ignore): a forged GTBank credit alert "
                    "screenshot for NGN 45,000 was reused at two shops on the same morning."})
        memory_id = None
        for attempt in range(8):
            listing = await call(session, f"4c.{attempt + 1}", "memory_get_all", {
                "conversation_id": tconv_id, "agent_id": "shield-curator", "datapack_id": test_id})
            rows = find(listing, "memories") or []
            memory_id = rows[0].get("id") if rows and isinstance(rows[0], dict) else None
            if memory_id:
                break
            await asyncio.sleep(10)
        if memory_id:
            await call(session, "4d", "memory_promote", {
                "conversation_id": tconv_id, "memory_ids": [memory_id],
                "agent_id": "shield-curator", "datapack_id": test_id})
            await asyncio.sleep(10)
            await call(session, "4e", "memory_get_all", {
                "conversation_id": tconv_id, "datapack_id": test_id, "promoted": True})
        else:
            print("  Test memory not listed after about 80 s; promote skipped.")
        for n in (1, 2):
            await call(session, f"4f.{n}", "context_search", {
                "query": "forged bank alert screenshot reused at several shops",
                "conversation_id": tconv_id, "datapack_id": test_id, "limit": 5})

    if not do_amp:
        print("5. Database step skipped (--no-amp)")
        return
    signals_id = ids.get(SIGNALS)
    if not signals_id:
        print("5. No signals datapack id, database step skipped")
        return

    print("5. Postgres database in the signals datapack")
    existing = await call(session, "5a", "amp_cluster_list",
                          {"datapack_id": signals_id, "conversation_id": conv_id})
    if CLUSTER_NAME in json.dumps(existing):
        print(f"  {CLUSTER_NAME} already exists, not creating another")
    else:
        my_ip = httpx.get("https://api.ipify.org", timeout=10).text.strip()
        log.append({"step": "5b", "note": "laptop public IP used for the allow-list", "ip": my_ip})
        created = await call(session, "5c", "amp_cluster_create", {
            "name": CLUSTER_NAME, "datapack_id": signals_id, "with_writer": True,
            "connectivity_mode": "ingress_external", "allowed_cidrs": [f"{my_ip}/32"],
            "conversation_id": conv_id})
        password = find(created, "cloud_admin_password", "password")
        if password:
            save_env("AMP_CLOUD_ADMIN_PASSWORD", str(password))
    for attempt in range(10):
        state = await call(session, f"5d.{attempt + 1}", "amp_cluster_list",
                           {"datapack_id": signals_id, "conversation_id": conv_id})
        text = json.dumps(state).lower()
        if any(word in text for word in ("ready", "running", "active", "healthy")):
            break
        await asyncio.sleep(30)
    await call(session, "5e", "amp_core_budget", {"conversation_id": conv_id})


async def main() -> int:
    if not API_KEY:
        print("No MEKO_API_KEY found in .env.")
        return 1
    do_amp = "--no-amp" not in sys.argv
    headers = {"Authorization": f"Bearer {API_KEY}"}
    try:
        async with streamablehttp_client(MEKO_URL, headers=headers, timeout=60) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                await run(session, do_amp)
    except Exception as error:
        print(f"Stopped early: {root_cause(error)}")
        log.append({"step": "fatal", "exception": root_cause(error)})
    OUT_FILE.parent.mkdir(exist_ok=True)
    OUT_FILE.write_text(json.dumps(log, indent=2), encoding="utf-8")
    print(f"\nSaved {len(log)} results to {OUT_FILE}")
    print("Tell the Contextcon Agent: checks done.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
