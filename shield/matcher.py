"""Pattern matcher: has this payer's trail been seen in a payment a shop called fake?

Answers from the local check table only (milliseconds, no Meko call), so the
lookup stays inside its 1.5 s budget. Rules from knowledge/shield-risk-rules.md:

- Rule 2: an exact match on a hashed account, phone or claimed reference, or a
  screenshot within a few bits (Hamming distance), is STRONG evidence. A name
  alone is WEAK (names repeat). A bank plus an amount is never a match.
- Rule 4, Gate 1: a past check only counts against a payer once its shop
  owner said the payment was fake. Red flags alone, or one shop's suspicion,
  never brand a customer.
- Rule 6: if the same identifier also appears in a payment an owner called
  real, the match is marked "mixed" and does not make the verdict stricter.

Only checks seen BEFORE this one are searched, so a replay never uses the future.
"""

from dataclasses import dataclass, field

from generator.hashing import hamming

STRONG_FIELDS = ("payer_account_hash", "payer_phone_hash", "claimed_reference")
WEAK_FIELDS = ("payer_name_hash",)
PHASH_MAX_BITS = 6


@dataclass
class Match:
    field: str                 # which identifier matched
    strength: str              # "strong" or "weak"
    fake_checks: list = field(default_factory=list)   # past checks an owner called fake
    real_checks: list = field(default_factory=list)   # past checks an owner called real
    shops: set = field(default_factory=set)            # merchant refs of the fake checks

    @property
    def mixed(self) -> bool:
        return bool(self.real_checks)

    def summary(self) -> dict:
        return {"field": self.field, "strength": self.strength, "fake_checks": len(self.fake_checks),
                "real_checks": len(self.real_checks), "shops": len(self.shops), "mixed": self.mixed}


@dataclass
class MatchResult:
    matches: list = field(default_factory=list)

    @property
    def strong(self) -> list:
        return [m for m in self.matches if m.strength == "strong" and m.fake_checks and not m.mixed]

    @property
    def weak(self) -> list:
        return [m for m in self.matches if m.strength == "weak" and m.fake_checks]

    @property
    def mixed(self) -> list:
        return [m for m in self.matches if m.mixed and m.fake_checks]

    def other_shop(self, merchant_ref: str) -> bool:
        return any(s != merchant_ref for m in self.strong for s in m.shops)

    def summary(self) -> list:
        return [m.summary() for m in self.matches if m.fake_checks]


def _same(field_name: str, mine, theirs) -> bool:
    if mine is None or theirs is None:
        return False
    if field_name == "screenshot_phash":
        return hamming(mine, theirs) <= PHASH_MAX_BITS
    return mine == theirs


def find_matches(checks, signals: dict, exclude_check_id: str | None = None) -> MatchResult:
    """Search past check rows (an iterable of CheckRow) for this payment's identifiers."""
    found: dict[str, Match] = {}
    fields = [(f, "strong") for f in STRONG_FIELDS] + [("screenshot_phash", "strong")] + \
             [(f, "weak") for f in WEAK_FIELDS]
    for row in checks:
        if row.check_id == exclude_check_id or row.owner_outcome not in ("fake", "real"):
            continue
        for name, strength in fields:
            if _same(name, signals.get(name), getattr(row, name)):
                match = found.setdefault(name, Match(field=name, strength=strength))
                if row.owner_outcome == "fake":
                    match.fake_checks.append(row.check_id)
                    match.shops.add(row.merchant_ref)
                else:
                    match.real_checks.append(row.check_id)
    return MatchResult(matches=list(found.values()))
