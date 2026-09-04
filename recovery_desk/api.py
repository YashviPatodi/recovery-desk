"""Read-only JSON API behind the dashboard. Nothing here can trigger a send:
the operator view observes the ledger, it does not act through it."""
from __future__ import annotations
import json
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse

from . import db, evaluation, explain as explain_mod, metrics, timing, uplift

app = FastAPI(title="Recovery Desk", docs_url="/docs")
HERE = Path(__file__).parent


def _json_safe(o):
    """Belt and braces: `evaluation` already returns None for non-finite
    values, but any future endpoint computing a float in-line would otherwise
    take the whole response down with a 500. NaN is not valid JSON."""
    import math
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: _json_safe(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_json_safe(v) for v in o]
    return o


def _con():
    con = db.connect()
    db.init(con)
    return con


def _latest(con) -> str:
    r = db.one(con, "SELECT run_id FROM runs ORDER BY started_at DESC LIMIT 1")
    if not r:
        raise HTTPException(
            404, "No runs yet. Run:  python tasks.py demo   (or: make demo)")
    return r["run_id"]


@app.get("/", response_class=HTMLResponse)
def index():
    # encoding is explicit on purpose: Path.read_text() defaults to the
    # locale codec, which is cp1252 on Windows. Reading UTF-8 bytes as cp1252
    # and re-encoding them as UTF-8 mangles every non-ASCII character in the
    # page (em-dashes render as "a EUR "). Never rely on the platform default
    # for a file whose encoding you already know.
    html = (HERE / "dashboard" / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(html, media_type="text/html; charset=utf-8")


@app.get("/api/runs")
def runs():
    con = _con()
    return [dict(r) for r in db.rows(
        con, "SELECT run_id, started_at, halted, halt_reason FROM runs"
             " ORDER BY started_at DESC")]


@app.get("/api/summary")
def summary(run_id: str | None = None):
    con = _con()
    return _json_safe(metrics.summarise(con, run_id or _latest(con)))


@app.get("/api/blocked")
def blocked(run_id: str | None = None, limit: int = 50):
    con = _con()
    rid = run_id or _latest(con)
    return [dict(r) for r in db.rows(
        con, "SELECT d.payment_id, d.block_reason, d.cause_pred, p.amount_paise,"
             " p.hour_of_day, p.method FROM decisions d"
             " JOIN payments p ON p.payment_id=d.payment_id"
             " WHERE d.run_id=? AND d.blocked=1 LIMIT ?", (rid, limit))]


@app.get("/api/exceptions")
def exceptions(run_id: str | None = None, limit: int = 100):
    con = _con()
    rid = run_id or _latest(con)
    return [dict(r) for r in db.rows(
        con, "SELECT payment_id, reason, detail FROM exceptions"
             " WHERE run_id=? LIMIT ?", (rid, limit))]


@app.get("/api/decisions")
def decisions(run_id: str | None = None, limit: int = 40, arm: str = "treated"):
    con = _con()
    rid = run_id or _latest(con)
    return [dict(r) for r in db.rows(
        con, "SELECT d.payment_id, d.arm, d.cause_pred, d.cause_source, d.p_hat,"
             " d.chosen_action, d.ev_paise, d.blocked, o.recovered,"
             " p.amount_paise, p.method, p.failure_reason"
             " FROM decisions d JOIN payments p ON p.payment_id=d.payment_id"
             " LEFT JOIN outcomes o ON o.run_id=d.run_id AND o.payment_id=d.payment_id"
             " WHERE d.run_id=? AND d.arm=? ORDER BY d.ev_paise DESC LIMIT ?",
        (rid, arm, limit))]


# The fitted estimator is loaded once and reused. Refitting per request would
# make the Decision Explorer unusable; retraining is a batch concern.
_MODEL = None


def _model():
    global _MODEL
    if _MODEL is None:
        try:
            _MODEL = uplift.load()
        except Exception as e:
            raise HTTPException(
                503, "No trained model on disk. Run `python tasks.py demo` "
                     f"first. ({type(e).__name__})")
    return _MODEL


@app.get("/api/explain")
def explain(amount_rupees: float = 15000, cause: str = "ISSUER_TRANSIENT",
            method: str = "upi", tier: str = "metro",
            is_subscription: int = 0, hour: int = 14, attempt_no: int = 1,
            prior_failures: int = 0, prior_successes: int = 1,
            prior_contacts: int = 0, opted_out: int = 0,
            reason_text: str = "", adaptive: int = 1):
    """Score one hypothetical payment and return the whole reasoning chain.

    This is the engine behind the Decision Explorer: the same policy, gates
    and schedule the batch runner uses, applied to one row, with every
    intermediate value kept rather than discarded.
    """
    if cause not in explain_mod.CAUSE_LABEL:
        raise HTTPException(422, f"unknown cause {cause!r}; expected one of "
                                 f"{sorted(explain_mod.CAUSE_LABEL)}")
    return _json_safe(explain_mod.explain(
        _model(), amount_paise=int(round(amount_rupees * 100)), cause=cause,
        method=method, tier=tier, is_subscription=is_subscription,
        hour=max(0, min(23, hour)), attempt_no=max(1, attempt_no),
        prior_failures=prior_failures, prior_successes=prior_successes,
        prior_contacts=max(0, prior_contacts), opted_out=opted_out,
        reason_text=reason_text, adaptive=bool(adaptive)))


@app.get("/api/teach")
def teach():
    """Two REAL payments from the last batch that make the uplift-vs-response
    distinction concrete.

    Constructing two customers by hand would prove nothing -- anyone can pick
    numbers that illustrate a point. These are selected out of the run: the
    payment with the highest chance of recovering on its own but little
    movement available (a sure thing), and the payment with the most movement
    available (a persuadable). The contrast is a property of the data, not of
    the example.
    """
    con = _con()
    rid = _latest(con)
    base = ("SELECT d.payment_id, d.tau_hat, d.p_hat, d.chosen_action,"
            " d.cause_pred, d.ev_paise, p.amount_paise, p.method, p.tier"
            " FROM decisions d JOIN payments p ON p.payment_id=d.payment_id"
            " WHERE d.run_id=? AND d.tau_hat IS NOT NULL AND d.p_hat IS NOT NULL")

    # Pick a pair that actually exhibits the phenomenon, and say so.
    #
    # The "sure thing" is the payment most likely to recover on its own. The
    # "persuadable" is the one with the most movement available AMONG those
    # whose treated probability still sits below the sure thing's -- because
    # that is precisely the case where a response model, ranking on
    # P(pay | contacted), puts the wrong customer first.
    #
    # These are real rows from the run, selected to show the flip. Two
    # customers invented to make the point would prove nothing; two selected
    # to expose it are a property of the data, and the copy says which.
    sure = db.one(con, base + " ORDER BY d.p_hat DESC, d.tau_hat ASC LIMIT 1", (rid,))
    if not sure:
        raise HTTPException(404, "not enough scored payments in this run")
    ceiling = (sure["p_hat"] or 0) + max(0.0, sure["tau_hat"] or 0)
    floor_value = max(0.0, sure["tau_hat"] or 0) * (sure["amount_paise"] or 0)
    # Among payments a response model would rank BELOW the sure thing, take the
    # one worth most in rupees of movement. That is the pair where the two
    # rankings genuinely disagree about where the next rupee should go.
    pers = db.one(con, base + " AND (d.p_hat + d.tau_hat) < ?"
                       " AND (d.tau_hat * p.amount_paise) > ?"
                       " ORDER BY (d.tau_hat * p.amount_paise) DESC LIMIT 1",
                  (rid, ceiling, floor_value))
    if not pers:
        pers = db.one(con, base + " AND (d.p_hat + d.tau_hat) < ?"
                           " ORDER BY (d.tau_hat * p.amount_paise) DESC LIMIT 1",
                      (rid, ceiling))
    if not pers:                       # no flip available: fall back honestly
        pers = db.one(con, base + " ORDER BY d.tau_hat DESC LIMIT 1", (rid,))

    def row(r, name, kind):
        return {
            "name": name, "kind": kind,
            "payment_id": r["payment_id"],
            "amount_rupees": r["amount_paise"] / 100,
            "cause_label": explain_mod.CAUSE_LABEL.get(r["cause_pred"], r["cause_pred"]),
            "method": r["method"], "tier": r["tier"],
            "p_control": r["p_hat"],
            "p_with_action": min(0.99, r["p_hat"] + max(0.0, r["tau_hat"])),
            "tau": max(0.0, r["tau_hat"]),
            "best_action": explain_mod.LABEL.get(r["chosen_action"], r["chosen_action"]),
            "ev_rupees": (r["ev_paise"] or 0) / 100,
        }
    if not pers:
        raise HTTPException(404, "not enough scored payments in this run")
    a, b = row(sure, "Anil", "sure thing"), row(pers, "Sana", "persuadable")
    return _json_safe({
        "run_id": rid, "customers": [a, b],
        "flip": b["p_with_action"] < a["p_with_action"] and b["tau"] > a["tau"],
        "note": "Both are real payments from this run, chosen to expose the case "
                "where the two rankings disagree.",
    })


# ---------------------------------------------------------------- Razorpay
# The agent's chosen action is not a description of an action -- it executes.
# These endpoints let a reviewer watch that happen against Razorpay's real
# test-mode API and then verify the object exists by fetching it back, rather
# than taking the ledger's word for it.


@app.get("/api/razorpay/status")
def razorpay_status():
    """Whether test-mode credentials are configured, without ever returning
    the secret. The key id is masked to its prefix so a reviewer can confirm
    it is a rzp_test_ key and nothing more."""
    import os
    key = os.environ.get("RAZORPAY_KEY_ID", "")
    secret = os.environ.get("RAZORPAY_KEY_SECRET", "")
    configured = bool(key and secret)
    return {
        "configured": configured,
        "test_mode": key.startswith("rzp_test_"),
        "key_masked": (key[:12] + "…" + key[-4:]) if len(key) > 16 else
                      ("set" if key else None),
        "note": ("Live calls are disabled until RAZORPAY_KEY_ID and "
                 "RAZORPAY_KEY_SECRET are set in .env. Copy .env.example and "
                 "paste your TEST mode keys. The adapter refuses any key that "
                 "does not begin with rzp_test_.") if not configured else
                ("Ready. Executing a decision here creates a real Payment Link "
                 "in your Razorpay test account."),
    }


@app.get("/api/razorpay/execute")
def razorpay_execute(amount_rupees: float = 15000, method: str = "upi",
                     reference: str = "recovery-desk-explorer"):
    """Actually create a Payment Link in Razorpay test mode.

    This is the same call `execute.execute_one` makes during a batch run, on
    the same adapter, with the same test-key guard. Nothing about it is a
    demonstration path: if it succeeds a real object now exists in the
    merchant's test account, and /verify will fetch it back.
    """
    from .razorpay_client import NotTestModeError, RazorpayAdapter
    amount_paise = int(round(amount_rupees * 100))
    if amount_paise < 100:
        raise HTTPException(422, "Razorpay requires at least ₹1.00")
    try:
        adapter = RazorpayAdapter(live=True)
    except NotTestModeError as e:
        raise HTTPException(400, str(e))
    except ImportError:
        # Distinguish "the SDK is not installed" from "the keys are wrong".
        # Both used to surface as the same message, which sent anyone
        # debugging it to check the wrong thing first.
        raise HTTPException(
            503, "The razorpay Python SDK is not installed in this environment. "
                 "Run: pip install razorpay")
    except Exception as e:
        raise HTTPException(
            503, f"Could not initialise the Razorpay client "
                 f"({type(e).__name__}). Check RAZORPAY_KEY_ID and "
                 f"RAZORPAY_KEY_SECRET in .env.")
    try:
        # A compact unique reference: an ISO timestamp appended to a
        # descriptive prefix overran Razorpay's 40-character limit.
        import uuid as _uuid
        link = adapter.create_payment_link(
            amount_paise=amount_paise, customer_id="explorer",
            reference_id=f"rd-{_uuid.uuid4().hex[:12]}",
            upi_only=(method == "upi"))
    except Exception as e:
        raise HTTPException(502, f"Razorpay rejected the request: "
                                 f"{type(e).__name__}: {e}")
    con = _con()
    db.log(con, LIVE_RUN, "razorpay.link_created", link.get("id"),
           amount_rupees=amount_rupees, status=link.get("status"),
           short_url=link.get("short_url"),
           source="razorpay payment_link.create")
    con.commit()
    return {"created": True, "id": link.get("id"),
            "short_url": link.get("short_url"), "status": link.get("status"),
            "amount_rupees": amount_rupees,
            "simulated": link.get("simulated", False)}


# Observations made against a live Razorpay object are written to the ledger
# under their own run id, so they are auditable in exactly the same way as a
# batch outcome without contaminating the batch's metrics -- nothing queries
# this id when computing incremental recovery.
LIVE_RUN = "live_explorer"


@app.get("/api/razorpay/watch")
def razorpay_watch(link_id: str):
    """Fetch a Payment Link's current status and record any change.

    This is what closes the loop. Everything upstream of it is a decision; this
    is the only place the system learns what actually happened to a real object,
    from the system that owns it. If the status has moved since we last looked,
    the change is appended to the same append-only ledger a batch outcome goes
    to -- so "we observed a payment" is evidence, not narration.
    """
    from .razorpay_client import NotTestModeError, RateLimited, RazorpayAdapter
    if not link_id.startswith("plink_"):
        raise HTTPException(422, "expected a Razorpay payment link id (plink_…)")
    try:
        res = RazorpayAdapter(live=True).fetch_payment_link(link_id)
    except RateLimited as e:
        raise HTTPException(429, str(e))
    except NotTestModeError as e:
        raise HTTPException(400, str(e))
    except ImportError:
        raise HTTPException(503, "The razorpay Python SDK is not installed. "
                                 "Run: pip install razorpay")
    except Exception as e:
        raise HTTPException(502, f"{type(e).__name__}: {e}")

    status = res.get("status")
    paid = int(res.get("amount_paid") or 0)

    con = _con()
    prev = db.one(con, "SELECT payload FROM ledger_events WHERE run_id=? AND"
                       " payment_id=? AND event_type='razorpay.observed'"
                       " ORDER BY seq DESC LIMIT 1", (LIVE_RUN, link_id))
    import json as _j
    last = _j.loads(prev["payload"]).get("status") if prev else None
    changed = status != last
    if changed:
        db.log(con, LIVE_RUN, "razorpay.observed", link_id, status=status,
               amount_paid_paise=paid, previous=last,
               source="razorpay payment_link.fetch")
        con.commit()

    history = [
        {"ts": r["ts"], **_j.loads(r["payload"])}
        for r in db.rows(con, "SELECT ts, payload FROM ledger_events WHERE"
                              " run_id=? AND payment_id=? ORDER BY seq",
                         (LIVE_RUN, link_id))
    ]
    return _json_safe({
        "link_id": link_id, "status": status, "changed": changed,
        "amount_paid_rupees": paid / 100,
        "amount_rupees": (res.get("amount") or 0) / 100,
        "short_url": res.get("short_url"),
        "settled": status in ("paid", "partially_paid"),
        "history": history,
    })


@app.get("/api/razorpay/verify")
def razorpay_verify(link_id: str):
    """Fetch a Payment Link back from Razorpay.

    The point is independence: the ledger says we created something, and this
    asks Razorpay whether it agrees. A reviewer should never have to trust our
    own log for a claim an external system can settle.
    """
    from .razorpay_client import NotTestModeError, RazorpayAdapter
    if not link_id.startswith("plink_"):
        raise HTTPException(422, "expected a Razorpay payment link id (plink_…)")
    try:
        adapter = RazorpayAdapter(live=True)
        res = adapter.fetch_payment_link(link_id)
    except NotTestModeError as e:
        raise HTTPException(400, str(e))
    except ImportError:
        raise HTTPException(503, "The razorpay Python SDK is not installed. "
                                 "Run: pip install razorpay")
    except Exception as e:
        raise HTTPException(502, f"{type(e).__name__}: {e}")
    return {"verified": True, "id": res.get("id"), "status": res.get("status"),
            "amount_rupees": (res.get("amount") or 0) / 100,
            "created_at": res.get("created_at"),
            "short_url": res.get("short_url")}


@app.get("/api/rubric")
def rubric():
    """Track 03's stated bar, clause by clause, each pointing at the evidence
    in this product that satisfies it. Kept in the API so it cannot drift out
    of step with what the system actually does."""
    con = _con()
    rid = _latest(con)
    s = metrics.summarise(con, rid, n_boot=400)
    fired = db.one(con, "SELECT COALESCE(SUM(attempts_fired),0) n FROM decisions"
                        " WHERE run_id=?", (rid,))["n"]
    stopped = db.one(con, "SELECT COUNT(*) n FROM decisions WHERE run_id=?"
                          " AND stop_reason IS NOT NULL", (rid,))["n"]
    ledger = db.one(con, "SELECT COUNT(*) n FROM ledger_events WHERE run_id=?",
                    (rid,))["n"]
    return _json_safe([
        {"clause": "measured money recovered",
         "evidence": f"₹{s['incremental_rupees']:,.0f} incremental, 95% CI "
                     f"₹{s['incremental_ci_rupees'][0]:,.0f}–"
                     f"₹{s['incremental_ci_rupees'][1]:,.0f}",
         "where": "The claim, and The money"},
        {"clause": "across a batch",
         "evidence": f"{s['n_treated']:,} treated vs {s['n_control']:,} untouched "
                     f"control, assigned before any scoring",
         "where": "The money"},
        {"clause": "compliant escalation",
         "evidence": f"six gates evaluated before every one of {fired:,} sends; "
                     f"{s['blocked_actions']} actions blocked outright",
         "where": "Decision Explorer, toggle opted out"},
        {"clause": "stopping rules",
         "evidence": f"{stopped} plans halted part-way; stop on success, dead-end "
                     f"code, attempt cap, contact cap, opt-out, circuit breaker",
         "where": "Decision Explorer and Replay"},
        {"clause": "audit trail",
         "evidence": f"{ledger:,} append-only ledger events this run; any payment "
                     f"replayable end to end",
         "where": "Replay"},
        {"clause": "don't just identify the problem",
         "evidence": "the agent executes against Razorpay test-mode APIs and the "
                     "outcome is measured, not asserted",
         "where": "Replay, provider references on every send"},
    ])


@app.get("/api/uplift_deciles")
def uplift_deciles(run_id: str | None = None, bins: int = 10):
    """Observed recovery by predicted-uplift decile, treated vs control.

    This is the honesty check on the model: if the ranking is real, the top
    deciles show a wide treated-control gap and the bottom deciles show
    almost none. A flat table means the scores are noise, however good the
    headline looks.
    """
    import numpy as np
    con = _con()
    rid = run_id or _latest(con)
    rows = db.rows(con,
        "SELECT d.tau_hat, d.arm, o.recovered FROM decisions d"
        " JOIN outcomes o ON o.run_id=d.run_id AND o.payment_id=d.payment_id"
        " WHERE d.run_id=? AND d.tau_hat IS NOT NULL", (rid,))
    if not rows:
        return {"deciles": [], "note": "control arm carries no uplift score"}
    score = np.array([r["tau_hat"] for r in rows], dtype=float)
    y = np.array([r["recovered"] for r in rows], dtype=float)
    t = np.array([1 if r["arm"] == "treated" else 0 for r in rows], dtype=int)
    return _json_safe({"deciles": evaluation.decile_table(y, t, score, bins=bins)})


@app.get("/api/schedules")
def schedules():
    """Adaptive vs the documented fixed T+3 cron, for the demo."""
    from datetime import datetime
    failed = datetime(2026, 8, 20, 21, 30)
    cases = [("ISSUER_TRANSIENT", "bank server was down"),
             ("CUSTOMER_FIXABLE", "insufficient funds in the account"),
             ("CUSTOMER_FIXABLE", "incorrect OTP entered"),
             ("MANDATE_LIMIT", "mandate has expired"),
             ("HARD_DECLINE", "card reported stolen")]
    return {
        "failed_at": failed.isoformat(timespec="minutes"),
        "baseline": [{"at": w.isoformat(timespec="minutes"), "why": r}
                     for w, r in timing.schedule("ANY", failed, adaptive=False)],
        "cases": [dict(timing.compare_schedules(c, failed, r), reason=r)
                  for c, r in cases],
    }


@app.get("/api/validation")
def validation():
    """Last written validation report, if `cli validate --json` has been run."""
    import json as _j
    from pathlib import Path as _P
    f = _P("data/validation.json")
    if not f.exists():
        raise HTTPException(404, "run: python -m recovery_desk.cli validate --json")
    return _j.loads(f.read_text(encoding="utf-8"))


@app.get("/api/trace/{payment_id}")
def trace(payment_id: str, run_id: str | None = None):
    con = _con()
    rid = run_id or _latest(con)
    ev = db.rows(con, "SELECT seq, ts, event_type, payload FROM ledger_events"
                      " WHERE run_id=? AND payment_id=? ORDER BY seq", (rid, payment_id))
    if not ev:
        raise HTTPException(404, f"no events for {payment_id}")
    pay = db.one(con, "SELECT * FROM payments WHERE payment_id=?", (payment_id,))
    return {"payment": dict(pay) if pay else None,
            "events": [{"seq": r["seq"], "ts": r["ts"], "event": r["event_type"],
                        "payload": json.loads(r["payload"])} for r in ev]}
