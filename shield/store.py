"""Where Shield keeps every event and one summary row per payment check.

Two tables in the AMP Postgres database (signals datapack):
- shield_events: every raw event, exactly as it arrived (the audit trail)
- shield_checks: one row per check_id; a repeat report for the same check
  updates this row instead of making a new one (contract rule 5)

Why the indexes: the lookup endpoint (Phase 5) must answer in under
1.5 s, so it searches Postgres by hash, never Meko. Every hash and the
claimed reference get an index so those searches stay fast.

Speed note: one query from Lagos to the database takes about 0.3 s, so
1,000 events written one by one would take over 10 minutes. PgStore keeps
the work in memory and writes in batches of 100 rows instead.
"""

import json
from dataclasses import asdict, dataclass, field

SCHEMA_SQL = [
    """CREATE TABLE IF NOT EXISTS shield_events (
        event_id          TEXT PRIMARY KEY,
        check_id          TEXT,
        event_type        TEXT NOT NULL,
        merchant_ref      TEXT NOT NULL,
        merchant_category TEXT NOT NULL,
        occurred_at       TIMESTAMPTZ NOT NULL,
        payload           JSONB NOT NULL,
        stored_at         TIMESTAMPTZ NOT NULL DEFAULT now())""",
    "CREATE INDEX IF NOT EXISTS shield_events_check_idx ON shield_events (check_id)",
    "CREATE INDEX IF NOT EXISTS shield_events_type_idx ON shield_events (event_type)",
    """CREATE TABLE IF NOT EXISTS shield_checks (
        check_id             TEXT PRIMARY KEY,
        merchant_ref         TEXT NOT NULL,
        merchant_category    TEXT NOT NULL,
        channel              TEXT,
        amount_kobo          BIGINT,
        claimed_bank         TEXT,
        claimed_reference    TEXT,
        payer_account_hash   TEXT,
        payer_phone_hash     TEXT,
        payer_name_hash      TEXT,
        screenshot_phash     TEXT,
        red_flags            JSONB NOT NULL DEFAULT '[]',
        verdict_code         TEXT,
        owner_outcome        TEXT NOT NULL DEFAULT 'unknown',
        report_count         INTEGER NOT NULL DEFAULT 0,
        refund_requested     BOOLEAN NOT NULL DEFAULT FALSE,
        risky                BOOLEAN NOT NULL DEFAULT FALSE,
        memory_count         INTEGER NOT NULL DEFAULT 0,
        meko_conversation_id TEXT,
        first_seen           TIMESTAMPTZ NOT NULL,
        last_updated         TIMESTAMPTZ NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS shield_checks_account_idx ON shield_checks (payer_account_hash)",
    "CREATE INDEX IF NOT EXISTS shield_checks_phone_idx ON shield_checks (payer_phone_hash)",
    "CREATE INDEX IF NOT EXISTS shield_checks_name_idx ON shield_checks (payer_name_hash)",
    "CREATE INDEX IF NOT EXISTS shield_checks_reference_idx ON shield_checks (claimed_reference)",
    "CREATE INDEX IF NOT EXISTS shield_checks_phash_idx ON shield_checks (screenshot_phash)",
]

CHECK_COLUMNS = (
    "check_id", "merchant_ref", "merchant_category", "channel", "amount_kobo", "claimed_bank",
    "claimed_reference", "payer_account_hash", "payer_phone_hash", "payer_name_hash",
    "screenshot_phash", "red_flags", "verdict_code", "owner_outcome", "report_count",
    "refund_requested", "risky", "memory_count", "meko_conversation_id", "first_seen",
    "last_updated",
)
BATCH = 100


@dataclass
class CheckRow:
    check_id: str
    merchant_ref: str
    merchant_category: str
    first_seen: str
    last_updated: str
    channel: str | None = None
    amount_kobo: int | None = None
    claimed_bank: str | None = None
    claimed_reference: str | None = None
    payer_account_hash: str | None = None
    payer_phone_hash: str | None = None
    payer_name_hash: str | None = None
    screenshot_phash: str | None = None
    red_flags: list = field(default_factory=list)
    verdict_code: str | None = None
    owner_outcome: str = "unknown"
    report_count: int = 0
    refund_requested: bool = False
    risky: bool = False
    memory_count: int = 0
    meko_conversation_id: str | None = None


class MemoryStore:
    """Keeps everything in Python dicts. Used by the tests and by --dry-run."""

    def __init__(self):
        self.events: dict[str, dict] = {}
        self.checks: dict[str, CheckRow] = {}
        self._new_events: list[dict] = []
        self._dirty: set[str] = set()

    def has_event(self, event_id: str) -> bool:
        return event_id in self.events

    def add_event(self, event: dict) -> None:
        self.events[event["event_id"]] = event
        self._new_events.append(event)

    def get_check(self, check_id: str) -> CheckRow | None:
        return self.checks.get(check_id)

    def put_check(self, row: CheckRow) -> None:
        self.checks[row.check_id] = row
        self._dirty.add(row.check_id)

    def flush(self) -> dict:
        written = {"events": len(self._new_events), "checks": len(self._dirty)}
        self._new_events, self._dirty = [], set()
        return written


class PgStore(MemoryStore):
    """MemoryStore that loads from and writes to the AMP Postgres database."""

    def __init__(self, connection):
        super().__init__()
        self.con = connection

    def ensure_schema(self) -> None:
        for statement in SCHEMA_SQL:
            self.con.run(statement)

    def load(self) -> dict:
        """Read what is already stored, so a rerun skips old events and never writes a memory twice."""
        for (event_id,) in self.con.run("SELECT event_id FROM shield_events"):
            self.events[event_id] = {"event_id": event_id}
        rows = self.con.run(f"SELECT {', '.join(CHECK_COLUMNS)} FROM shield_checks")
        for values in rows:
            data = dict(zip(CHECK_COLUMNS, values))
            flags = data["red_flags"]
            data["red_flags"] = json.loads(flags) if isinstance(flags, str) else list(flags or [])
            data["first_seen"] = str(data["first_seen"])
            data["last_updated"] = str(data["last_updated"])
            self.checks[data["check_id"]] = CheckRow(**data)
        return {"events": len(self.events), "checks": len(self.checks)}

    def flush(self) -> dict:
        events, dirty = self._new_events, [self.checks[c] for c in sorted(self._dirty)]
        for start in range(0, len(events), BATCH):
            self._write_events(events[start:start + BATCH])
        for start in range(0, len(dirty), BATCH):
            self._write_checks(dirty[start:start + BATCH])
        return super().flush()

    def _write_events(self, batch: list[dict]) -> None:
        params, rows = {}, []
        for i, event in enumerate(batch):
            params.update({f"id{i}": event["event_id"], f"ck{i}": event.get("check_id"),
                           f"ty{i}": event["event_type"], f"mr{i}": event["merchant_ref"],
                           f"mc{i}": event["merchant_category"], f"at{i}": event["occurred_at"],
                           f"pl{i}": json.dumps(event, sort_keys=True)})
            rows.append(f"(:id{i}, :ck{i}, :ty{i}, :mr{i}, :mc{i}, CAST(:at{i} AS TIMESTAMPTZ), "
                        f"CAST(:pl{i} AS JSONB))")
        self.con.run("INSERT INTO shield_events (event_id, check_id, event_type, merchant_ref, "
                     "merchant_category, occurred_at, payload) VALUES " + ", ".join(rows) +
                     " ON CONFLICT (event_id) DO NOTHING", **params)

    def _write_checks(self, batch: list[CheckRow]) -> None:
        params, rows = {}, []
        casts = {"red_flags": "JSONB", "first_seen": "TIMESTAMPTZ", "last_updated": "TIMESTAMPTZ"}
        for i, row in enumerate(batch):
            data = asdict(row)
            data["red_flags"] = json.dumps(data["red_flags"])
            cells = []
            for n, column in enumerate(CHECK_COLUMNS):
                key = f"c{i}_{n}"
                params[key] = data[column]
                cells.append(f"CAST(:{key} AS {casts[column]})" if column in casts else f":{key}")
            rows.append("(" + ", ".join(cells) + ")")
        updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in CHECK_COLUMNS if c != "check_id")
        self.con.run(f"INSERT INTO shield_checks ({', '.join(CHECK_COLUMNS)}) VALUES " +
                     ", ".join(rows) + f" ON CONFLICT (check_id) DO UPDATE SET {updates}", **params)

    def counts(self) -> dict:
        (events,), = self.con.run("SELECT count(*) FROM shield_events")
        (checks,), = self.con.run("SELECT count(*) FROM shield_checks")
        (risky,), = self.con.run("SELECT count(*) FROM shield_checks WHERE risky")
        return {"events": events, "checks": checks, "risky_checks": risky}


SQLITE_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS shield_events (
        event_id          TEXT PRIMARY KEY,
        check_id          TEXT,
        event_type        TEXT NOT NULL,
        merchant_ref      TEXT NOT NULL,
        merchant_category TEXT NOT NULL,
        occurred_at       TEXT NOT NULL,
        payload           TEXT NOT NULL,
        stored_at         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')))""",
    "CREATE INDEX IF NOT EXISTS shield_events_check_idx ON shield_events (check_id)",
    "CREATE INDEX IF NOT EXISTS shield_events_type_idx ON shield_events (event_type)",
    """CREATE TABLE IF NOT EXISTS shield_checks (
        check_id             TEXT PRIMARY KEY,
        merchant_ref         TEXT NOT NULL,
        merchant_category    TEXT NOT NULL,
        channel              TEXT,
        amount_kobo          INTEGER,
        claimed_bank         TEXT,
        claimed_reference    TEXT,
        payer_account_hash   TEXT,
        payer_phone_hash     TEXT,
        payer_name_hash      TEXT,
        screenshot_phash     TEXT,
        red_flags            TEXT NOT NULL DEFAULT '[]',
        verdict_code         TEXT,
        owner_outcome        TEXT NOT NULL DEFAULT 'unknown',
        report_count         INTEGER NOT NULL DEFAULT 0,
        refund_requested     INTEGER NOT NULL DEFAULT 0,
        risky                INTEGER NOT NULL DEFAULT 0,
        memory_count         INTEGER NOT NULL DEFAULT 0,
        meko_conversation_id TEXT,
        first_seen           TEXT NOT NULL,
        last_updated         TEXT NOT NULL)""",
] + [s for s in SCHEMA_SQL if s.startswith("CREATE INDEX IF NOT EXISTS shield_checks")]


class SqliteStore(MemoryStore):
    """MemoryStore saved in one local SQLite file (no network, no allow-list).

    Why (17 Dec 2026): Meko removed its AMP Postgres tools from the MCP surface,
    and the database's allow-list can no longer be changed, while the laptop's
    public address changes several times a day. SQLite keeps the same two
    tables and indexes in a file. Meko still holds the memories, the
    conversations (traces) and the knowledge base.
    """

    BOOLS = ("refund_requested", "risky")

    def __init__(self, path):
        import sqlite3
        super().__init__()
        self.path = str(path)
        self.con = sqlite3.connect(self.path)

    def ensure_schema(self) -> None:
        for statement in SQLITE_SCHEMA:
            self.con.execute(statement)
        self.con.commit()

    def load(self) -> dict:
        for (event_id,) in self.con.execute("SELECT event_id FROM shield_events"):
            self.events[event_id] = {"event_id": event_id}
        for values in self.con.execute(f"SELECT {', '.join(CHECK_COLUMNS)} FROM shield_checks"):
            data = dict(zip(CHECK_COLUMNS, values))
            data["red_flags"] = json.loads(data["red_flags"] or "[]")
            for name in self.BOOLS:
                data[name] = bool(data[name])
            self.checks[data["check_id"]] = CheckRow(**data)
        return {"events": len(self.events), "checks": len(self.checks)}

    def flush(self) -> dict:
        events, dirty = self._new_events, [self.checks[c] for c in sorted(self._dirty)]
        self.con.executemany(
            "INSERT OR IGNORE INTO shield_events (event_id, check_id, event_type, merchant_ref, "
            "merchant_category, occurred_at, payload) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(e["event_id"], e.get("check_id"), e["event_type"], e["merchant_ref"],
              e["merchant_category"], e["occurred_at"], json.dumps(e, sort_keys=True)) for e in events])
        rows = []
        for row in dirty:
            data = asdict(row)
            data["red_flags"] = json.dumps(data["red_flags"])
            for name in self.BOOLS:
                data[name] = int(data[name])
            rows.append(tuple(data[c] for c in CHECK_COLUMNS))
        updates = ", ".join(f"{c} = excluded.{c}" for c in CHECK_COLUMNS if c != "check_id")
        self.con.executemany(
            f"INSERT INTO shield_checks ({', '.join(CHECK_COLUMNS)}) VALUES "
            f"({', '.join('?' for _ in CHECK_COLUMNS)}) ON CONFLICT (check_id) DO UPDATE SET {updates}", rows)
        self.con.commit()
        return MemoryStore.flush(self)

    def counts(self) -> dict:
        one = lambda sql: self.con.execute(sql).fetchone()[0]
        return {"events": one("SELECT count(*) FROM shield_events"),
                "checks": one("SELECT count(*) FROM shield_checks"),
                "risky_checks": one("SELECT count(*) FROM shield_checks WHERE risky")}

    def close(self) -> None:
        self.con.close()
