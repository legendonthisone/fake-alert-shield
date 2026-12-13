"""Synthetic event generator for Fake Alert Shield (Phase 1).

Makes a fixed, repeatable stream of about 1,000 events: 10 made-up shops,
14 days (1 to 14 Dec 2026, Lagos time), 4 planted scam campaigns, about 20
genuine look-alike customers, a few lone fakes and normal trade.

Every payment check carries the pattern network contract v1.0 shapes
(signals and verdict) exactly as a checker such as Ghost Credit would send
them. Payer details appear only as HMAC hashes; money is in kobo.

Two files come out:
  data/events.jsonl       the stream the Shield agents read
  data/ground_truth.json  the answers, for tests and the eval harness only.
                          The agents never read this file.

Run (inside the repo folder):
    python -m generator.generate_events
    python -m generator.generate_events --seed 7 --out data/other
"""

import argparse
import json
import random
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from generator.hashing import DEMO_HMAC_KEY, hash_account, hash_name, hash_phone

SEED = 20261212
TARGET_EVENTS = 1000
LAGOS = timezone(timedelta(hours=1))
START = datetime(2026, 12, 1, tzinfo=LAGOS)
DAYS = 14
SCHEMA_VERSION = "1.0"
STREAM_VERSION = "1.0"

SHOPS = [
    ("Glow Haven Spa", "spa"),
    ("Prime Print Hub", "printing"),
    ("Kemi Threads Boutique", "boutique"),
    ("Fonezone Gadgets", "phone_shop"),
    ("Mama Tee Kitchen", "food_vendor"),
    ("CarePlus Pharmacy", "pharmacy"),
    ("Crown and Curls Salon", "salon"),
    ("Volt Electronics", "electronics"),
    ("Golden Crust Bakery", "bakery"),
    ("FreshFold Laundry", "laundry"),
]

# Typical spend per category in naira (low, high).
SPEND = {
    "spa": (15000, 80000), "printing": (5000, 120000), "boutique": (12000, 150000),
    "phone_shop": (40000, 450000), "food_vendor": (2000, 25000), "pharmacy": (3000, 60000),
    "salon": (8000, 70000), "electronics": (30000, 600000), "bakery": (2500, 40000),
    "laundry": (3000, 30000),
}

BANKS = {  # claimed bank: SMS sender id the real bank uses
    "GTBank": "GTBank", "Access Bank": "AccessBank", "Zenith Bank": "ZENITHBANK",
    "First Bank": "FirstBank", "UBA": "UBA", "OPay": "OPay", "Moniepoint": "Moniepoint",
    "Kuda": "Kuda", "PalmPay": "PalmPay", "Wema Bank": "WEMA",
}

FIRST_NAMES = [
    "Adebayo", "Chinedu", "Ngozi", "Funmilayo", "Emeka", "Aisha", "Tunde", "Chiamaka",
    "Ibrahim", "Bisola", "Uche", "Halima", "Segun", "Amaka", "Yusuf", "Folake", "Obinna",
    "Zainab", "Kunle", "Ifeoma", "Musa", "Temitope", "Chukwudi", "Hauwa", "Damilola",
    "Ikenna", "Rukayat", "Femi", "Nneka", "Sadiq", "Toyin", "Ebuka", "Maryam", "Gbenga",
]
SURNAMES = [
    "Okafor", "Adeyemi", "Bello", "Eze", "Ogunleye", "Nwosu", "Abubakar", "Afolabi",
    "Okonkwo", "Balogun", "Ibekwe", "Lawal", "Ogundipe", "Chukwu", "Danjuma", "Oyelaran",
    "Nnamdi", "Salami", "Obi", "Adewale", "Umeh", "Akinola", "Garba", "Onyekachi",
]

REASONS = {
    "CONFIRMED": "Paystack shows a successful payment that matches this alert",
    "NOT_FOUND": "No Paystack payment matches this reference",
    "SUSPICIOUS": "The alert has red flags; do not release goods until the money shows in your account",
    "UNVERIFIED": "This payment could not be checked automatically; confirm it in your bank app",
}
FLAG_REASONS = {
    "BALANCE_LINE_MISSING": "The alert has no balance line, which real bank alerts include",
    "SENDER_ID_MISMATCH": "The sender is not the bank's usual SMS sender",
    "SCREENSHOT_EDIT_SIGNS": "The screenshot shows signs of editing",
    "PRESSURE_LANGUAGE": "The message pushes you to hurry",
    "TRANSFER_REQUEST_WORDING": "The message asks you to send money back",
    "SESSION_ID_DATE_MISMATCH": "The transaction reference does not match the alert date",
    "AMOUNT_FORMAT_ODD": "The amount is written in an unusual way",
    "DATE_ODD": "The alert date looks wrong",
}

# The 4 planted campaigns. shared = contract fields that stay the same in
# every hit (the trail Shield should learn to recognise).
CAMPAIGNS = [
    {
        "campaign_id": "camp_gtb_sms",
        "title": "Forged GTBank credit SMS with no balance line",
        "channel": "sms", "bank": "GTBank", "sender_id": "GTB-Alert",
        "red_flags": ["BALANCE_LINE_MISSING", "SENDER_ID_MISMATCH"],
        # Rules catch this one alone; the first owner ignores the warning.
        "verdicts": ["SUSPICIOUS"] * 5, "flag_from_hit": 0, "released": [0],
        "shared": ["payer_account_hash", "payer_name_hash"],
        "shops": 4, "extra_hits": 1, "naira": [45000, 45000, 38500, 52000, 45000],
        "first_day": 1, "hours_between": (14, 40),
    },
    {
        "campaign_id": "camp_opay_shot",
        "title": "Same edited OPay receipt screenshot reused across shops",
        "channel": "screenshot", "bank": "OPay", "sender_id": None,
        "red_flags": ["SCREENSHOT_EDIT_SIGNS"],
        # The edit is only spotted from hit 3; the first two shops lose goods.
        "verdicts": ["UNVERIFIED", "UNVERIFIED", "SUSPICIOUS", "SUSPICIOUS", "SUSPICIOUS"],
        "flag_from_hit": 2, "released": [0, 1],
        "shared": ["screenshot_phash", "payer_name_hash"],
        "shops": 5, "extra_hits": 0, "naira": [120000, 120000, 120000, 120000, 120000],
        "first_day": 3, "hours_between": (6, 30),
    },
    {
        "campaign_id": "camp_access_refund",
        "title": "Access Bank 'overpayment' trick: fake credit, then a refund request",
        "channel": "whatsapp_text", "bank": "Access Bank", "sender_id": None,
        "red_flags": ["PRESSURE_LANGUAGE"],
        # Pressure alone is not enough for the rules: every shop loses goods.
        "verdicts": ["UNVERIFIED"] * 4, "flag_from_hit": 0, "released": [0, 1, 2, 3],
        "shared": ["payer_phone_hash"],
        "shops": 3, "extra_hits": 1, "naira": [75000, 60000, 80000, 70000],
        "first_day": 5, "hours_between": (10, 36),
    },
    {
        "campaign_id": "camp_zenith_replay",
        "title": "One real Zenith Bank reference replayed at several shops",
        "channel": "sms", "bank": "Zenith Bank", "sender_id": "ZENITHBANK",
        "red_flags": [],  # looks clean: only shared memory can catch it
        "verdicts": ["UNVERIFIED"] * 4, "flag_from_hit": 0, "released": [0, 1, 2, 3],
        "shared": ["claimed_reference", "payer_account_hash", "payer_name_hash"],
        "shops": 4, "extra_hits": 0, "naira": [95000, 95000, 95000, 95000],
        "first_day": 8, "hours_between": (8, 28),
    },
]

LOOKALIKES = 20
LONE_FAKES = 8
MULTI_SHOP_REGULARS = 3


@dataclass
class Person:
    name: str
    phone: str
    account: str
    bank: str

    def hashes(self) -> dict:
        return {
            "payer_name_hash": hash_name(self.name),
            "payer_phone_hash": hash_phone(self.phone),
            "payer_account_hash": hash_account(self.account),
        }


@dataclass
class Shop:
    name: str
    category: str
    merchant_ref: str
    regulars: list = field(default_factory=list)


class Generator:
    def __init__(self, seed: int = SEED):
        self.rng = random.Random(seed)
        self.seed = seed
        self.events: list[dict] = []
        self.truth_checks: dict[str, dict] = {}
        self.people: list[Person] = []
        self.used_names: set[str] = set()
        self.shops = [Shop(name, cat, self._merchant_ref()) for name, cat in SHOPS]

    # --- small makers -------------------------------------------------------

    def _uuid(self) -> str:
        return str(uuid.UUID(int=self.rng.getrandbits(128), version=4))

    def _merchant_ref(self) -> str:
        return "m_" + "".join(self.rng.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(4))

    def _person(self, bank: str | None = None) -> Person:
        while True:
            name = f"{self.rng.choice(FIRST_NAMES)} {self.rng.choice(SURNAMES)}"
            if name not in self.used_names:
                break
        self.used_names.add(name)
        prefix = self.rng.choice(["0803", "0806", "0810", "0813", "0816", "0703", "0706", "0901", "0905", "0802", "0808"])
        person = Person(
            name=name,
            phone=prefix + "".join(str(self.rng.randint(0, 9)) for _ in range(7)),
            account="".join(str(self.rng.randint(0, 9)) for _ in range(10)),
            bank=bank or self.rng.choice(list(BANKS)),
        )
        self.people.append(person)
        return person

    def _phash(self) -> str:
        return f"phash:{self.rng.getrandbits(64):016x}"

    def _near_phash(self, base: str, max_bits: int = 3) -> str:
        value = int(base.removeprefix("phash:"), 16)
        for bit in self.rng.sample(range(64), self.rng.randint(0, max_bits)):
            value ^= 1 << bit
        return f"phash:{value:016x}"

    def _reference(self, when: datetime) -> str:
        return "0000" + when.strftime("%y%m%d%H%M") + "".join(str(self.rng.randint(0, 9)) for _ in range(4))

    def _amount(self, category: str) -> int:
        low, high = SPEND[category]
        return self.rng.randrange(low, high + 1, 500) * 100  # naira rounded to 500, in kobo

    def _when(self, day: int, hour_low: int = 8, hour_high: int = 20) -> datetime:
        minutes = self.rng.randint(hour_low * 60, hour_high * 60 - 1)
        return START + timedelta(days=day, minutes=minutes, seconds=self.rng.randint(0, 59))

    @staticmethod
    def _iso(when: datetime) -> str:
        return when.isoformat(timespec="seconds")

    # --- events -------------------------------------------------------------

    def _event(self, event_type: str, when: datetime, shop: Shop, check_id: str | None = None, **parts) -> dict:
        event = {
            "stream_version": STREAM_VERSION,
            "event_id": self._uuid(),
            "event_type": event_type,
            "occurred_at": self._iso(when),
            "merchant_ref": shop.merchant_ref,
            "merchant_category": shop.category,
            "check_id": check_id,
        }
        event.update(parts)
        self.events.append(event)
        return event

    def claim(self, shop: Shop, when: datetime, person: Person, *, label: str, is_fraud: bool,
              verdict_code: str, channel: str | None = None, amount_kobo: int | None = None,
              bank: str | None = None, sender_id: str | None = "auto", red_flags: list | None = None,
              reference: str | None = None, phash: str | None = None, overrides: dict | None = None,
              campaign_id: str | None = None) -> dict:
        """One payment check: signals and verdict in contract v1.0 shape."""
        check_id = self._uuid()
        channel = channel or self.rng.choice(["sms", "sms", "screenshot", "whatsapp_text"])
        bank = bank or person.bank
        if sender_id == "auto":
            sender_id = BANKS[bank] if channel == "sms" else None
        if channel == "screenshot" and phash is None:
            phash = self._phash()
        hashes = person.hashes()
        if channel == "screenshot":
            hashes["payer_account_hash"] = None  # receipts usually mask the account
            hashes["payer_phone_hash"] = None
        if channel == "sms":
            hashes["payer_phone_hash"] = None  # a bank SMS carries no payer phone
        signals = {
            "schema_version": SCHEMA_VERSION,
            "check_id": check_id,
            "checked_at": self._iso(when),
            "channel": channel,
            "amount_kobo": amount_kobo or self._amount(shop.category),
            "currency": "NGN",
            "claimed_bank": bank,
            "sender_id": sender_id,
            "claimed_reference": reference if reference is not None else (
                self._reference(when) if channel != "whatsapp_text" else None),
            **hashes,
            "screenshot_phash": phash if channel == "screenshot" else None,
            "red_flags": list(red_flags or []),
            "merchant_ref": shop.merchant_ref,
            "merchant_category": shop.category,
        }
        signals.update(overrides or {})
        reasons = [REASONS[verdict_code]] + [FLAG_REASONS[f] for f in signals["red_flags"]]
        verdict = {
            "code": verdict_code,
            "decided_by": "rules",
            "paystack_checked": verdict_code != "UNVERIFIED",
            "owner_outcome": "unknown",
            "reasons": reasons,
        }
        event = self._event("payment_claim", when, shop, check_id, signals=signals, verdict=verdict,
                            reported=verdict_code != "CONFIRMED")
        self.truth_checks[check_id] = {
            "label": label, "is_fraud": is_fraud, "campaign_id": campaign_id,
            "merchant_ref": shop.merchant_ref, "payer_name": person.name,
        }
        return event

    def outcome(self, claim_event: dict, when: datetime, outcome: str) -> None:
        """Owner answers later: a repeat report for the same check_id (contract rule 5)."""
        shop = self._shop(claim_event["merchant_ref"])
        verdict = dict(claim_event["verdict"], owner_outcome=outcome)
        self._event("owner_outcome_update", when, shop, claim_event["check_id"],
                    signals=claim_event["signals"], verdict=verdict, reported=True)

    def credit(self, claim_event: dict, when: datetime) -> None:
        shop = self._shop(claim_event["merchant_ref"])
        self._event("bank_credit_posted", when, shop, claim_event["check_id"],
                    details={"amount_kobo": claim_event["signals"]["amount_kobo"]})

    def release(self, claim_event: dict, when: datetime, before_credit: bool) -> None:
        shop = self._shop(claim_event["merchant_ref"])
        self._event("goods_released", when, shop, claim_event["check_id"],
                    details={"amount_kobo": claim_event["signals"]["amount_kobo"],
                             "released_before_credit": before_credit})

    def refund_request(self, claim_event: dict, when: datetime, person: Person, amount_kobo: int, reason: str) -> None:
        shop = self._shop(claim_event["merchant_ref"])
        self._event("refund_request", when, shop, claim_event["check_id"],
                    details={"amount_kobo": amount_kobo, "reason_code": reason,
                             "payer_phone_hash": hash_phone(person.phone),
                             "payer_account_hash": hash_account(person.account)})

    def contact(self, shop: Shop, when: datetime, person: Person) -> None:
        self._event("new_customer_contact", when, shop, None,
                    details={"channel": self.rng.choice(["whatsapp", "call", "walk_in", "instagram_dm"]),
                             "payer_name_hash": hash_name(person.name),
                             "payer_phone_hash": hash_phone(person.phone)})

    def _shop(self, merchant_ref: str) -> Shop:
        return next(s for s in self.shops if s.merchant_ref == merchant_ref)

    def _later(self, when: datetime, low_min: int, high_min: int) -> datetime:
        return when + timedelta(minutes=self.rng.randint(low_min, high_min))

    # --- story pieces -------------------------------------------------------

    def plant_campaigns(self) -> list[dict]:
        planted = []
        for spec in CAMPAIGNS:
            scammer = self._person(bank=spec["bank"])
            shops = self.rng.sample(self.shops, spec["shops"])
            visits = shops + self.rng.sample(shops, spec["extra_hits"])
            base_phash = self._phash() if spec["channel"] == "screenshot" else None
            replay_ref = self._reference(START + timedelta(days=spec["first_day"] - 3)) \
                if "claimed_reference" in spec["shared"] else None
            when = self._when(spec["first_day"], 9, 18)
            check_ids, shop_refs = [], []
            for hit, shop in enumerate(visits):
                if hit:
                    when += timedelta(hours=self.rng.randint(*spec["hours_between"]))
                    if when.hour >= 20:  # shops are closed: move to the next morning
                        when = (when + timedelta(days=1)).replace(hour=self.rng.randint(9, 11))
                    elif when.hour < 8:
                        when = when.replace(hour=self.rng.randint(9, 11))
                # What the checker's rules say with the network OFF (the baseline).
                code = spec["verdicts"][hit]
                flags = spec["red_flags"] if hit >= spec["flag_from_hit"] else []
                person = scammer
                if spec["campaign_id"] == "camp_access_refund":
                    # Same phone, different name each time (aliases).
                    alias = self._person(bank=spec["bank"])
                    alias.phone = scammer.phone
                    person = alias
                claim = self.claim(
                    shop, when, person, label="campaign", is_fraud=True, campaign_id=spec["campaign_id"],
                    verdict_code=code, channel=spec["channel"], bank=spec["bank"],
                    sender_id=spec["sender_id"] if spec["channel"] == "sms" else None,
                    red_flags=flags, amount_kobo=spec["naira"][hit] * 100,
                    reference=replay_ref if replay_ref else None,
                    phash=self._near_phash(base_phash) if base_phash else None)
                check_ids.append(claim["check_id"])
                shop_refs.append(shop.merchant_ref)
                # Owners who released goods find out within hours (before the next
                # hit, so a shared memory could have warned the next shop).
                if hit in spec["released"]:
                    self.release(claim, self._later(when, 5, 40), before_credit=True)
                    if spec["campaign_id"] == "camp_access_refund":
                        self.refund_request(claim, self._later(when, 45, 120), person,
                                            amount_kobo=self.rng.choice([15000, 20000, 25000]) * 100,
                                            reason="claims_overpayment")
                    self.outcome(claim, self._later(when, 150, 330), "fake")
                elif self.rng.random() < 0.6:
                    self.outcome(claim, self._later(when, 30, 600), "fake")
            planted.append({
                "campaign_id": spec["campaign_id"], "title": spec["title"],
                "channel": spec["channel"], "claimed_bank": spec["bank"],
                "shared_fields": spec["shared"], "base_phash": base_phash,
                "replayed_reference": replay_ref,
                "check_ids": check_ids, "merchant_refs": shop_refs,
                "shops_hit": len(set(shop_refs)),
                "scammer": {"name": scammer.name, "phone": scammer.phone, "account": scammer.account},
            })
        return planted

    def plant_lookalikes(self, planted: list[dict]) -> None:
        """Genuine customers who pay with the same bank and amount as a campaign hit."""
        campaign_claims = [e for e in self.events if e["event_type"] == "payment_claim"
                           and self.truth_checks[e["check_id"]]["label"] == "campaign"]
        for n in range(LOOKALIKES):
            twin = campaign_claims[n % len(campaign_claims)]["signals"]
            person = self._person(bank=twin["claimed_bank"])
            shop = self.rng.choice(self.shops)
            when = self._when(self.rng.randint(0, DAYS - 1))
            flags = ["AMOUNT_FORMAT_ODD"] if n % 5 == 0 else []
            claim = self.claim(shop, when, person, label="lookalike", is_fraud=False,
                               verdict_code="SUSPICIOUS" if flags else "UNVERIFIED",
                               channel=twin["channel"], bank=twin["claimed_bank"],
                               amount_kobo=twin["amount_kobo"], red_flags=flags)
            self.credit(claim, self._later(when, 1, 25))
            self.release(claim, self._later(when, 26, 60), before_credit=False)
            if n % 4 != 3:
                self.outcome(claim, self._later(when, 61, 400), "real")

    def plant_lone_fakes(self) -> None:
        """One-off fakes at a single shop: real fraud, but not a pattern."""
        flags_pool = ["BALANCE_LINE_MISSING", "SCREENSHOT_EDIT_SIGNS", "DATE_ODD", "SENDER_ID_MISMATCH"]
        for _ in range(LONE_FAKES):
            person = self._person()
            shop = self.rng.choice(self.shops)
            when = self._when(self.rng.randint(0, DAYS - 1))
            claim = self.claim(shop, when, person, label="lone_fake", is_fraud=True,
                               verdict_code=self.rng.choice(["NOT_FOUND", "SUSPICIOUS"]),
                               red_flags=[self.rng.choice(flags_pool)])
            self.outcome(claim, self._later(when, 20, 300), "fake")

    def plant_multi_shop_regulars(self) -> None:
        """Honest customers who buy at 2 or 3 shops: same payer hashes, all real."""
        for _ in range(MULTI_SHOP_REGULARS):
            person = self._person()
            for shop in self.rng.sample(self.shops, self.rng.randint(2, 3)):
                when = self._when(self.rng.randint(0, DAYS - 1))
                claim = self.claim(shop, when, person, label="genuine", is_fraud=False,
                                   verdict_code="UNVERIFIED", channel="sms")
                self.credit(claim, self._later(when, 1, 20))
                self.release(claim, self._later(when, 21, 50), before_credit=False)
                self.outcome(claim, self._later(when, 51, 300), "real")

    def background_check(self) -> None:
        """Normal trade: mostly confirmed payments, some unverified but real."""
        shop = self.rng.choice(self.shops)
        if not shop.regulars or self.rng.random() < 0.35:
            shop.regulars.append(self._person())
        person = self.rng.choice(shop.regulars)
        when = self._when(self.rng.randint(0, DAYS - 1))
        roll = self.rng.random()
        if roll < 0.68:
            code, flags = "CONFIRMED", []
        elif roll < 0.93:
            code, flags = "UNVERIFIED", []
        else:
            code, flags = "SUSPICIOUS", [self.rng.choice(["AMOUNT_FORMAT_ODD", "DATE_ODD"])]
        claim = self.claim(shop, when, person, label="genuine", is_fraud=False, verdict_code=code, red_flags=flags)
        self.credit(claim, self._later(when, 0, 15))
        if self.rng.random() < 0.8:
            self.release(claim, self._later(when, 16, 45), before_credit=False)
        if code != "CONFIRMED" and self.rng.random() < 0.7:
            self.outcome(claim, self._later(when, 46, 400), "real")
        if self.rng.random() < 0.04:
            self.refund_request(claim, self._later(when, 600, 2000), person,
                                amount_kobo=claim["signals"]["amount_kobo"], reason="order_cancelled")

    def run(self) -> tuple[list[dict], dict]:
        planted = self.plant_campaigns()
        self.plant_lookalikes(planted)
        self.plant_lone_fakes()
        self.plant_multi_shop_regulars()
        while len(self.events) < TARGET_EVENTS - 30:
            if self.rng.random() < 0.12:
                shop = self.rng.choice(self.shops)
                self.contact(shop, self._when(self.rng.randint(0, DAYS - 1)), self._person())
            else:
                self.background_check()
        while len(self.events) < TARGET_EVENTS:
            shop = self.rng.choice(self.shops)
            self.contact(shop, self._when(self.rng.randint(0, DAYS - 1)), self._person())
        self.events.sort(key=lambda e: (e["occurred_at"], e["event_id"]))
        truth = {
            "note": "Ground truth for tests and the eval harness only. Shield agents never read this file.",
            "seed": self.seed,
            "demo_hmac_key": DEMO_HMAC_KEY,
            "window": {"start": self._iso(START), "days": DAYS},
            "shops": [{"merchant_ref": s.merchant_ref, "name": s.name, "category": s.category} for s in self.shops],
            "campaigns": planted,
            "checks": self.truth_checks,
            "people": [{"name": p.name, "phone": p.phone, "account": p.account} for p in self.people],
            "counts": dict(Counter(e["event_type"] for e in self.events)),
        }
        return self.events, truth


def generate(seed: int = SEED) -> tuple[list[dict], dict]:
    return Generator(seed).run()


def write(events: list[dict], truth: dict, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "events.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for event in events:
            handle.write(json.dumps(event, sort_keys=True, ensure_ascii=False) + "\n")
    (out_dir / "ground_truth.json").write_text(
        json.dumps(truth, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Make the synthetic Fake Alert Shield event stream.")
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--out", type=Path, default=Path("data"))
    args = parser.parse_args()
    events, truth = generate(args.seed)
    write(events, truth, args.out)
    labels = Counter(t["label"] for t in truth["checks"].values())
    print(f"Wrote {len(events)} events to {args.out / 'events.jsonl'}")
    print(f"Event types: {dict(sorted(truth['counts'].items()))}")
    print(f"Checks by label: {dict(sorted(labels.items()))}")
    for camp in truth["campaigns"]:
        print(f"  {camp['campaign_id']}: {len(camp['check_ids'])} hits at {camp['shops_hit']} shops")


if __name__ == "__main__":
    main()
