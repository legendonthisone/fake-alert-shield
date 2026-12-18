"""Phase 4: run every payment check through the pattern matcher and verdict agent.

The 1,000 events are walked in time order. Before each payment claim is stored,
Shield searches only the checks seen EARLIER (no peeking at the future), decides
the verdict, and records "network off" (the checker alone) next to "network on".

Modes:
    python match_replay.py --dry-run   decisions and counts only: no Meko, no Bedrock (free, about 2 s)
    python match_replay.py             also explains each changed verdict with Nova Lite and writes
                                       one Meko conversation per changed check (the decision trace)

Cost of the full run: at most --explain-limit Nova Lite calls (default 25), about USD 0.002.
The code stops calling Bedrock at USD 4.50 of total Shield spend (day0_output/bedrock_spend.json).
Verdicts are saved in data/local/shield.sqlite, table shield_verdicts (gitignored).
Results: day0_output/phase4_matches.json. Never reads the answer file used for evaluation.
"""

import argparse
import asyncio
import json
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path

from replay import load_events
from shield.intake import Intake
from shield.matcher import find_matches
from shield.meko import AGENTS, DATAPACKS, MekoClient, MekoError, hits, redact
from shield.store import MemoryStore
from shield.verdict import RULE, decide

OUT_FILE = Path("day0_output") / "phase4_matches.json"
DB_FILE = Path("data") / "local" / "shield.sqlite"
KB_CUTOFF = 0.55  # knowledgebase_search always returns its best hit; only closer than this counts
KB_QUERIES = {
    "screenshot_phash": "same receipt screenshot reused at several shops",
    "claimed_reference": "one real transaction reference replayed at several shops",
    "payer_phone_hash": "same phone number behind different names asks for a refund",
    "payer_account_hash": "forged credit alert from the same paying account at several shops",
}

VERDICT_SQL = """CREATE TABLE IF NOT EXISTS shield_verdicts (
    check_id             TEXT PRIMARY KEY,
    merchant_ref         TEXT NOT NULL,
    decided_at           TEXT NOT NULL,
    checker_code         TEXT NOT NULL,
    code                 TEXT NOT NULL,
    changed              INTEGER NOT NULL,
    reasons              TEXT NOT NULL,
    evidence             TEXT NOT NULL,
    explanation          TEXT,
    explanation_source   TEXT,
    kb_passage           TEXT,
    meko_conversation_id TEXT)"""


async def decide_all(events: list[dict]) -> list[dict]:
    """Walk the stream in order; decide each payment claim using only the past."""
    store, decisions = MemoryStore(), []
    intake = Intake(store)  # no Meko here: this only keeps the past check rows up to date
    for event in events:
        if event["event_type"] == "payment_claim" and not store.has_event(event["event_id"]):
            result = find_matches(store.checks.values(), event["signals"], exclude_check_id=event["check_id"])
            decision = decide(event["verdict"], result, event["merchant_ref"])
            decisions.append({"check_id": event["check_id"], "merchant_ref": event["merchant_ref"],
                              "decided_at": event["occurred_at"], "decision": decision,
                              "fields": [m.field for m in result.strong]})
        await intake.handle(event)
    return decisions


def counts(decisions: list[dict]) -> dict:
    changed = [d for d in decisions if d["decision"].changed]
    with_strong = [d for d in decisions if d["fields"]]
    return {
        "payment_claims": len(decisions),
        "network_off": dict(Counter(d["decision"].checker_code for d in decisions)),
        "network_on": dict(Counter(d["decision"].code for d in decisions)),
        "changed_unverified_to_suspicious": len(changed),
        "strong_evidence_checks": len(with_strong),
        "strong_evidence_by_field": dict(Counter(f for d in with_strong for f in d["fields"])),
        "confirmed_changed": sum(1 for d in decisions if d["decision"].checker_code == "CONFIRMED"
                                 and d["decision"].changed),
        "network_made_confirmed": sum(1 for d in decisions if d["decision"].code == "CONFIRMED"
                                      and d["decision"].checker_code != "CONFIRMED"),
    }


async def kb_passage(meko, conv_id: str, fields: list[str]) -> dict | None:
    query = next((KB_QUERIES[f] for f in fields if f in KB_QUERIES), None)
    if not query:
        return None
    data = await meko.call("knowledgebase_search", {
        "query": query, "conversation_id": conv_id, "datapack_id": DATAPACKS["patterns"],
        "agent_id": AGENTS["verdict"], "limit": 3}, step="kb_search")
    best = min(hits(data), key=lambda h: h.get("distance", 9), default=None)
    if not best or best.get("distance", 9) > KB_CUTOFF:
        return {"query": query, "used": False, "distance": best.get("distance") if best else None}
    section = (best.get("chunk_text") or "").split("\n", 1)[0].removeprefix("Section: ")
    return {"query": query, "used": True, "distance": round(best["distance"], 3), "section": section}


async def explain_and_trace(decisions: list[dict], limit: int, explainer, meko) -> dict:
    stats = Counter()
    for item in [d for d in decisions if d["decision"].changed][:limit]:
        decision = item["decision"]
        explained = explainer.explain(decision)
        item["explanation"] = explained
        stats["bedrock_calls"] += explained["source"].startswith("amazon")
        try:
            conv = await meko.new_conversation(AGENTS["verdict"], f"Shield verdict {item['check_id']}",
                                               DATAPACKS["signals"])
            passage = await kb_passage(meko, conv, item["fields"])
            item["kb"] = passage
            await meko.call("conversation_add_message", {
                "conversation_id": conv, "agent_id": AGENTS["verdict"], "datapack_id": DATAPACKS["signals"],
                "input": f"Payment check {item['check_id']}: checker said {decision.checker_code}. "
                         f"Strong matches on: {', '.join(item['fields'])}.",
                "output": f"Verdict {decision.code}. {explained['text']}",
                "reasoning": RULE + (f" Playbook passage: {passage['section']}." if passage and passage["used"] else ""),
                "metadata": json.dumps({"evidence": decision.evidence, "explanation_source": explained["source"]}),
                "plan": ["Search past checks an owner called fake for this payer's identifiers",
                         "Apply the risk rules: a match only makes the verdict stricter",
                         "Explain the verdict in plain words"]}, step="trace", raise_on_error=False)
            item["meko_conversation_id"] = conv
            stats["traced"] += 1
        except MekoError as error:
            stats["meko_errors"] += 1
            item["meko_error"] = str(error)[:200]
    return dict(stats)


def save_verdicts(decisions: list[dict], path: Path = DB_FILE) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    try:
        con.execute(VERDICT_SQL)
        rows = []
        for d in decisions:
            dec, exp, kb = d["decision"], d.get("explanation") or {}, d.get("kb") or {}
            rows.append((d["check_id"], d["merchant_ref"], d["decided_at"], dec.checker_code, dec.code,
                         int(dec.changed), json.dumps(dec.reasons), json.dumps(dec.evidence),
                         exp.get("text"), exp.get("source"), kb.get("section") if kb.get("used") else None,
                         d.get("meko_conversation_id")))
        con.executemany("INSERT OR REPLACE INTO shield_verdicts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        con.commit()
        return con.execute("SELECT count(*) FROM shield_verdicts").fetchone()[0]
    finally:
        con.close()


async def main(args) -> int:
    started = time.perf_counter()
    events = load_events()
    decisions = await decide_all(events)
    report = {"mode": "dry-run" if args.dry_run else "full", **counts(decisions)}
    examples = [{"check_id": d["check_id"], "checker": d["decision"].checker_code, "shield": d["decision"].code,
                 "fields": d["fields"], "reasons": d["decision"].reasons}
                for d in decisions if d["decision"].changed][:5]
    meko_log: list = []
    if not args.dry_run:
        from shield.explain import Explainer
        explainer = Explainer()
        async with MekoClient() as meko:
            report["explain"] = await explain_and_trace(decisions, args.explain_limit, explainer, meko)
            meko_log = meko.log
        report["explain"].update({"model_fallbacks": explainer.fallbacks,
                                  "bedrock_total_spend_usd": round(explainer.budget.spent, 6)})
        report["verdict_rows_saved"] = save_verdicts(decisions)
        examples = [{"check_id": d["check_id"], "shield": d["decision"].code,
                     "explanation": (d.get("explanation") or {}).get("text"),
                     "source": (d.get("explanation") or {}).get("source"), "kb": d.get("kb")}
                    for d in decisions if d.get("explanation")][:5]
    report["examples"] = examples
    report["seconds"] = round(time.perf_counter() - started, 1)
    if meko_log:
        ms = sorted(e["ms"] for e in meko_log)
        report["meko"] = {"calls": len(meko_log), "errors": sum(e["error"] for e in meko_log),
                          "median_ms": ms[len(ms) // 2], "max_ms": ms[-1]}
    OUT_FILE.parent.mkdir(exist_ok=True)
    OUT_FILE.write_text(json.dumps(redact({"report": report, "meko_log": meko_log}), indent=2, default=str),
                        encoding="utf-8")
    print(json.dumps(redact(report), indent=2, default=str))
    print(f"Saved to {OUT_FILE}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="no Meko, no Bedrock")
    parser.add_argument("--explain-limit", type=int, default=25, help="most changed verdicts to explain")
    sys.exit(asyncio.run(main(parser.parse_args())))
