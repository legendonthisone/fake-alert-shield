"""Check incoming events against pattern network contract v1.0.

The authoritative contract is docs/pattern-network-contract.md in the
ghost-credit repo (FINAL v1.0, 19 Nov 2026). This module checks the shapes
Shield relies on, so a bad event is rejected at the door instead of
poisoning the tables or the memory.

Rules checked here:
- money is an integer number of kobo, above zero
- payer details are HMAC hashes only ("hmac:" plus 64 hex characters)
- a screenshot is a perceptual hash only ("phash:" plus 16 hex characters)
- verdict codes and owner outcomes come from fixed lists
"""

import re
from datetime import datetime

STREAM_VERSION = "1.0"
SCHEMA_VERSION = "1.0"

CHECK_EVENTS = {"payment_claim", "owner_outcome_update"}
DETAIL_EVENTS = {"bank_credit_posted", "goods_released", "new_customer_contact", "refund_request"}
EVENT_TYPES = CHECK_EVENTS | DETAIL_EVENTS

VERDICT_CODES = {"CONFIRMED", "NOT_FOUND", "SUSPICIOUS", "UNVERIFIED"}
OWNER_OUTCOMES = {"unknown", "fake", "real"}

HASH = re.compile(r"hmac:[0-9a-f]{64}")
PHASH = re.compile(r"phash:[0-9a-f]{16}")
HASH_FIELDS = ("payer_account_hash", "payer_phone_hash", "payer_name_hash")


class ContractError(ValueError):
    """The event does not match contract v1.0."""


def _need(condition: bool, message: str) -> None:
    if not condition:
        raise ContractError(message)


def _check_hash(value, name: str) -> None:
    _need(value is None or (isinstance(value, str) and HASH.fullmatch(value) is not None),
          f"{name} must be null or an hmac hash")


def _check_time(value, name: str) -> None:
    _need(isinstance(value, str), f"{name} must be a timestamp string")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise ContractError(f"{name} is not an ISO timestamp") from error
    _need(parsed.tzinfo is not None, f"{name} must carry a time zone")


def _check_kobo(value, name: str) -> None:
    _need(isinstance(value, int) and not isinstance(value, bool) and value > 0,
          f"{name} must be a whole number of kobo above zero")


def validate(event: dict) -> dict:
    """Return the event unchanged if it matches contract v1.0, else raise ContractError."""
    _need(isinstance(event, dict), "event must be an object")
    for key in ("event_id", "event_type", "merchant_ref", "merchant_category", "occurred_at"):
        _need(isinstance(event.get(key), str) and event[key], f"missing {key}")
    _need(event.get("stream_version") == STREAM_VERSION, "stream_version must be 1.0")
    _need(event["event_type"] in EVENT_TYPES, f"unknown event_type {event['event_type']!r}")
    _check_time(event["occurred_at"], "occurred_at")
    check_id = event.get("check_id")
    _need(check_id is None or (isinstance(check_id, str) and check_id), "check_id must be null or text")

    if event["event_type"] in CHECK_EVENTS:
        _need(isinstance(check_id, str), "a payment check needs a check_id")
        _need(isinstance(event.get("reported"), bool), "reported must be true or false")
        signals, verdict = event.get("signals"), event.get("verdict")
        _need(isinstance(signals, dict), "missing signals")
        _need(isinstance(verdict, dict), "missing verdict")
        _need(signals.get("schema_version") == SCHEMA_VERSION, "signals.schema_version must be 1.0")
        _need(signals.get("check_id") == check_id, "signals.check_id must match check_id")
        _check_kobo(signals.get("amount_kobo"), "signals.amount_kobo")
        _need(signals.get("currency") == "NGN", "currency must be NGN")
        _check_time(signals.get("checked_at"), "signals.checked_at")
        for name in HASH_FIELDS:
            _check_hash(signals.get(name), f"signals.{name}")
        phash = signals.get("screenshot_phash")
        _need(phash is None or (isinstance(phash, str) and PHASH.fullmatch(phash) is not None),
              "signals.screenshot_phash must be null or phash: plus 16 hex characters")
        flags = signals.get("red_flags")
        _need(isinstance(flags, list) and all(isinstance(f, str) for f in flags),
              "signals.red_flags must be a list of codes")
        _need(verdict.get("code") in VERDICT_CODES, f"unknown verdict code {verdict.get('code')!r}")
        _need(verdict.get("owner_outcome") in OWNER_OUTCOMES,
              f"unknown owner_outcome {verdict.get('owner_outcome')!r}")
    else:
        details = event.get("details")
        _need(isinstance(details, dict), "missing details")
        if "amount_kobo" in details:
            _check_kobo(details["amount_kobo"], "details.amount_kobo")
        for name in HASH_FIELDS:
            if name in details:
                _check_hash(details[name], f"details.{name}")
        if event["event_type"] != "new_customer_contact":
            _need(isinstance(check_id, str), f"{event['event_type']} needs a check_id")
    return event
