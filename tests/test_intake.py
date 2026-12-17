"""Offline tests for Phase 3: contract checks, intake rules and the replay.

No database and no Meko: a MemoryStore and a fake Meko client stand in.
"""

import asyncio
import copy
import json
from pathlib import Path

import pytest

from replay import load_events, replay
from shield.contract import ContractError, validate
from shield.intake import Intake, apply_event, risk_reasons
from shield.meko import MekoError
from shield.store import SCHEMA_SQL, MemoryStore

HASH = "hmac:" + "a" * 64


def claim(check_id="c1", event_id="e1", flags=None, code="UNVERIFIED", outcome="unknown",
          kind="payment_claim", account=HASH, at="2026-12-01T10:00:00+01:00"):
    signals = {"amount_kobo": 5000000, "channel": "sms", "check_id": check_id, "checked_at": at,
               "claimed_bank": "GTBank", "claimed_reference": "000123", "currency": "NGN",
               "merchant_category": "spa", "merchant_ref": "m_test", "payer_account_hash": account,
               "payer_name_hash": None, "payer_phone_hash": None, "red_flags": flags or [],
               "schema_version": "1.0", "screenshot_phash": None, "sender_id": "GTBank"}
    return {"check_id": check_id, "event_id": event_id, "event_type": kind, "merchant_category": "spa",
            "merchant_ref": "m_test", "occurred_at": at, "reported": code != "CONFIRMED",
            "signals": signals, "stream_version": "1.0",
            "verdict": {"code": code, "decided_by": "rules", "owner_outcome": outcome,
                        "paystack_checked": False, "reasons": []}}


def refund(check_id="c1", event_id="r1"):
    return {"check_id": check_id, "event_id": event_id, "event_type": "refund_request",
            "merchant_category": "spa", "merchant_ref": "m_test", "occurred_at": "2026-12-01T12:00:00+01:00",
            "stream_version": "1.0", "details": {"amount_kobo": 5000000, "payer_account_hash": HASH,
                                                  "payer_phone_hash": None, "reason_code": "order_cancelled"}}


class FakeMeko:
    def __init__(self, fail_on=None):
        self.calls, self.fail_on, self.conversations = [], fail_on, 0

    async def new_conversation(self, agent_id, title, datapack_id):
        self.calls.append(("conversation_create", {"agent_id": agent_id, "datapack_id": datapack_id}))
        self.conversations += 1
        return f"conv-{self.conversations}"

    async def call(self, tool, args, step="", raise_on_error=True):
        self.calls.append((tool, args))
        if tool == self.fail_on:
            raise MekoError(f"{tool} failed")
        return {"ok": True}


def run(coro):
    return asyncio.run(coro)


# Contract

def test_valid_events_pass():
    validate(claim())
    validate(refund())


@pytest.mark.parametrize("change, message", [
    (lambda e: e["signals"].update(amount_kobo=500.5), "kobo"),
    (lambda e: e["signals"].update(payer_account_hash="0123456789"), "hmac"),
    (lambda e: e["signals"].update(screenshot_phash="phash:xyz"), "phash"),
    (lambda e: e["verdict"].update(code="ALIVE"), "verdict code"),
    (lambda e: e["verdict"].update(owner_outcome="maybe"), "owner_outcome"),
    (lambda e: e.update(stream_version="2.0"), "stream_version"),
    (lambda e: e["signals"].update(check_id="other"), "must match"),
    (lambda e: e.update(occurred_at="yesterday"), "ISO"),
])
def test_contract_rejects_bad_shapes(change, message):
    event = claim()
    change(event)
    with pytest.raises(ContractError, match=message):
        validate(event)


def test_raw_account_number_is_rejected_not_stored():
    event = claim()
    event["signals"]["payer_account_hash"] = "0123456789"
    store = MemoryStore()
    result = run(Intake(store).handle(event))
    assert result["status"] == "rejected"
    assert not store.events and not store.checks


# Intake rules

def test_clean_claim_is_stored_but_not_risky():
    store, meko = MemoryStore(), FakeMeko()
    result = run(Intake(store, meko).handle(claim(code="CONFIRMED")))
    assert result["status"] == "stored" and not result["risky"]
    assert meko.calls == []
    assert store.checks["c1"].report_count == 1


def test_red_flags_write_one_memory_in_one_conversation():
    store, meko = MemoryStore(), FakeMeko()
    result = run(Intake(store, meko).handle(claim(flags=["DATE_ODD"])))
    assert result["risky"] and result["memory"] and result["meko_calls"] == 3
    tools = [tool for tool, _ in meko.calls]
    assert tools == ["conversation_create", "memory_add", "conversation_add_message"]
    memory = meko.calls[1][1]
    assert memory["datapack_id"] == "e748b51e-3e55-4d0b-8763-4c46c5a3667d"  # signals, never patterns
    assert "DATE_ODD" in memory["text"] and HASH in memory["text"]
    assert store.checks["c1"].meko_conversation_id == "conv-1"


def test_repeat_report_updates_the_same_check_and_reuses_the_conversation():
    store, meko = MemoryStore(), FakeMeko()
    intake = Intake(store, meko)
    run(intake.handle(claim(flags=["DATE_ODD"])))
    run(intake.handle(claim(event_id="e2", kind="owner_outcome_update", outcome="fake",
                            at="2026-12-01T11:00:00+01:00")))
    row = store.checks["c1"]
    assert len(store.checks) == 1 and row.report_count == 2
    assert row.owner_outcome == "fake" and row.memory_count == 2
    assert meko.conversations == 1  # one conversation per check


def test_owner_says_real_is_not_risky():
    store = MemoryStore()
    intake = Intake(store)
    run(intake.handle(claim()))
    result = run(intake.handle(claim(event_id="e2", kind="owner_outcome_update", outcome="real")))
    assert not result["risky"]


def test_refund_after_unconfirmed_claim_is_risky_after_confirmed_is_not():
    store = MemoryStore()
    intake = Intake(store)
    run(intake.handle(claim(check_id="u", event_id="a")))
    run(intake.handle(claim(check_id="k", event_id="b", code="CONFIRMED")))
    assert run(intake.handle(refund(check_id="u", event_id="r1")))["risky"]
    assert not run(intake.handle(refund(check_id="k", event_id="r2")))["risky"]
    assert store.checks["u"].refund_requested


def test_duplicate_event_is_skipped():
    store, meko = MemoryStore(), FakeMeko()
    intake = Intake(store, meko)
    run(intake.handle(claim(flags=["DATE_ODD"])))
    again = run(intake.handle(claim(flags=["DATE_ODD"])))
    assert again["status"] == "duplicate"
    assert sum(1 for tool, _ in meko.calls if tool == "memory_add") == 1


def test_meko_failure_saves_nothing_so_a_rerun_retries():
    store = MemoryStore()
    result = run(Intake(store, FakeMeko(fail_on="memory_add")).handle(claim(flags=["DATE_ODD"])))
    assert result["status"] == "meko_failed"
    assert not store.events and not store.checks
    retry = run(Intake(store, FakeMeko()).handle(claim(flags=["DATE_ODD"])))
    assert retry["memory"]


def test_apply_event_never_changes_the_row_it_was_given():
    store = MemoryStore()
    run(Intake(store).handle(claim()))
    before = store.checks["c1"]
    snapshot = copy.deepcopy(before)
    apply_event(claim(event_id="e2", kind="owner_outcome_update", outcome="fake", flags=["X"]), before)
    assert before == snapshot
    assert risk_reasons(claim(event_id="e3", kind="owner_outcome_update", outcome="fake"), before)


# Replay over the real synthetic stream

def test_replay_of_the_full_stream_offline():
    events = load_events()
    store, meko = MemoryStore(), FakeMeko()
    report = run(replay(events, store, meko, progress=False))
    assert report["events_read"] == 1000
    assert report["status"]["stored"] == 1000 and "rejected" not in report["status"]
    assert report["checks"] == 302 and report["repeat_reports"] == 102
    assert report["risk_reasons"] == {"red_flags": 38, "owner_says_fake": 24,
                                      "refund_after_unconfirmed_claim": 10}
    assert report["status"]["memories"] == 72
    assert report["risky_checks"] == meko.conversations == 49
    assert report["status"]["meko_calls"] == 72 * 2 + 49
    # A second run stores nothing new and writes no memory.
    again = run(replay(events, store, meko, progress=False))
    assert again["status"].get("duplicate") == 1000 and again["status"].get("memories", 0) == 0


def test_replay_never_reads_ground_truth():
    source = Path("replay.py").read_text(encoding="utf-8") + Path("shield/intake.py").read_text(encoding="utf-8")
    assert "ground_truth" not in source


def test_schema_indexes_every_lookup_field():
    sql = " ".join(SCHEMA_SQL)
    for column in ("payer_account_hash", "payer_phone_hash", "payer_name_hash", "claimed_reference",
                   "screenshot_phash"):
        assert f"({column})" in sql


def test_sqlite_store_round_trip_and_rerun(tmp_path):
    from shield.store import SqliteStore
    path = tmp_path / "shield.sqlite"
    store = SqliteStore(path)
    store.ensure_schema()
    report = run(replay(load_events(), store, FakeMeko(), progress=False))
    assert store.counts() == {"events": 1000, "checks": 302, "risky_checks": 49}
    assert report["status"]["memories"] == 72
    store.close()
    again = SqliteStore(path)
    again.ensure_schema()
    assert again.load() == {"events": 1000, "checks": 302}
    meko = FakeMeko()
    second = run(replay(load_events(), again, meko, progress=False))
    assert second["status"].get("duplicate") == 1000 and meko.calls == []
    row = next(r for r in again.checks.values() if r.risky)
    assert isinstance(row.red_flags, list) and row.risky is True and row.meko_conversation_id
    again.close()
