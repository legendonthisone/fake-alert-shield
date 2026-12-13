"""Normalise and hash payer details the way pattern network contract v1.0 says.

Contract rule 3: normalise before hashing.
- name: uppercase, trimmed, single spaces, no punctuation
- phone: E.164, so a leading 0 becomes +234
- account: digits only, 10-digit NUBAN

Contract rule 2: only HMAC-SHA256 hashes leave the shop, made with one
network-wide key. The key below is a PUBLIC demo key for synthetic data
only. The real service reads its key from the environment.
"""

import hashlib
import hmac
import re

DEMO_HMAC_KEY = "shield-demo-network-key-v1-synthetic-data-only"

_PHONE_SPACING = re.compile(r"[ \-()]")
_NIGERIAN_PHONE = re.compile(r"(?:\+234|234|0)([0-9]{10})", re.ASCII)
_ACCOUNT_SPACING = re.compile(r"[ \-]")
_NUBAN = re.compile(r"[0-9]{10}", re.ASCII)


def normalise_name(raw: str | None) -> str | None:
    if raw is None:
        return None
    letters = "".join(ch for ch in raw.upper() if ch.isalnum() or ch.isspace())
    return " ".join(letters.split()) or None


def normalise_phone(raw: str | None) -> str | None:
    if raw is None:
        return None
    match = _NIGERIAN_PHONE.fullmatch(_PHONE_SPACING.sub("", raw))
    return f"+234{match.group(1)}" if match else None


def normalise_account(raw: str | None) -> str | None:
    if raw is None:
        return None
    digits = _ACCOUNT_SPACING.sub("", raw)
    return digits if _NUBAN.fullmatch(digits) else None


def hmac_hash(value: str | None, key: str = DEMO_HMAC_KEY) -> str | None:
    if value is None or not key:
        return None
    return "hmac:" + hmac.new(key.encode(), value.encode(), hashlib.sha256).hexdigest()


def hash_name(raw: str | None, key: str = DEMO_HMAC_KEY) -> str | None:
    return hmac_hash(normalise_name(raw), key)


def hash_phone(raw: str | None, key: str = DEMO_HMAC_KEY) -> str | None:
    return hmac_hash(normalise_phone(raw), key)


def hash_account(raw: str | None, key: str = DEMO_HMAC_KEY) -> str | None:
    return hmac_hash(normalise_account(raw), key)


def hamming(phash_a: str, phash_b: str) -> int:
    """Bits that differ between two 'phash:<16 hex>' values."""
    a = int(phash_a.removeprefix("phash:"), 16)
    b = int(phash_b.removeprefix("phash:"), 16)
    return (a ^ b).bit_count()
