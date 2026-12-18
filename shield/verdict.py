"""Verdict agent: turn the checker's verdict plus Shield's matches into the answer.

Rule 1 of knowledge/shield-risk-rules.md: rules decide, the network only makes a
verdict stricter.
- CONFIRMED (the payment provider saw the money) is never changed.
- UNVERIFIED becomes SUSPICIOUS when there is STRONG evidence: an exact account,
  phone or reference match, or a near-identical screenshot, in a past payment
  that a shop owner called fake (Gate 1), with no owner calling it real.
- SUSPICIOUS and NOT_FOUND stay as they are; the network evidence is added.
- A name-only or mixed match never changes the verdict; it is only noted.
- The network can never produce CONFIRMED.

Code makes every decision here. Nova Lite (shield/explain.py) only rewords the
reasons for the shop, and the fixed advice line is always added by code.
"""

from dataclasses import dataclass, field

from shield.matcher import MatchResult

ADVICE = "Confirm the money in your bank app before releasing goods."
FIELD_WORDS = {
    "payer_account_hash": "the same paying account",
    "payer_phone_hash": "the same phone number",
    "claimed_reference": "the same transaction reference",
    "screenshot_phash": "a near-identical receipt screenshot",
    "payer_name_hash": "the same payer name",
}
RULE = "Rule 1 and Gate 1 of the Shield risk rules: a match only makes a verdict stricter, and only past payments an owner called fake count."


@dataclass
class Decision:
    checker_code: str
    code: str
    changed: bool
    reasons: list = field(default_factory=list)
    evidence: list = field(default_factory=list)
    advice: str = ADVICE


def decide(checker_verdict: dict, result: MatchResult, merchant_ref: str) -> Decision:
    code = checker_verdict["code"]
    reasons = list(checker_verdict.get("reasons") or [])
    evidence = result.summary()
    if code == "CONFIRMED":
        return Decision(code, code, False, reasons, evidence)

    strong = result.strong
    for match in strong:
        where = "at another shop" if any(s != merchant_ref for s in match.shops) else "at this shop"
        count = len(match.fake_checks)
        reasons.append(f"Shield: {FIELD_WORDS[match.field]} was used in {count} payment"
                       f"{'s' if count > 1 else ''} an owner reported as fake ({where})")
    for match in result.weak:
        reasons.append(f"Shield note: {FIELD_WORDS[match.field]} appears in a payment reported as fake "
                       "(weak on its own, names repeat)")
    for match in result.mixed:
        reasons.append(f"Shield note: {FIELD_WORDS[match.field]} appears in both fake and genuine payments, "
                       "so it is not used as a warning")

    new_code = "SUSPICIOUS" if (strong and code == "UNVERIFIED") else code
    return Decision(code, new_code, new_code != code, reasons, evidence)
