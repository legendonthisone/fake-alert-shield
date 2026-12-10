"""Day 0 follow-up: which SSL setting works for the shield-events database?

Tries, in this order, and stops at the first one that connects:
1. Full verification with the system trust store (on Windows, Python's
   default context loads the Windows certificate store).
2. Full verification with the certifi CA bundle.
3. Encryption without certificate verification (like sslmode=require).
It also records who issued the server's certificate (useful for Meko).
Read-only: it runs "select 1" and nothing else. Results go to
day0_output/day0_ssl.json. No password or key is printed or saved.

Run (PowerShell, inside the repo folder):
    python day0_ssl_check.py
"""

import json
import os
import socket
import ssl
import sys
import time
from pathlib import Path

import certifi
import pg8000.dbapi
from cryptography import x509
from dotenv import load_dotenv

from day0_checks import root_cause

load_dotenv()

PG_HOST, PG_PORT, PG_USER = "ep-c14ae6e0.db.mekodata.ai", 20026, "admin"
PG_PASSWORD = os.getenv("AMP_CLOUD_ADMIN_PASSWORD", "").strip()
OUT_FILE = Path("day0_output") / "day0_ssl.json"


def unverified_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def certifi_context() -> ssl.SSLContext:
    return ssl.create_default_context(cafile=certifi.where())


def server_certificate() -> dict:
    """Postgres starts SSL with an SSLRequest message, then a normal TLS handshake."""
    with socket.create_connection((PG_HOST, PG_PORT), timeout=15) as raw:
        raw.sendall((8).to_bytes(4, "big") + (80877103).to_bytes(4, "big"))
        if raw.recv(1) != b"S":
            return {"error": "server refused SSL"}
        with unverified_context().wrap_socket(raw, server_hostname=PG_HOST) as tls:
            der = tls.getpeercert(binary_form=True)
            chain = getattr(tls, "get_unverified_chain", lambda: None)()
    cert = x509.load_der_x509_certificate(der)
    names = []
    try:
        names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName)
    except x509.ExtensionNotFound:
        pass
    return {"subject": cert.subject.rfc4514_string(), "issuer": cert.issuer.rfc4514_string(),
            "dns_names": names, "valid_until": cert.not_valid_after_utc.isoformat(),
            "chain_length_sent_by_server": len(chain) if chain else None}


def try_connect(label: str, ctx: ssl.SSLContext) -> bool:
    start = time.perf_counter()
    try:
        conn = pg8000.dbapi.connect(user=PG_USER, password=PG_PASSWORD, host=PG_HOST,
                                    port=PG_PORT, database="postgres", ssl_context=ctx, timeout=20)
        cur = conn.cursor()
        cur.execute("select 1")
        cur.fetchone()
        conn.close()
        ms = round((time.perf_counter() - start) * 1000)
        results.append({"mode": label, "ok": True, "ms": ms})
        print(f"  {label}: CONNECTED ({ms} ms)")
        return True
    except Exception as error:
        results.append({"mode": label, "ok": False, "error": root_cause(error)[:300]})
        print(f"  {label}: failed: {root_cause(error)[:110]}")
        return False


results: list[dict] = []


def main() -> int:
    if not PG_PASSWORD:
        print("AMP_CLOUD_ADMIN_PASSWORD missing from .env.")
        return 1
    print("1. Server certificate")
    try:
        info = server_certificate()
        results.append({"certificate": info})
        print(f"  issuer: {info.get('issuer')}")
        print(f"  names: {info.get('dns_names')}, chain sent: {info.get('chain_length_sent_by_server')}")
    except Exception as error:
        results.append({"certificate_error": root_cause(error)[:300]})
        print(f"  could not read it: {root_cause(error)[:110]}")

    print("2. Connection tests")
    for label, ctx in (("verify-full, system store", ssl.create_default_context()),
                       ("verify-full, certifi bundle", certifi_context()),
                       ("require (encrypted, not verified)", unverified_context())):
        if try_connect(label, ctx):
            break

    OUT_FILE.parent.mkdir(exist_ok=True)
    OUT_FILE.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nSaved to {OUT_FILE}. Tell the Contextcon Agent: ssl done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
