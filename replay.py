"""Phase 3: replay the 1,000 synthetic events through the intake agent.

Modes:
    python replay.py --dry-run     no database, no Meko: checks the logic only (free, about 2 s)
    python replay.py               full run: local SQLite tables plus Meko memories for risky events

Safe to rerun: events already in the database are skipped, so no memory is
ever written twice. Results go to day0_output/phase3_replay.json (local only,
secrets removed). Free on Meko Standard Tier. No Bedrock, no AWS.

Tables live in data/local/shield.sqlite (17 Dec 2026): Meko removed its AMP
Postgres tools and the old database's allow-list can't follow the laptop's
changing address. Meko keeps the memories, traces and knowledge base.
"""

import argparse
import asyncio
import json
import sys
import time
from collections import Counter
from pathlib import Path

from shield.intake import Intake
from shield.meko import MekoClient, redact
from shield.store import MemoryStore, SqliteStore

EVENTS = Path("data") / "events.jsonl"
OUT_FILE = Path("day0_output") / "phase3_replay.json"
DB_FILE = Path("data") / "local" / "shield.sqlite"  # gitignored (data/local/ and *.sqlite)
MAX_MEKO_FAILURES = 3


def reason_code(reason: str) -> str:
    if reason.startswith("red flags"):
        return "red_flags"
    if reason.startswith("refund request"):
        return "refund_after_unconfirmed_claim"
    return "owner_says_fake"


def load_events(path: Path = EVENTS) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


async def replay(events: list[dict], store: MemoryStore, meko=None, progress: bool = True) -> dict:
    intake = Intake(store, meko)
    counts, kinds, reasons, timings = Counter(), Counter(), Counter(), []
    rejected, failures, in_a_row = [], [], 0
    started = time.perf_counter()
    for number, event in enumerate(events, start=1):
        tick = time.perf_counter()
        result = await intake.handle(event)
        timings.append(round((time.perf_counter() - tick) * 1000, 1))
        counts[result["status"]] += 1
        if result["status"] == "rejected":
            rejected.append(result)
        if result["status"] == "meko_failed":
            failures.append(result)
            in_a_row += 1
            if in_a_row >= MAX_MEKO_FAILURES:
                print(f"  Stopping: {in_a_row} Meko failures in a row. Last: {result['reason'][:200]}")
                break
            continue
        in_a_row = 0
        if result["status"] == "stored":
            kinds[result["event_type"]] += 1
            for reason in result["reasons"]:
                reasons[reason_code(reason)] += 1
            counts["risky"] += result["risky"]
            counts["memories"] += result["memory"]
            counts["meko_calls"] += result["meko_calls"]
            if result["memory"]:
                store.flush()  # save at once, so a crash can never lead to a second memory
        if progress and number % 100 == 0:
            print(f"  {number} events done ({time.perf_counter() - started:.0f} s)")
    store.flush()
    checks = store.checks.values()
    return {
        "events_read": len(events),
        "status": dict(counts),
        "stored_by_type": dict(kinds),
        "risk_reasons": dict(reasons),
        "checks": len(store.checks),
        "risky_checks": sum(1 for row in checks if row.risky),
        "checks_with_memory": sum(1 for row in checks if row.memory_count),
        "repeat_reports": sum(1 for row in checks if row.report_count > 1),
        "seconds": round(time.perf_counter() - started, 1),
        "ms_per_event": {"median": sorted(timings)[len(timings) // 2] if timings else 0,
                         "max": max(timings) if timings else 0},
        "rejected": rejected[:20],
        "meko_failures": failures[:20],
    }


async def main(args) -> int:
    events = load_events()
    print(f"Read {len(events)} events from {EVENTS}")
    report: dict = {"mode": "dry-run" if args.dry_run else "full"}
    meko_log: list = []
    try:
        if args.dry_run:
            report.update(await replay(events, MemoryStore()))
        else:
            DB_FILE.parent.mkdir(parents=True, exist_ok=True)
            store = SqliteStore(DB_FILE)
            try:
                store.ensure_schema()
                report["already_stored"] = store.load()
                print(f"Tables ready in {DB_FILE}. Already stored: {report['already_stored']}")
                async with MekoClient() as meko:
                    report.update(await replay(events, store, meko))
                    meko_log = meko.log
                report["database_counts"] = store.counts()
            finally:
                store.close()
    except Exception as error:  # print a short reason, never a secret
        report["fatal"] = f"{type(error).__name__}: {str(error)[:300]}"
        print(f"Stopped early: {report['fatal']}")
    if meko_log:
        ms = sorted(entry["ms"] for entry in meko_log)
        report["meko"] = {"calls": len(meko_log), "errors": sum(e["error"] for e in meko_log),
                          "median_ms": ms[len(ms) // 2], "max_ms": ms[-1]}
    OUT_FILE.parent.mkdir(exist_ok=True)
    OUT_FILE.write_text(json.dumps(redact({"report": report, "meko_log": meko_log[:400]}),
                                   indent=2, default=str), encoding="utf-8")
    print(json.dumps(redact(report), indent=2, default=str))
    print(f"Saved to {OUT_FILE}")
    return 1 if "fatal" in report or report.get("status", {}).get("meko_failed") else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="no database, no Meko")
    sys.exit(asyncio.run(main(parser.parse_args())))
