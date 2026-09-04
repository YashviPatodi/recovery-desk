"""The loop only closes if an observation is recorded the same way a batch
outcome is: appended to the ledger, never overwritten, and attributed to the
system that produced it."""
import json

from recovery_desk import db


def test_observations_append_and_never_overwrite(tmp_path):
    con = db.connect(str(tmp_path / "t.db"))
    db.init(con)
    for status in ("created", "created", "paid"):
        db.log(con, "live_explorer", "razorpay.observed", "plink_abc",
               status=status, source="razorpay payment_link.fetch")
    con.commit()

    rows = db.rows(con, "SELECT payload FROM ledger_events WHERE run_id=?"
                        " AND payment_id=? ORDER BY seq",
                   ("live_explorer", "plink_abc"))
    assert len(rows) == 3, "every look must leave a row; nothing is updated"
    assert [json.loads(r["payload"])["status"] for r in rows] == \
        ["created", "created", "paid"]


def test_live_observations_do_not_contaminate_batch_metrics(tmp_path):
    """Live-explorer rows share the ledger but must never be counted as part of
    a measured run -- incremental recovery is a claim about the batch."""
    con = db.connect(str(tmp_path / "t.db"))
    db.init(con)
    db.log(con, "run_real", "outcome", "pay_1", recovered=1)
    db.log(con, "live_explorer", "razorpay.observed", "plink_abc", status="paid")
    con.commit()

    n = db.one(con, "SELECT COUNT(*) n FROM ledger_events WHERE run_id=?",
               ("run_real",))["n"]
    assert n == 1, "the live observation leaked into a measured run"
    assert db.one(con, "SELECT COUNT(*) n FROM runs")["n"] == 0, \
        "live observations must not register as a run"


def test_rate_limited_errors_are_recognised():
    """Razorpay publishes no numeric limit, so the only signal is a 429. If we
    fail to recognise one we retry a request that is being refused, which is
    the behaviour their own guide warns against."""
    from recovery_desk.razorpay_client import _is_rate_limited

    class Err(Exception):
        pass

    assert _is_rate_limited(Err("429 Too Many Requests"))
    assert _is_rate_limited(Err("RATE_LIMIT_EXCEEDED"))
    assert not _is_rate_limited(Err("400 amount must be at least 100"))
    assert not _is_rate_limited(Err("authentication failed"))


def test_only_rate_limits_are_retried():
    """Retrying a rejected amount or a bad key just burns someone's quota."""
    from recovery_desk.razorpay_client import RateLimited, _with_backoff

    calls = {"n": 0}

    def always_bad_request():
        calls["n"] += 1
        raise ValueError("400 amount must be at least 100")

    try:
        _with_backoff(always_bad_request)
    except ValueError:
        pass
    assert calls["n"] == 1, "a non-rate-limit error must not be retried"

    calls["n"] = 0

    def always_limited():
        calls["n"] += 1
        raise ValueError("429 Too Many Requests")

    try:
        _with_backoff(always_limited)
    except RateLimited:
        pass
    assert calls["n"] > 1, "a 429 should be retried with backoff"


def test_upi_link_flag_is_not_requested_with_a_test_key(monkeypatch):
    """Razorpay rejects UPI-specific payment links in test mode:
    "UPI Payment Links is not supported in Test Mode."

    UPI is the majority method in this corpus, so requesting the flag
    unconditionally failed most link actions in a live run. A standard link
    still offers UPI at checkout, so the flag is only sent where it works.
    """
    from recovery_desk.razorpay_client import RazorpayAdapter

    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_abc")
    assert not RazorpayAdapter._live_mode_key()

    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_live_abc")
    assert RazorpayAdapter._live_mode_key()


def test_reference_id_always_fits_razorpays_limit():
    """Razorpay: "reference_id: the length must be no more than 40."

    Hit in the Explorer, where a descriptive prefix plus an ISO timestamp came
    to 48 characters. Preflight missed it because it used a short reference —
    so the guard lives in the client, not at the call sites.
    """
    from recovery_desk.razorpay_client import RazorpayAdapter as A

    short = "recovery-desk-explorer"
    assert A._safe_reference(short) == short

    overlong = "recovery-desk-explorer-2026-09-04T07:18:23+00:00"
    assert len(overlong) > 40
    out = A._safe_reference(overlong)
    assert len(out) <= 40
    assert out.startswith("recovery-desk-explorer")

    # distinct originals must stay distinct after shortening
    a = A._safe_reference("recovery-desk-explorer-" + "a" * 40)
    b = A._safe_reference("recovery-desk-explorer-" + "b" * 40)
    assert a != b and len(a) <= 40 and len(b) <= 40

    assert A._safe_reference("") == "recovery-desk"
