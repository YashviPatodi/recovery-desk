"""The double-send guarantee. This is the test the panel will care about."""
import sqlite3
import pytest
from recovery_desk import db, execute


@pytest.fixture
def con(tmp_path):
    c = db.connect(str(tmp_path / "t.db"))
    db.init(c)
    return c


def test_idem_key_is_deterministic_not_random():
    a = execute.idem_key("run1", "pay1", "LINK_WHATSAPP", 1)
    b = execute.idem_key("run1", "pay1", "LINK_WHATSAPP", 1)
    assert a == b


def test_key_varies_with_attempt_and_action():
    base = execute.idem_key("run1", "pay1", "LINK_WHATSAPP", 1)
    assert base != execute.idem_key("run1", "pay1", "LINK_WHATSAPP", 2)
    assert base != execute.idem_key("run1", "pay1", "LINK_SMS", 1)


def test_second_enqueue_of_same_action_is_suppressed(con):
    k1 = execute.enqueue(con, "run1", "pay1", "LINK_WHATSAPP", 1)
    k2 = execute.enqueue(con, "run1", "pay1", "LINK_WHATSAPP", 1)
    assert k1 is not None and k2 is None
    n = con.execute("SELECT COUNT(*) n FROM outbox").fetchone()["n"]
    assert n == 1


def test_uniqueness_is_enforced_by_the_database_not_by_python(con):
    """If the Python check is bypassed the constraint must still hold."""
    execute.enqueue(con, "run1", "pay1", "LINK_SMS", 1)
    key = execute.idem_key("run1", "pay1", "LINK_SMS", 1)
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO outbox (idem_key, run_id, payment_id, action_type,"
                    " status, attempts, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (key, "run1", "pay1", "LINK_SMS", "pending", 0,
                     db.now(), db.now()))
