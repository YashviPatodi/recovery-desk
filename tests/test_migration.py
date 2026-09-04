"""A schema change must never require deleting the database.

This is not hypothetical: on Windows a running server holds the file open, and
in a mounted workspace deletion may be refused entirely. Both were hit while
shipping this.
"""
import sqlite3

from recovery_desk import db

OLD_DECISIONS = """
CREATE TABLE decisions (
    run_id TEXT NOT NULL, payment_id TEXT NOT NULL, arm TEXT NOT NULL,
    cause_pred TEXT, cause_source TEXT, p_hat REAL, chosen_action TEXT,
    ev_paise REAL, alternatives TEXT, gate_result TEXT,
    blocked INTEGER NOT NULL DEFAULT 0, block_reason TEXT,
    PRIMARY KEY (run_id, payment_id)
);
CREATE TABLE outcomes (
    run_id TEXT NOT NULL, payment_id TEXT NOT NULL, arm TEXT NOT NULL,
    recovered INTEGER NOT NULL, amount_paise INTEGER NOT NULL, via_action TEXT,
    PRIMARY KEY (run_id, payment_id)
);
"""


def test_old_database_is_upgraded_in_place(tmp_path):
    path = str(tmp_path / "old.db")
    con = sqlite3.connect(path)
    con.executescript(OLD_DECISIONS)
    con.execute("INSERT INTO decisions (run_id, payment_id, arm) VALUES"
                " ('r1','p1','treated')")
    con.commit(); con.close()

    con = db.connect(path)
    applied = db.init(con)
    assert "decisions.attempts_fired" in applied
    assert "outcomes.attempts_used" in applied

    cols = {r[1] for r in con.execute("PRAGMA table_info(decisions)")}
    for c in ("tau_hat", "n_attempts", "attempts_fired", "stopped_at_attempt",
              "stop_reason", "schedule"):
        assert c in cols

    # the existing row survives -- migration, not recreation
    assert con.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 1
    con.execute("UPDATE decisions SET attempts_fired=2 WHERE payment_id='p1'")
    con.commit()


def test_migration_is_idempotent(tmp_path):
    path = str(tmp_path / "n.db")
    con = db.connect(path)
    assert db.init(con) == []          # fresh file: SCHEMA already correct
    assert db.init(con) == []          # and running again changes nothing
