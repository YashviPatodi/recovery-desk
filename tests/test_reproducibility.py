"""The README claims a fixed seed reproduces the headline number. If that is
not true the whole reporting story collapses, so it is asserted here.

This caught a real bug: the contacts table accumulated across runs, so a
second run with the same seed saw different fatigue counts and made different
decisions. Contact lookups are now scoped to the run.
"""
import pytest

from recovery_desk import db, generate, metrics, runner

# These train a real model per run, so they are slow by nature. `make test`
# excludes them for the tight loop; `make test-all` runs everything, and CI
# should use that one.
pytestmark = pytest.mark.slow
from recovery_desk.config import RunConfig


@pytest.fixture(scope="module")
def con(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("repro") / "t.db")
    generate.main(seed=3, n_history=2500, n_batch=400, db_path=path)
    c = db.connect(path)
    db.init(c)
    return c


def _headline(con, cfg):
    rid = runner.run(con, cfg)
    s = metrics.summarise(con, rid, n_boot=200, seed=1)
    return round(s["incremental_rupees"], 2), round(s["lift_pp"], 4), \
        s["contacts_sent"], s["blocked_actions"]


def test_same_seed_twice_gives_identical_results(con):
    cfg = RunConfig(seed=3, inject_channel_failure=False)
    assert _headline(con, cfg) == _headline(con, cfg)


def test_different_seed_gives_different_results(con):
    """Guards the opposite failure: a pipeline that ignores its seed would
    pass the test above trivially."""
    a = _headline(con, RunConfig(seed=3, inject_channel_failure=False))
    b = _headline(con, RunConfig(seed=99, inject_channel_failure=False))
    assert a != b


def test_control_arm_is_never_acted_on(con):
    """The single assumption the entire measurement rests on."""
    rid = runner.run(con, RunConfig(seed=5, inject_channel_failure=False))
    bad = db.rows(con, "SELECT payment_id, chosen_action FROM decisions"
                       " WHERE run_id=? AND arm='control'"
                       " AND chosen_action != 'NONE'", (rid,))
    assert bad == [], f"{len(bad)} control-arm payments were acted on"

    sent = db.rows(con,
        "SELECT o.payment_id FROM outbox o JOIN decisions d"
        " ON d.run_id=o.run_id AND d.payment_id=o.payment_id"
        " WHERE o.run_id=? AND d.arm='control'", (rid,))
    assert sent == [], "an action was queued for a control-arm payment"


def test_control_arm_is_still_scored_so_the_ranking_stays_falsifiable(con):
    rid = runner.run(con, RunConfig(seed=5, inject_channel_failure=False))
    n = db.one(con, "SELECT COUNT(*) n FROM decisions WHERE run_id=?"
                    " AND arm='control' AND tau_hat IS NOT NULL", (rid,))["n"]
    assert n > 0, "without scores on the holdout, the uplift ranking cannot be checked"
