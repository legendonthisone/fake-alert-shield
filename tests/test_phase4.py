"""Offline tests for Phase 4: pattern matcher, verdict agent, explainer and the replay.

No Meko and no Bedrock: a fake Bedrock client stands in.
"""

import asyncio
import sqlite3
from pathlib import Path

from match_replay import counts, decide_all, save_verdicts
from replay import load_events
from shield.explain import ADVICE, Budget, Explainer, acceptable
from shield.matcher import find_matches
from shield.store import CheckRow
from shield.verdict import decide
from tests.test_intake import HASH, claim

OTHER = "hmac:" + "b" * 64


def row(check_id="p1", outcome="fake", shop="m_other", **fields):
    base = dict(check_id=check_id, merchant_ref=shop, merchant_category="spa", first_seen="2026-12-01T09:00:00+01:00",
                last_updated="2026-12-01T09:00:00+01:00", owner_outcome=outcome)
    base.update(fields)
    return CheckRow(**base)


def signals(**fields):
    base = {"payer_account_hash": None, "payer_phone_hash": None, "payer_name_hash": None,
            "claimed_reference": None, "screenshot_phash": None}
    base.update(fields)
    return base


def unverified():
    return {"code": "UNVERIFIED", "reasons": ["This payment could not be checked automatically"]}


# Matcher

def test_strong_match_on_account_from_a_fake_payment():
    result = find_matches([row(payer_account_hash=HASH)], signals(payer_account_hash=HASH))
    assert [m.field for m in result.strong] == ["payer_account_hash"]


def test_gate_1_red_flags_alone_never_count():
    result = find_matches([row(outcome="unknown", payer_account_hash=HASH, red_flags=["DATE_ODD"], risky=True)],
                          signals(payer_account_hash=HASH))
    assert result.matches == []


def test_name_alone_is_weak_and_never_changes_the_verdict():
    result = find_matches([row(payer_name_hash=HASH)], signals(payer_name_hash=HASH))
    assert not result.strong and len(result.weak) == 1
    assert decide(unverified(), result, "m_me").code == "UNVERIFIED"


def test_mixed_identifier_is_not_a_warning():
    result = find_matches([row(payer_phone_hash=HASH), row(check_id="p2", outcome="real", payer_phone_hash=HASH)],
                          signals(payer_phone_hash=HASH))
    assert not result.strong and len(result.mixed) == 1
    assert decide(unverified(), result, "m_me").code == "UNVERIFIED"


def test_screenshot_matches_within_a_few_bits_only():
    near = find_matches([row(screenshot_phash="phash:00000000000000ff")], signals(screenshot_phash="phash:000000000000000f"))
    far = find_matches([row(screenshot_phash="phash:00000000000000ff")], signals(screenshot_phash="phash:ffffffff000000ff"))
    assert near.strong and not far.strong


def test_bank_and_amount_alone_never_match():
    past = row(claimed_bank="GTBank", amount_kobo=4500000)
    assert find_matches([past], signals(claimed_bank="GTBank", amount_kobo=4500000)).matches == []


def test_a_check_never_matches_itself():
    assert find_matches([row(check_id="c1", payer_account_hash=HASH)], signals(payer_account_hash=HASH),
                        exclude_check_id="c1").matches == []


# Verdict agent

def test_network_makes_unverified_suspicious():
    decision = decide(unverified(), find_matches([row(payer_account_hash=HASH)], signals(payer_account_hash=HASH)), "m_me")
    assert decision.changed and decision.code == "SUSPICIOUS"
    assert any("another shop" in r for r in decision.reasons)


def test_confirmed_is_never_changed():
    decision = decide({"code": "CONFIRMED", "reasons": []},
                      find_matches([row(payer_account_hash=HASH)], signals(payer_account_hash=HASH)), "m_me")
    assert decision.code == "CONFIRMED" and not decision.changed


def test_not_found_and_suspicious_stay_but_gain_evidence():
    result = find_matches([row(claimed_reference="000123")], signals(claimed_reference="000123"))
    for code in ("NOT_FOUND", "SUSPICIOUS"):
        decision = decide({"code": code, "reasons": []}, result, "m_me")
        assert decision.code == code and decision.reasons


# Replay over the synthetic stream

def test_stream_decisions_use_only_the_past_and_never_confirm():
    decisions = asyncio.run(decide_all(load_events()))
    report = counts(decisions)
    assert report["payment_claims"] == 302
    assert report["changed_unverified_to_suspicious"] == 7
    assert report["confirmed_changed"] == 0 and report["network_made_confirmed"] == 0
    assert report["network_on"]["CONFIRMED"] == report["network_off"]["CONFIRMED"] == 164
    assert set(report["strong_evidence_by_field"]) <= {"payer_account_hash", "payer_phone_hash",
                                                       "claimed_reference", "screenshot_phash"}


def test_a_fake_report_after_the_claim_does_not_leak_backwards():
    first = claim(check_id="a", event_id="1", account=OTHER, at="2026-12-01T09:00:00+01:00")
    second = claim(check_id="b", event_id="2", account=OTHER, at="2026-12-01T10:00:00+01:00")
    later_fake = claim(check_id="a", event_id="3", kind="owner_outcome_update", outcome="fake",
                       account=OTHER, at="2026-12-01T11:00:00+01:00")
    decisions = asyncio.run(decide_all([first, second, later_fake]))
    assert [d["decision"].changed for d in decisions] == [False, False]


def test_phase4_code_never_reads_ground_truth():
    for name in ("match_replay.py", "shield/matcher.py", "shield/verdict.py", "shield/explain.py"):
        assert "ground_truth" not in Path(name).read_text(encoding="utf-8")


# Explainer (fake Bedrock)

class FakeBedrock:
    def __init__(self, text="Be careful: this payer was reported before.", tokens=(200, 40)):
        self.text, self.tokens, self.prompts = text, tokens, []

    def converse(self, **kwargs):
        self.prompts.append(kwargs["messages"][0]["content"][0]["text"])
        return {"output": {"message": {"content": [{"text": self.text}]}},
                "usage": {"inputTokens": self.tokens[0], "outputTokens": self.tokens[1]}}


def changed_decision():
    return decide(unverified(), find_matches([row(payer_account_hash=HASH)], signals(payer_account_hash=HASH)), "m_me")


def test_explainer_adds_the_advice_and_counts_spend(tmp_path):
    bedrock = FakeBedrock()
    explainer = Explainer(client=bedrock, budget=Budget(tmp_path / "spend.json"))
    out = explainer.explain(changed_decision())
    assert out["text"].endswith(ADVICE) and out["source"] == "amazon.nova-lite-v1:0"
    assert abs(explainer.budget.spent - (200 * 0.06 + 40 * 0.24) / 1_000_000) < 1e-12
    assert "hmac:" not in bedrock.prompts[0]
    assert abs(Budget(tmp_path / "spend.json").spent - explainer.budget.spent) < 1e-9  # saved between runs


def test_explainer_falls_back_when_the_model_overclaims(tmp_path):
    explainer = Explainer(client=FakeBedrock(text="This payment is confirmed and safe to release."),
                          budget=Budget(tmp_path / "spend.json"))
    out = explainer.explain(changed_decision())
    assert out["source"].startswith("template") and "confirmed" not in out["text"].lower()


def test_explainer_stops_at_the_spend_cap(tmp_path):
    spend = tmp_path / "spend.json"
    spend.write_text('{"usd": 4.5}', encoding="utf-8")
    bedrock = FakeBedrock()
    out = Explainer(client=bedrock, budget=Budget(spend)).explain(changed_decision())
    assert bedrock.prompts == [] and "spend cap" in out["source"]


def test_acceptable_rejects_dashes_and_hashes():
    assert not acceptable("Careful \u2014 reported before")
    assert not acceptable("payer " + HASH)
    assert acceptable("Be careful with this payment.")


def test_verdicts_saved_to_sqlite(tmp_path):
    decisions = asyncio.run(decide_all(load_events()))
    path = tmp_path / "shield.sqlite"
    assert save_verdicts(decisions, path) == 302
    con = sqlite3.connect(path)
    assert con.execute("SELECT count(*) FROM shield_verdicts WHERE changed = 1").fetchone()[0] == 7
    assert con.execute("SELECT count(*) FROM shield_verdicts WHERE code = 'CONFIRMED' "
                       "AND checker_code != 'CONFIRMED'").fetchone()[0] == 0
    con.close()
