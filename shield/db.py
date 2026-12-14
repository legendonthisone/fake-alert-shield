"""Postgres connection for Shield (AMP Postgres on Meko, or plain Postgres).

SSL rule (Ayobami, 10 Dec 2026): use full certificate checks when we can.
Meko's database certificate comes from its private "AMP Root CA", which no
public trust store knows, so for now SHIELD_DB_SSLMODE=require: the line is
encrypted but the certificate is not checked. Shield holds synthetic data
only. When Meko sends the PEM certificate instructions, save the file, set
SHIELD_DB_SSLMODE=verify-full and SHIELD_DB_CA=<path to the .pem>. No code
change needed.

Settings (.env): AMP_CLOUD_ADMIN_PASSWORD (already there), and optionally
SHIELD_DB_HOST, SHIELD_DB_PORT, SHIELD_DB_USER, SHIELD_DB_NAME,
SHIELD_DB_SSLMODE, SHIELD_DB_CA.
"""

import os
import ssl

from dotenv import load_dotenv

DEFAULTS = {
    "SHIELD_DB_HOST": "ep-c14ae6e0.db.mekodata.ai",
    "SHIELD_DB_PORT": "20026",
    "SHIELD_DB_USER": "admin",
    "SHIELD_DB_NAME": "postgres",
    "SHIELD_DB_SSLMODE": "require",
}


def setting(name: str) -> str:
    load_dotenv()
    return os.getenv(name) or DEFAULTS.get(name, "")


def ssl_context(mode: str | None = None, ca_file: str | None = None) -> ssl.SSLContext:
    """require: encrypted, no certificate check. verify-full: check against ca_file."""
    mode = (mode or setting("SHIELD_DB_SSLMODE")).lower()
    if mode == "verify-full":
        ca_file = ca_file or setting("SHIELD_DB_CA")
        if not ca_file:
            raise ValueError("SHIELD_DB_SSLMODE=verify-full needs SHIELD_DB_CA (path to Meko's .pem)")
        return ssl.create_default_context(cafile=ca_file)
    if mode == "require":
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context
    raise ValueError(f"Unsupported SHIELD_DB_SSLMODE {mode!r}: use require or verify-full (never plain text)")


def connect():
    """Open a pg8000 connection with the SSL mode above."""
    import pg8000.native  # imported here so tests need no database driver

    password = setting("AMP_CLOUD_ADMIN_PASSWORD")
    if not password:
        raise RuntimeError("No AMP_CLOUD_ADMIN_PASSWORD in .env")
    return pg8000.native.Connection(
        user=setting("SHIELD_DB_USER"), password=password, host=setting("SHIELD_DB_HOST"),
        port=int(setting("SHIELD_DB_PORT")), database=setting("SHIELD_DB_NAME"),
        ssl_context=ssl_context(), timeout=15)
