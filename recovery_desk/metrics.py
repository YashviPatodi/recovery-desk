"""Measurement.

The headline is INCREMENTAL recovery: treated minus control. Gross recovery
is reported alongside it, clearly labelled, because it is the number everyone
else will quote and the gap between the two is the point.

The confidence interval is a bootstrap over payments rather than a normal
approximation, because rupee-weighted recovery is heavily skewed by a few
large tickets and the normal approximation understates the interval badly.
"""
from __future__ import annotations
import json
import random
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import mean

from . import db
from .config import CONTACT_ACTIONS, MAX_CONTACTS_PER_CUSTOMER_WEEK


def _arm_rows(con, run_id: str, arm: str):
    return db.rows(con, "SELECT * FROM outcomes WHERE run_id=? AND arm=?",
                   (run_id, arm))


def weekly_cap(con, run_id: str) -> tuple[int, int]:
    """(customers contacted, customers who got more than the cap in any seven
    days), counted from what was sent rather than from what the gate decided.
    A gate cannot be the evidence that the gate works."""
    sent = defaultdict(list)
    for r in db.rows(con, "SELECT customer_id, ts FROM contacts WHERE run_id=?"
                          " ORDER BY ts", (run_id,)):
        sent[r["customer_id"]].append(datetime.fromisoformat(r["ts"]))
    cap, week = MAX_CONTACTS_PER_CUSTOMER_WEEK, timedelta(days=7)
    return len(sent), sum(any(later - first < week for first, later in
                              zip(ts, ts[cap:])) for ts in sent.values())


def summarise(con, run_id: str, n_boot: int = 2000, seed: int = 7) -> dict:
    treated = _arm_rows(con, run_id, "treated")
    control = _arm_rows(con, run_id, "control")
    if not treated or not control:
        raise RuntimeError("run has no arms; did the batch complete?")

    def rate(rows):
        return sum(r["recovered"] for r in rows) / len(rows)

    def rupees(rows):
        return sum(r["recovered"] * r["amount_paise"] for r in rows) / 100.0

    def value_rate(rows):
        tot = sum(r["amount_paise"] for r in rows)
        return (sum(r["recovered"] * r["amount_paise"] for r in rows) / tot) if tot else 0.0

    t_rate, c_rate = rate(treated), rate(control)
    t_vr, c_vr = value_rate(treated), value_rate(control)
    treated_volume = sum(r["amount_paise"] for r in treated) / 100.0

    # Incremental rupees: apply the control arm's value-recovery rate to the
    # treated arm's volume to get the counterfactual, then subtract.
    counterfactual = treated_volume * c_vr
    actual = rupees(treated)
    incremental = actual - counterfactual

    # ---- bootstrap over both arms -------------------------------------
    rng = random.Random(seed)
    t_pairs = [(r["recovered"], r["amount_paise"]) for r in treated]
    c_pairs = [(r["recovered"], r["amount_paise"]) for r in control]
    diffs, inc_rs = [], []
    for _ in range(n_boot):
        ts = [t_pairs[rng.randrange(len(t_pairs))] for _ in range(len(t_pairs))]
        cs = [c_pairs[rng.randrange(len(c_pairs))] for _ in range(len(c_pairs))]
        tr = sum(a for a, _ in ts) / len(ts)
        cr = sum(a for a, _ in cs) / len(cs)
        diffs.append(tr - cr)
        tvol = sum(b for _, b in ts)
        cvr = (sum(a * b for a, b in cs) / sum(b for _, b in cs)) if sum(b for _, b in cs) else 0
        inc_rs.append((sum(a * b for a, b in ts) - tvol * cvr) / 100.0)
    diffs.sort(); inc_rs.sort()
    lo, hi = diffs[int(.025 * n_boot)], diffs[int(.975 * n_boot)]
    rlo, rhi = inc_rs[int(.025 * n_boot)], inc_rs[int(.975 * n_boot)]

    # ---- cost side -----------------------------------------------------
    # Distinguish "actions executed" from "customer contacts". A retry costs
    # 50 paise of compute and annoys nobody; a WhatsApp costs money and
    # goodwill. Reporting them as one number would flatter the cost side.
    q = ",".join("?" * len(CONTACT_ACTIONS))
    sent = db.one(con, "SELECT COUNT(*) n FROM outbox WHERE run_id=? AND status='sent'",
                  (run_id,))["n"]
    contacts = db.one(con,
        f"SELECT COUNT(*) n FROM outbox WHERE run_id=? AND status='sent'"
        f" AND action_type IN ({q})",
        (run_id, *sorted(CONTACT_ACTIONS)))["n"]
    dead = db.one(con, "SELECT COUNT(*) n FROM outbox WHERE run_id=? AND status='dead'",
                  (run_id,))["n"]
    blocked = db.one(con, "SELECT COUNT(*) n FROM decisions WHERE run_id=? AND blocked=1",
                     (run_id,))["n"]
    block_reasons = {r["block_reason"]: r["n"] for r in db.rows(
        con, "SELECT block_reason, COUNT(*) n FROM decisions WHERE run_id=? AND"
             " blocked=1 GROUP BY block_reason", (run_id,))}
    exceptions = db.one(con, "SELECT COUNT(*) n FROM exceptions WHERE run_id=?",
                        (run_id,))["n"]
    action_mix = {r["chosen_action"]: r["n"] for r in db.rows(
        con, "SELECT chosen_action, COUNT(*) n FROM decisions WHERE run_id=?"
             " AND arm='treated' GROUP BY chosen_action ORDER BY n DESC", (run_id,))}

    n_recovered_treated = sum(r["recovered"] for r in treated)
    attempts_total = db.one(con, "SELECT COALESCE(SUM(attempts_used),0) n FROM"
                                 " outcomes WHERE run_id=? AND arm='treated'",
                            (run_id,))["n"]
    stopped = {r["stop_reason"]: r["n"] for r in db.rows(
        con, "SELECT stop_reason, COUNT(*) n FROM decisions WHERE run_id=? AND"
             " stop_reason IS NOT NULL GROUP BY stop_reason", (run_id,))}
    contacted, over_cap = weekly_cap(con, run_id)
    run = db.one(con, "SELECT halted, halt_reason FROM runs WHERE run_id=?", (run_id,))

    cause_acc = learner = None
    adaptive_schedule = None
    for r in db.rows(con, "SELECT payload FROM ledger_events WHERE run_id=?"
                          " AND event_type='run.finished'", (run_id,)):
        pl = json.loads(r["payload"])
        cause_acc = pl.get("cause_accuracy_batch")
        learner = pl.get("learner")
        adaptive_schedule = pl.get("adaptive_schedule")

    return {
        "run_id": run_id,
        "n_treated": len(treated), "n_control": len(control),
        "treated_recovery_rate": t_rate, "control_recovery_rate": c_rate,
        "lift_pp": (t_rate - c_rate) * 100,
        "lift_ci_pp": [lo * 100, hi * 100],
        "treated_failed_volume_rupees": treated_volume,
        "gross_recovered_rupees": actual,
        "counterfactual_rupees": counterfactual,
        "incremental_rupees": incremental,
        "incremental_ci_rupees": [rlo, rhi],
        "actions_executed": sent, "contacts_sent": contacts,
        "dead_lettered": dead,
        "contacts_per_recovery": (contacts / n_recovered_treated) if n_recovered_treated else None,
        "rupees_per_contact": (incremental / contacts) if contacts else None,
        "blocked_actions": blocked, "block_reasons": block_reasons,
        "stopped_plans": stopped, "customers_contacted": contacted,
        "customers_over_weekly_cap": over_cap,
        "exceptions": exceptions, "action_mix": action_mix,
        "cause_accuracy_batch": cause_acc,
        "attempts_total": int(attempts_total),
        "learner": learner, "adaptive_schedule": adaptive_schedule,
        "halted": bool(run["halted"]), "halt_reason": run["halt_reason"],
        "significant": lo > 0,
    }


def format_report(s: dict) -> str:
    def r(x):
        return f"Rs {x:,.0f}"
    L = []
    A = L.append
    A("")
    A("  RECOVERY DESK  ---  batch report")
    A("  " + "-" * 62)
    A(f"  run                {s['run_id']}")
    A(f"  estimator          {s.get('learner') or 'n/a'}"
      f"   schedule: {'adaptive (cause-conditional)' if s.get('adaptive_schedule') else 'fixed T+3'}")
    A(f"  arms               {s['n_treated']} treated / {s['n_control']} control")
    A(f"  failed volume      {r(s['treated_failed_volume_rupees'])} (treated arm)")
    A("")
    A("  THE HEADLINE")
    A(f"  incremental        {r(s['incremental_rupees'])}"
      f"   95% CI [{r(s['incremental_ci_rupees'][0])}, {r(s['incremental_ci_rupees'][1])}]")
    A(f"  lift               {s['lift_pp']:+.2f} pp"
      f"   95% CI [{s['lift_ci_pp'][0]:+.2f}, {s['lift_ci_pp'][1]:+.2f}]")
    A(f"  significant        {'yes' if s['significant'] else 'NO - CI crosses zero'}")
    A("")
    A("  FOR CONTRAST, the number everyone else reports")
    A(f"  gross recovered    {r(s['gross_recovered_rupees'])}"
      f"  ({s['treated_recovery_rate']*100:.1f}% of treated payments)")
    A(f"  of which counterfactual (would have recovered anyway): "
      f"{r(s['counterfactual_rupees'])}")
    A(f"  control arm        {s['control_recovery_rate']*100:.1f}% recovered with no contact")
    A("")
    A("  COST AND CONTROLS")
    A(f"  actions executed   {s['actions_executed']}  (retries + contacts)")
    A(f"  attempts run       {s['attempts_total']}  (scheduled retries within actions)")
    A(f"  customer contacts  {s['contacts_sent']}  (the ones that cost goodwill)")
    mpr = s['contacts_per_recovery']
    A(f"  contacts/recovery  {mpr:.2f}" if mpr else "  contacts/recovery  n/a")
    rpm = s['rupees_per_contact']
    A(f"  incremental/contact {r(rpm)}" if rpm else "  incremental/contact n/a")
    A(f"  blocked by gates   {s['blocked_actions']}  {s['block_reasons']}")
    A(f"  plans cut short    {sum(s['stopped_plans'].values())}  {s['stopped_plans']}")
    A(f"  over weekly cap    {s['customers_over_weekly_cap']} of "
      f"{s['customers_contacted']} customers contacted")
    A(f"  dead-lettered      {s['dead_lettered']}")
    A(f"  exceptions         {s['exceptions']}")
    ca = s['cause_accuracy_batch']
    A(f"  cause accuracy     {ca*100:.1f}%" if ca else "  cause accuracy     n/a")
    if s["halted"]:
        A(f"  !! HALTED          {s['halt_reason']}")
    A("")
    A("  ACTION MIX (treated arm)")
    for a, n in s["action_mix"].items():
        A(f"    {a:<20} {n}")
    A("")
    return "\n".join(L)
