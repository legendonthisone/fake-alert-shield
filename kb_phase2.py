"""Phase 2: upload Shield's knowledge base and prove it can be searched.

1. Uploads the 3 documents in knowledge/ to the knowledge base of the
   fake-alert-shield-patterns datapack (skips any already uploaded).
2. Waits until Meko has indexed them (checks every 15 s, up to 6 min).
3. Asks 6 test questions twice: knowledgebase_search (what Shield uses) and
   context_search (side by side, to notice when Meko fixes its bug).
4. Bug watch: context_search for the test memory promoted on 13 Dec.

Free on Meko Standard Tier. Takes about 3 to 7 minutes.
Results: day0_output/phase2_kb.json (secrets removed).

Run (PowerShell, inside the repo folder):
    python kb_phase2.py
"""

import asyncio
import base64
import hashlib
import json
import sys
import time
from pathlib import Path

import httpx

from shield.meko import AGENTS, DATAPACKS, MekoClient, MekoError, hits, root_cause

DOCS = sorted(Path("knowledge").glob("*.md"))
OUT_FILE = Path("day0_output") / "phase2_kb.json"
PATTERNS = DATAPACKS["patterns"]
DONE_STATES = {"indexed", "completed", "complete", "ready", "done", "succeeded", "success", "processed"}

# (question, document it should find, a phrase only that document contains)
PROBES = [
    ("Customer says he overpaid and asks the shop to send back the difference",
     "shield-fraud-playbook", "overpayment"),
    ("Same edited OPay transfer screenshot shown at many shops",
     "shield-fraud-playbook", "perceptual hash"),
    ("What SMS sender name does Zenith Bank use for credit alerts",
     "shield-alert-formats", "ZENITHBANK"),
    ("30-digit session ID time is one hour behind the receipt time",
     "shield-alert-formats", "UTC"),
    ("Can a network match turn a payment into CONFIRMED",
     "shield-risk-rules", "only the payment provider confirms money"),
    ("When is a scam pattern retired after genuine payments",
     "shield-risk-rules", "two confirmed genuine payments"),
]
BUG_WATCH_QUERY = "Access Bank receipt session ID 4471 shown at boutique and phone shop"

report: dict = {"uploads": [], "status": [], "probes": [], "bug_watch": None}


def found(data, stem: str, phrase: str) -> bool:
    text = json.dumps(data, default=str).lower()
    return stem.lower() in text or phrase.lower() in text


async def upload_all(meko: MekoClient, conv_id: str) -> list[str]:
    keys = []
    async with httpx.AsyncClient(timeout=60) as web:
        for path in DOCS:
            body = path.read_bytes()
            ask = {
                "filename": path.name, "size": len(body),
                "content_hash": hashlib.sha256(body).hexdigest(),
                "content_head_base64": base64.b64encode(body[:3072]).decode(),
                "conversation_id": conv_id, "datapack_id": PATTERNS, "agent_id": AGENTS["curator"],
            }
            answer = await meko.call("knowledgebase_upload_document", ask, step=f"upload {path.name}")
            key = answer.get("key") if isinstance(answer, dict) else None
            entry = {"file": path.name, "bytes": len(body), "key": key}
            if isinstance(answer, dict) and answer.get("already_uploaded"):
                entry["result"] = "already uploaded"
            else:
                fields = answer.get("fields") or {}
                response = await web.post(answer["url"], data=fields,
                                          files={"file": (path.name, body, "text/markdown")})
                entry["result"] = f"HTTP {response.status_code}"
                if response.status_code >= 300:
                    entry["detail"] = response.text[:300]
            print(f"  {path.name}: {entry['result']}")
            report["uploads"].append(entry)
            if key:
                keys.append(key)
    return keys


async def wait_for_index(meko: MekoClient, conv_id: str, keys: list[str]) -> None:
    pending = set(keys)
    start = time.perf_counter()
    last = {}
    while pending and time.perf_counter() - start < 360:
        for key in sorted(pending):
            data = await meko.call("knowledgebase_document_status",
                                   {"document_key": key, "conversation_id": conv_id, "datapack_id": PATTERNS},
                                   step="status", raise_on_error=False)
            state = str(data.get("state") or data.get("status") or data) if isinstance(data, dict) else str(data)
            name = key.rsplit("/", 1)[-1]
            if last.get(key) != state:
                print(f"  {name}: {state[:60]}  ({round(time.perf_counter() - start)} s)")
                last[key] = state
            if state.lower() in DONE_STATES or "fail" in state.lower() or "error" in state.lower():
                pending.discard(key)
                report["status"].append({"key": key, "state": state, "seconds": round(time.perf_counter() - start)})
        if pending:
            await asyncio.sleep(15)
    for key in pending:
        report["status"].append({"key": key, "state": f"still {last.get(key)} after 6 min"})
        print(f"  {key.rsplit('/', 1)[-1]}: not finished after 6 min, probing anyway")


async def probe(meko: MekoClient, conv_id: str) -> None:
    for number, (question, stem, phrase) in enumerate(PROBES, 1):
        kb = await meko.call("knowledgebase_search", {
            "query": question, "conversation_id": conv_id, "datapack_id": PATTERNS,
            "agent_id": AGENTS["matcher"], "limit": 3}, step=f"probe {number} kb", raise_on_error=False)
        kb_ms = meko.last_ms()
        ctx = await meko.call("context_search", {
            "query": question, "conversation_id": conv_id, "datapack_id": PATTERNS,
            "agent_id": AGENTS["matcher"], "limit": 3}, step=f"probe {number} ctx", raise_on_error=False)
        ctx_ms = meko.last_ms()
        row = {"question": question, "expected": stem,
               "kb_found": found(hits(kb), stem, phrase), "kb_hits": len(hits(kb)), "kb_ms": kb_ms,
               "ctx_found": found(ctx, stem, phrase), "ctx_ms": ctx_ms}
        report["probes"].append(row)
        print(f"  {number}. kb {'FOUND' if row['kb_found'] else 'miss '} ({kb_ms} ms) | "
              f"context {'FOUND' if row['ctx_found'] else 'miss '} ({ctx_ms} ms) | {stem}")


async def bug_watch(meko: MekoClient) -> None:
    conv_id = await meko.new_conversation(AGENTS["matcher"], "Phase 2 bug watch", DATAPACKS["test"])
    ctx = await meko.call("context_search", {
        "query": BUG_WATCH_QUERY, "conversation_id": conv_id, "datapack_id": DATAPACKS["test"],
        "limit": 5}, step="bug watch", raise_on_error=False)
    hit = "4471" in json.dumps(ctx, default=str)
    report["bug_watch"] = {"context_search_finds_promoted_memory": hit, "ms": meko.last_ms()}
    print(f"  context_search on the promoted test memory: {'FOUND (Meko fixed it)' if hit else 'still 0 (bug still there)'}")


async def main() -> int:
    if not DOCS:
        print("No files in knowledge/. Run this inside the repo folder.")
        return 1
    meko = MekoClient()
    try:
        async with meko:
            conv_id = await meko.new_conversation(AGENTS["curator"], "Phase 2 knowledge base", PATTERNS)
            print("1. Uploading")
            keys = await upload_all(meko, conv_id)
            print("2. Waiting for Meko to index")
            await wait_for_index(meko, conv_id, keys)
            print("3. Test questions")
            await probe(meko, conv_id)
            print("4. Bug watch")
            await bug_watch(meko)
    except (MekoError, Exception) as error:
        print(f"Stopped early: {root_cause(error)}")
        report["fatal"] = root_cause(error)
    report["calls"] = meko.log
    OUT_FILE.parent.mkdir(exist_ok=True)
    OUT_FILE.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    kb_ok = sum(p["kb_found"] for p in report["probes"])
    ctx_ok = sum(p["ctx_found"] for p in report["probes"])
    print(f"\nSUMMARY: knowledgebase_search {kb_ok} of {len(PROBES)}, context_search {ctx_ok} of {len(PROBES)}.")
    print(f"Saved to {OUT_FILE}. Tell the Contextcon Agent: phase 2 done.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
