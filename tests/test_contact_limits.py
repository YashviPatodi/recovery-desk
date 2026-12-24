"""Message limits hold across a customer's payments, not just within one.

Contacts used to be counted once, before anything was sent, and stamped with
the time the script ran. The weekly cap therefore saw zero prior contacts for
every payment, the merchant's daily cap could never fire, and a plan carried
on after the customer had paid. In the published run 103 of 355 customers got
more than three messages in seven days.

A stand-in model that always prefers WhatsApp keeps these fast.
"""
import json
from collections import defaultdict
from datetime import datetime, timedelta

import numpy as np
import pytest

from recovery_desk import db, gates, generate, metrics, runner
from recovery_desk.config import (CONTACT_ACTIONS, LINK_WHATSAPP,
                                  MAX_CONTACTS_PER_CUSTOMER_WEEK, RunConfig)


class PrefersWhatsApp:
    name, thin_arms = "stand-in", []

    def tau(self, X, action):
        return np.full(len(X), 0.5 if action == LINK_WHATSAPP else 0.01)

    def p_control(self, X):
        return np.full(len(X), 0.1)


@pytest.fixture
def con(tmp_path, monkeypatch):
    path = str(tmp_path / "t.db")
    generate.main(seed=3, n_history=20, n_batch=400, db_path=path)
    c = db.connect(path)
    db.init(c)
    # 400 failures shared by 25 customers, so the cap has something to do
    c.execute("UPDATE payments SET customer_id = 'cust_' || (rowid % 25)")
    monkeypatch.setattr(runner, "train_model", lambda *_: (
        PrefersWhatsApp(), {"learner": "stand-in"}, None))
    monkeypatch.setattr(runner.uplift, "save", lambda *_: None)
    return c


def _run(con, **kw):
    return runner.run(con, RunConfig(seed=3, inject_channel_failure=False, **kw))


def _sent(con, rid):
    """(customer, merchant, scheduled time) of every message the ledger shows."""
    out = []
    for r in db.rows(con, "SELECT d.*, p.customer_id, p.merchant_id FROM decisions d"
                          " JOIN payments p USING (payment_id) WHERE d.run_id=?", (rid,)):
        if r["chosen_action"] in CONTACT_ACTIONS:
            for a in json.loads(r["schedule"])[:r["attempts_fired"]]:
                out.append((r["customer_id"], r["merchant_id"],
                            datetime.fromisoformat(a["at"])))
    return out


@pytest.mark.parametrize("adaptive", [True, False])
def test_weekly_cap_holds_across_a_customers_payments(con, adaptive):
    sent = _sent(con, _run(con, adaptive_schedule=adaptive))
    assert len(sent) > 50, "the test needs real traffic"
    by_customer = defaultdict(list)
    for customer, _m, at in sent:
        by_customer[customer].append(at)
    worst = max(sum(timedelta(0) <= at - other < timedelta(days=7) for other in times)
                for times in by_customer.values() for at in times)
    assert worst <= MAX_CONTACTS_PER_CUSTOMER_WEEK


def test_nothing_is_sent_after_the_payment_comes_back(con):
    rid = _run(con)
    rows = db.rows(con, "SELECT d.attempts_fired, o.attempts_used FROM decisions d"
                        " JOIN outcomes o USING (run_id, payment_id)"
                        " WHERE run_id=? AND o.via_action IS NOT NULL", (rid,))
    assert len(rows) > 20
    assert all(r["attempts_fired"] == r["attempts_used"] for r in rows)


def test_merchant_daily_cap_counts_the_day_of_sending(con, monkeypatch):
    monkeypatch.setattr(gates, "MERCHANT_DAILY_CONTACT_CAP", 2)
    per_day = defaultdict(int)
    for _c, merchant, at in _sent(con, _run(con)):
        per_day[merchant, at.date()] += 1
    assert max(per_day.values()) == 2


def test_contacts_are_recorded_at_their_scheduled_time(con):
    rid = _run(con)
    recorded = sorted((r["customer_id"], r["ts"][:16]) for r in
                      db.rows(con, "SELECT * FROM contacts WHERE run_id=?", (rid,)))
    assert recorded == sorted((c, at.isoformat()[:16]) for c, _m, at in _sent(con, rid))


def test_the_report_measures_the_cap_instead_of_assuming_it(con):
    rid = _run(con)
    s = metrics.summarise(con, rid, n_boot=20)
    assert s["customers_over_weekly_cap"] == 0 and s["stopped_plans"]["contact_cap"] > 0
    customer, ts = con.execute("SELECT customer_id, ts FROM contacts WHERE run_id=?"
                               " LIMIT 1", (rid,)).fetchone()
    for _ in range(4):
        con.execute("INSERT INTO contacts (run_id, customer_id, merchant_id, ts, action_type)"
                    " VALUES (?,?,'m',?,'LINK_SMS')", (rid, customer, ts))
    assert metrics.summarise(con, rid, n_boot=20)["customers_over_weekly_cap"] == 1


def test_a_broken_channel_still_halts_the_batch(con, monkeypatch):
    monkeypatch.setattr(runner.execute, "execute_one", lambda *a, **k: (False, None))
    rid = _run(con)
    assert db.one(con, "SELECT halted FROM runs WHERE run_id=?", (rid,))["halted"] == 1
    assert db.one(con, "SELECT COUNT(*) n FROM outbox WHERE run_id=?", (rid,))["n"] == 40
    assert db.one(con, "SELECT COUNT(*) n FROM outcomes WHERE run_id=?", (rid,))["n"] == 400
    assert db.one(con, "SELECT COUNT(*) n FROM exceptions WHERE run_id=? AND"
                       " reason='skipped_circuit_breaker'", (rid,))["n"] > 0
