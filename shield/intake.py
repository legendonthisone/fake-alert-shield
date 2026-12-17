"""Intake agent: the front door for every event a checker sends Shield.

For each event it:
1. checks the shape against contract v1.0 (bad events are rejected)
2. skips events it has already stored (safe to replay or rerun)
3. stores the raw event, and keeps one summary row per check_id; a repeat
   report for the same check updates that row (contract rule 5)
4. decides if the event is risky (knowledge/shield-risk-rules.md, rule 3):
   - a payment claim with red flags
   - the owner says the payment was fake
   - a refund request after a claim that was never confirmed
5. only for risky events: writes a memory in the signals datapack, inside
   one Meko conversation per check (that conversation is the trace)

Nothing here is shared with other shops. Sharing needs Gate 1 and Gate 2
(Phase 5, curator agent). Intake never calls Bedrock.
"""

import json
from dataclasses import replace

from shield.contract import ContractError, validate
from shield.meko import AGENTS, DATAPACKS, MekoError
from shield.store import CheckRow, MemoryStore

RISK_RULE = ("Rule 3 of the Shield risk rules: only risky signals become memories "
             "(red flags, an owner answer of fake, a refund request after an unconfirmed claim).")


def naira(kobo: int | None) -> str:
    return "an unknown amount" if kobo is None else f"NGN {kobo / 100:,.2f}"


def risk_reasons(event: dict, before: CheckRow | None) -> list[str]:
    """Why this event is risky. An empty list means it is not."""
    kind, reasons = event["event_type"], []
    if kind == "payment_claim" and event["signals"]["red_flags"]:
        reasons.append("red flags " + ", ".join(event["signals"]["red_flags"]))
    if kind in ("payment_claim", "owner_outcome_update"):
        was_fake = before is not None and before.owner_outcome == "fake"
        if event["verdict"]["owner_outcome"] == "fake" and not was_fake:
            reasons.append("the shop owner says this payment was fake")
    if kind == "refund_request" and before is not None and before.verdict_code != "CONFIRMED":
        reasons.append(f"refund request after a {before.verdict_code or 'never checked'} claim")
    return reasons


def apply_event(event: dict, before: CheckRow | None) -> CheckRow | None:
    """The check row after this event (a copy; nothing is saved here)."""
    kind, check_id = event["event_type"], event.get("check_id")
    if not check_id:
        return None
    if kind in ("payment_claim", "owner_outcome_update"):
        s, v = event["signals"], event["verdict"]
        row = replace(before) if before else CheckRow(
            check_id=check_id, merchant_ref=event["merchant_ref"],
            merchant_category=event["merchant_category"], first_seen=s["checked_at"],
            last_updated=event["occurred_at"])
        row.red_flags = list(row.red_flags)
        for name in ("channel", "amount_kobo", "claimed_bank", "claimed_reference",
                     "payer_account_hash", "payer_phone_hash", "payer_name_hash", "screenshot_phash"):
            if s.get(name) is not None:
                setattr(row, name, s[name])
        row.red_flags = sorted(set(row.red_flags) | set(s["red_flags"]))
        row.verdict_code = v["code"]
        row.owner_outcome = v["owner_outcome"]
        row.report_count += 1
        row.last_updated = event["occurred_at"]
        return row
    if kind == "refund_request" and before is not None:
        row = replace(before, red_flags=list(before.red_flags))
        row.refund_requested = True
        row.last_updated = event["occurred_at"]
        return row
    return None  # credits and goods released only go to the event table


def memory_text(event: dict, row: CheckRow, reasons: list[str]) -> str:
    trail = ", ".join(f"{name} {getattr(row, name)}" for name in (
        "payer_account_hash", "payer_phone_hash", "payer_name_hash", "screenshot_phash")
        if getattr(row, name))
    reference = f", reference {row.claimed_reference}" if row.claimed_reference else ""
    return (f"Shield risky signal (synthetic test data). Check {row.check_id} at a "
            f"{row.merchant_category} shop (merchant {row.merchant_ref}), first seen {row.first_seen}: "
            f"{row.channel or 'unknown'} alert claiming {row.claimed_bank or 'an unknown bank'}, "
            f"{naira(row.amount_kobo)}{reference}. Event {event['event_type']} at {event['occurred_at']}. "
            f"Why risky: {'; '.join(reasons)}. Checker verdict {row.verdict_code}, owner outcome "
            f"{row.owner_outcome}. Trail: {trail or 'no hashed identifiers'}.")


class Intake:
    def __init__(self, store: MemoryStore, meko=None, datapack_id: str = DATAPACKS["signals"],
                 agent_id: str = AGENTS["intake"]):
        self.store, self.meko = store, meko
        self.datapack_id, self.agent_id = datapack_id, agent_id

    async def handle(self, event: dict) -> dict:
        try:
            validate(event)
        except ContractError as error:
            return {"status": "rejected", "reason": str(error), "event_id": (event or {}).get("event_id")}
        if self.store.has_event(event["event_id"]):
            return {"status": "duplicate", "event_id": event["event_id"]}

        before = self.store.get_check(event["check_id"]) if event.get("check_id") else None
        after = apply_event(event, before)
        reasons = risk_reasons(event, before)
        result = {"status": "stored", "event_id": event["event_id"], "event_type": event["event_type"],
                  "risky": bool(reasons and after), "reasons": reasons, "memory": False, "meko_calls": 0}

        if reasons and after is not None:
            after.risky = True
            if self.meko is not None:
                try:
                    calls = await self._remember(event, after, reasons)
                except MekoError as error:
                    # Save nothing, so a rerun tries this event again.
                    return {**result, "status": "meko_failed", "reason": str(error)}
                after.memory_count += 1
                result.update(memory=True, meko_calls=calls)

        self.store.add_event(event)
        if after is not None:
            self.store.put_check(after)
        return result

    async def _remember(self, event: dict, row: CheckRow, reasons: list[str]) -> int:
        calls = 0
        if not row.meko_conversation_id:
            row.meko_conversation_id = await self.meko.new_conversation(
                self.agent_id, f"Shield check {row.check_id}", self.datapack_id)
            calls += 1
        text = memory_text(event, row, reasons)
        await self.meko.call("memory_add", {
            "text": text, "conversation_id": row.meko_conversation_id, "agent_id": self.agent_id,
            "datapack_id": self.datapack_id,
            "metadata": json.dumps({"check_id": row.check_id, "event_id": event["event_id"],
                                    "reasons": reasons, "source": "shield-intake"})},
            step=f"memory_add {event['event_id']}")
        calls += 1
        await self.meko.call("conversation_add_message", {
            "conversation_id": row.meko_conversation_id, "agent_id": self.agent_id,
            "datapack_id": self.datapack_id,
            "input": f"{event['event_type']} event {event['event_id']} for check {row.check_id}",
            "output": f"Stored the event. Risky: {'; '.join(reasons)}. Wrote one memory to the signals datapack.",
            "reasoning": RISK_RULE,
            "plan": ["Check the event against contract v1.0", "Store the raw event and update the check row",
                     "Write a memory because the event is risky"]},
            step=f"trace {event['event_id']}", raise_on_error=False)  # memory is saved; a lost trace line must not repeat it
        calls += 1
        return calls
