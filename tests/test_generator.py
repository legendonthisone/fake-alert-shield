"""Checks for the synthetic event stream (Phase 1). Run: python -m pytest -q"""

import json
import re
from datetime import datetime, timedelta

import pytest

from generator.generate_events import CAMPAIGNS, DAYS, START, generate
from generator.hashing import hamming, hash_account, hash_name, hash_phone, normalise_account, normalise_name, normalise_phone

SIGNAL_FIELDS = {
    "schema_version", "check_id", "checked_at", "channel", "amount_kobo", "currency",
    "claimed_bank", "sender_id", "claimed_reference", "payer_name_hash", "payer_account_hash",
    "payer_phone_hash", "screenshot_phash", "red_flags", "merchant_ref", "merchant_category",
}
VERDICT_FIELDS = {"code", "decided_by", "paystack_checked", "owner_outcome", "reasons"}
HMAC = re.compile(r"^hmac:[0-9a-f]{64}$")
PHASH = re.compile(r"^phash:[0-9a-f]{16}$")


@pytest.fixture(scope="module")
def stream():
    return generate()


@pytest.fixture(scope="module")
def events(stream):
    return stream[0]


@pytest.fixture(scope="module")
def truth(stream):
    return stream[1]


def claims(events):
    return [e for e in events if e["event_type"] == "payment_claim"]


def test_same_seed_gives_same_stream(stream):
    again = generate()
    assert json.dumps(again, sort_keys=True) == json.dumps(stream, sort_keys=True)


def test_counts(events, truth):
    assert 950 <= len(events) <= 1050
    assert len({e["merchant_ref"] for e in events}) == 10
    labels = [t["label"] for t in truth["checks"].values()]
    assert labels.count("lookalike") == 20
    assert len(truth["campaigns"]) == 4
    assert {"payment_claim", "owner_outcome_update", "bank_credit_posted", "goods_released",
            "refund_request", "new_customer_contact"} <= {e["event_type"] for e in events}


def test_events_inside_window_and_sorted(events):
    times = [datetime.fromisoformat(e["occurred_at"]) for e in events]
    assert times == sorted(times)
    assert min(times) >= START
    assert max(times) < START + timedelta(days=DAYS + 2)  # late owner answers can spill over


def test_each_campaign_hits_three_or_more_shops_in_order(events, truth):
    by_check = {e["check_id"]: e for e in claims(events)}
    for camp in truth["campaigns"]:
        assert camp["shops_hit"] >= 3
        hits = [by_check[c] for c in camp["check_ids"]]
        assert len({h["merchant_ref"] for h in hits}) == camp["shops_hit"]
        times = [h["occurred_at"] for h in hits]
        assert times == sorted(times)


def test_campaigns_share_their_trail(events, truth):
    by_check = {e["check_id"]: e for e in claims(events)}
    for camp in truth["campaigns"]:
        signals = [by_check[c]["signals"] for c in camp["check_ids"]]
        for name in camp["shared_fields"]:
            values = [s[name] for s in signals]
            assert all(v is not None for v in values), (camp["campaign_id"], name)
            if name == "screenshot_phash":
                assert all(hamming(v, camp["base_phash"]) <= 3 for v in values)
            else:
                assert len(set(values)) == 1, (camp["campaign_id"], name)


def test_no_unrelated_screenshot_near_the_planted_one(events, truth):
    base = next(c["base_phash"] for c in truth["campaigns"] if c["base_phash"])
    planted = set(next(c["check_ids"] for c in truth["campaigns"] if c["base_phash"]))
    for event in claims(events):
        phash = event["signals"]["screenshot_phash"]
        if phash and event["check_id"] not in planted:
            assert hamming(phash, base) > 10


def test_lookalikes_copy_bank_and_amount_of_a_campaign_hit(events, truth):
    by_check = {e["check_id"]: e for e in claims(events)}
    campaign_keys = {(by_check[c]["signals"]["claimed_bank"], by_check[c]["signals"]["amount_kobo"])
                     for camp in truth["campaigns"] for c in camp["check_ids"]}
    campaign_payers = {by_check[c]["signals"]["payer_name_hash"]
                       for camp in truth["campaigns"] for c in camp["check_ids"]}
    for check_id, label in ((k, v["label"]) for k, v in truth["checks"].items()):
        if label == "lookalike":
            signals = by_check[check_id]["signals"]
            assert (signals["claimed_bank"], signals["amount_kobo"]) in campaign_keys
            assert signals["payer_name_hash"] not in campaign_payers


def test_no_raw_personal_data_in_events(events, truth):
    text = "\n".join(json.dumps(e) for e in events)
    for person in truth["people"]:
        for raw in (person["name"], normalise_name(person["name"]), person["phone"],
                    normalise_phone(person["phone"]), person["account"]):
            assert raw not in text, raw


def test_amounts_are_kobo_integers(events):
    for event in events:
        for holder in (event.get("signals"), event.get("details")):
            if holder and "amount_kobo" in holder:
                amount = holder["amount_kobo"]
                assert isinstance(amount, int) and not isinstance(amount, bool)
                assert amount > 0 and amount % 100 == 0


def test_contract_v1_shapes(events):
    for event in events:
        if event["event_type"] not in ("payment_claim", "owner_outcome_update"):
            continue
        signals, verdict = event["signals"], event["verdict"]
        assert set(signals) == SIGNAL_FIELDS
        assert set(verdict) == VERDICT_FIELDS
        assert signals["schema_version"] == "1.0" and signals["currency"] == "NGN"
        assert signals["channel"] in {"sms", "screenshot", "whatsapp_text"}
        assert verdict["code"] in {"CONFIRMED", "NOT_FOUND", "SUSPICIOUS", "UNVERIFIED"}
        assert verdict["decided_by"] == "rules"
        assert verdict["owner_outcome"] in {"unknown", "fake", "real"}
        assert not (verdict["code"] == "CONFIRMED" and verdict["owner_outcome"] == "fake")
        for name in ("payer_name_hash", "payer_account_hash", "payer_phone_hash"):
            assert signals[name] is None or HMAC.match(signals[name])
        assert signals["screenshot_phash"] is None or PHASH.match(signals["screenshot_phash"])
        assert (signals["screenshot_phash"] is not None) == (signals["channel"] == "screenshot")
        assert event["reported"] == (verdict["code"] != "CONFIRMED")


def test_outcome_updates_repeat_an_earlier_check(events):
    first = {}
    for event in events:
        if event["event_type"] == "payment_claim":
            first[event["check_id"]] = event
        elif event["event_type"] == "owner_outcome_update":
            original = first[event["check_id"]]  # must already exist
            assert event["signals"] == original["signals"]
            assert event["verdict"]["code"] == original["verdict"]["code"]
            assert event["verdict"]["owner_outcome"] in {"fake", "real"}


def test_ground_truth_fraud_labels_match_owner_answers(events, truth):
    for event in events:
        if event["event_type"] == "owner_outcome_update":
            is_fraud = truth["checks"][event["check_id"]]["is_fraud"]
            assert (event["verdict"]["owner_outcome"] == "fake") == is_fraud


def test_hashing_follows_contract_rule_3():
    assert normalise_name("  adebayo,  O. okafor ") == "ADEBAYO O OKAFOR"
    assert normalise_phone("0803 123 4567") == "+2348031234567"
    assert normalise_phone("+234 (803) 123-4567") == "+2348031234567"
    assert normalise_phone("12345") is None
    assert normalise_account("0123-456 789") == "0123456789"
    assert normalise_account("01234****9") is None
    assert hash_name("ade okafor") == hash_name("ADE  OKAFOR.")
    assert hash_phone("08031234567") == hash_phone("+2348031234567")
    assert hash_account("0123456789").startswith("hmac:")


def test_campaign_specs_planted(truth):
    assert [c["campaign_id"] for c in truth["campaigns"]] == [c["campaign_id"] for c in CAMPAIGNS]
