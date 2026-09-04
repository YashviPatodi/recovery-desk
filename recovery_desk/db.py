"""SQLite storage. The ledger is append-only by construction: nothing in this
module ever UPDATEs or DELETEs a ledger_events row. State that genuinely
changes (outbox status) lives in its own table and every transition is also
written to the ledger, so the ledger remains the source of truth for audit."""
from __future__ import annotations
import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Iterable

from .config import DB_PATH

SCHEMA = """
-- Observable facts about a failed payment. This is everything the agent is
-- allowed to see when it decides.
CREATE TABLE IF NOT EXISTS payments (
    payment_id      TEXT PRIMARY KEY,
    corpus          TEXT NOT NULL,          -- 'history' | 'batch'
    merchant_id     TEXT NOT NULL,
    customer_id     TEXT NOT NULL,
    amount_paise    INTEGER NOT NULL,
    method          TEXT NOT NULL,
    is_subscription INTEGER NOT NULL,
    failure_code    TEXT NOT NULL,
    failure_reason  TEXT NOT NULL,
    failed_at       TEXT NOT NULL,
    hour_of_day     INTEGER NOT NULL,
    attempt_no      INTEGER NOT NULL,
    prior_failures  INTEGER NOT NULL,
    prior_successes INTEGER NOT NULL,
    tier            TEXT NOT NULL,
    opted_out       INTEGER NOT NULL DEFAULT 0
);

-- Hidden generative truth. Kept in a separate table on purpose: no module
-- that runs during decisioning is permitted to read it. Used only by the
-- outcome simulator and by accuracy scoring after the fact.
CREATE TABLE IF NOT EXISTS ground_truth (
    payment_id   TEXT PRIMARY KEY,
    true_cause   TEXT NOT NULL,
    latent_intent REAL NOT NULL,
    organic_p    REAL NOT NULL
);

-- Append-only audit ledger.
CREATE TABLE IF NOT EXISTS ledger_events (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         TEXT NOT NULL,
    run_id     TEXT NOT NULL,
    payment_id TEXT,
    event_type TEXT NOT NULL,
    payload    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decisions (
    run_id       TEXT NOT NULL,
    payment_id   TEXT NOT NULL,
    arm          TEXT NOT NULL,           -- 'treated' | 'control'
    cause_pred   TEXT,
    cause_source TEXT,                    -- 'rule' | 'llm'
    p_hat        REAL,
    chosen_action TEXT,
    ev_paise     REAL,
    alternatives TEXT,
    gate_result  TEXT,
    blocked      INTEGER NOT NULL DEFAULT 0,
    block_reason TEXT,
    tau_hat        REAL,
    n_attempts     INTEGER NOT NULL DEFAULT 0,   -- planned, and priced ex ante
    attempts_fired INTEGER NOT NULL DEFAULT 0,   -- what the executor really sent
    stopped_at_attempt INTEGER,
    stop_reason    TEXT,
    schedule       TEXT,
    PRIMARY KEY (run_id, payment_id)
);

-- Outbox. The unique index on idem_key is the double-send guarantee.
CREATE TABLE IF NOT EXISTS outbox (
    idem_key    TEXT PRIMARY KEY,
    run_id      TEXT NOT NULL,
    payment_id  TEXT NOT NULL,
    action_type TEXT NOT NULL,
    status      TEXT NOT NULL,            -- pending|sent|failed|dead
    attempts    INTEGER NOT NULL DEFAULT 0,
    last_error  TEXT,
    provider_ref TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS contacts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    merchant_id TEXT NOT NULL,
    ts          TEXT NOT NULL,
    action_type TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS outcomes (
    run_id        TEXT NOT NULL,
    payment_id    TEXT NOT NULL,
    arm           TEXT NOT NULL,
    recovered     INTEGER NOT NULL,
    amount_paise  INTEGER NOT NULL,
    via_action    TEXT,
    attempts_used INTEGER NOT NULL DEFAULT 0,
    won_at        TEXT,
    PRIMARY KEY (run_id, payment_id)
);

CREATE TABLE IF NOT EXISTS exceptions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id     TEXT NOT NULL,
    payment_id TEXT,
    reason     TEXT NOT NULL,
    detail     TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    run_id     TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    config     TEXT NOT NULL,
    halted     INTEGER NOT NULL DEFAULT 0,
    halt_reason TEXT
);

CREATE INDEX IF NOT EXISTS ix_ledger_payment ON ledger_events(payment_id);
CREATE INDEX IF NOT EXISTS ix_contacts_cust ON contacts(customer_id, ts);
CREATE INDEX IF NOT EXISTS ix_payments_corpus ON payments(corpus);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: str | None = None) -> sqlite3.Connection:
    path = path or DB_PATH
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    return con


# Columns added after the first release. `CREATE TABLE IF NOT EXISTS` will not
# touch a table that already exists, so a database created by an older version
# keeps its old shape and the next insert fails on a missing column.
#
# Deleting the file is not an acceptable answer: on Windows a running server
# holds it open, and in a mounted workspace deletion may not be permitted at
# all. A schema change should never require throwing away data.
MIGRATIONS: dict[str, list[tuple[str, str]]] = {
    "decisions": [
        ("tau_hat", "REAL"),
        ("n_attempts", "INTEGER NOT NULL DEFAULT 0"),
        ("attempts_fired", "INTEGER NOT NULL DEFAULT 0"),
        ("stopped_at_attempt", "INTEGER"),
        ("stop_reason", "TEXT"),
        ("schedule", "TEXT"),
    ],
    "outcomes": [
        ("attempts_used", "INTEGER NOT NULL DEFAULT 0"),
        ("won_at", "TEXT"),
    ],
}


def _migrate(con: sqlite3.Connection) -> list[str]:
    """Add any column the current schema expects and the file does not have.
    Idempotent, and safe to run on every connection."""
    applied = []
    for table, cols in MIGRATIONS.items():
        try:
            have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
        except sqlite3.Error:
            continue
        if not have:                    # table does not exist yet; SCHEMA made it
            continue
        for name, decl in cols:
            if name not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
                applied.append(f"{table}.{name}")
    return applied


def init(con: sqlite3.Connection) -> list[str]:
    con.executescript(SCHEMA)
    applied = _migrate(con)
    con.commit()
    return applied


def log(con: sqlite3.Connection, run_id: str, event_type: str,
        payment_id: str | None = None, **payload: Any) -> None:
    """Append one immutable row to the audit ledger."""
    con.execute(
        "INSERT INTO ledger_events (ts, run_id, payment_id, event_type, payload)"
        " VALUES (?,?,?,?,?)",
        (now(), run_id, payment_id, event_type, json.dumps(payload, default=str)),
    )


def rows(con: sqlite3.Connection, sql: str, args: Iterable = ()) -> list[sqlite3.Row]:
    return list(con.execute(sql, tuple(args)))


def one(con: sqlite3.Connection, sql: str, args: Iterable = ()):
    r = con.execute(sql, tuple(args)).fetchone()
    return r
