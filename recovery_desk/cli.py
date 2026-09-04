"""Command line. `make demo` runs generate -> run -> report end to end."""
from __future__ import annotations
import argparse
import csv
import json
import sys

from . import db, generate, metrics, runner, uplift, validate, timing
from .config import RunConfig


def latest_run(con) -> str:
    r = db.one(con, "SELECT run_id FROM runs ORDER BY started_at DESC LIMIT 1")
    if not r:
        sys.exit("no runs yet -- try: make run")
    return r["run_id"]


def cmd_generate(a):
    h, b = generate.main(a.seed, a.history, a.batch)
    print(f"generated  history={h}  batch={b}  seed={a.seed}")


def cmd_run(a):
    con = db.connect(); db.init(con)
    cfg = RunConfig(seed=a.seed, control_frac=a.control_frac,
                    live_razorpay=a.live, use_llm=a.llm,
                    inject_channel_failure=not a.no_failures,
                    learner=a.learner,
                    adaptive_schedule=not a.fixed_schedule,
                    use_timing=not a.no_timing)
    rid = runner.run(con, cfg)
    print(f"run complete: {rid}")


def cmd_report(a):
    con = db.connect(); db.init(con)
    rid = a.run_id or latest_run(con)
    s = metrics.summarise(con, rid)
    print(metrics.format_report(s))
    if a.json:
        print(json.dumps(s, indent=2))
    if a.export:
        _export(con, rid)


def _export(con, run_id: str):
    with open("data/ledger.jsonl", "w", encoding="utf-8") as f:
        for r in db.rows(con, "SELECT * FROM ledger_events WHERE run_id=? ORDER BY seq",
                         (run_id,)):
            f.write(json.dumps({"seq": r["seq"], "ts": r["ts"],
                                "payment_id": r["payment_id"],
                                "event": r["event_type"],
                                "payload": json.loads(r["payload"])}) + "\n")
    rows = db.rows(con,
        "SELECT d.payment_id, d.arm, d.cause_pred, d.cause_source, d.p_hat,"
        " d.chosen_action, d.ev_paise, d.blocked, d.block_reason,"
        " o.recovered, p.amount_paise, p.method, p.failure_reason"
        " FROM decisions d JOIN payments p ON p.payment_id=d.payment_id"
        " LEFT JOIN outcomes o ON o.payment_id=d.payment_id AND o.run_id=d.run_id"
        " WHERE d.run_id=? ORDER BY d.payment_id", (run_id,))
    with open("data/decisions.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(rows[0].keys() if rows else [])
        for r in rows:
            w.writerow(list(r))
    with open("data/exceptions.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["payment_id", "reason", "detail"])
        for r in db.rows(con, "SELECT payment_id, reason, detail FROM exceptions"
                              " WHERE run_id=?", (run_id,)):
            w.writerow(list(r))
    print("exported  data/ledger.jsonl  data/decisions.csv  data/exceptions.csv")


def cmd_trace(a):
    con = db.connect(); db.init(con)
    rid = a.run_id or latest_run(con)
    rows = db.rows(con, "SELECT * FROM ledger_events WHERE run_id=? AND payment_id=?"
                        " ORDER BY seq", (rid, a.payment_id))
    if not rows:
        sys.exit(f"no ledger events for {a.payment_id} in {rid}")
    print(f"\n  TRACE  {a.payment_id}   run {rid}\n  " + "-" * 62)
    for r in rows:
        print(f"  {r['ts']}  {r['event_type']}")
        for k, v in json.loads(r["payload"]).items():
            print(f"      {k}: {v}")
    print()


def cmd_validate(a):
    from . import validate as _v
    r = _v.run(a.dataset, n=a.n, seed=a.seed)
    print(_v.format_report(r))
    if a.json:
        import json as _j
        with open("data/validation.json", "w", encoding="utf-8") as f:
            _j.dump(r, f, indent=2)
        print("wrote data/validation.json")


def cmd_learners(a):
    """Fit all estimators on the history corpus and report what is measured.

    This command deliberately asserts nothing in advance. On a large,
    balanced exploration log the estimators agree closely, and saying so is
    more useful than repeating a textbook warning the data does not support.
    """
    from .config import RunConfig, NONE
    con = db.connect(); db.init(con)
    cfg = RunConfig(seed=a.seed)
    _m, _stats, (X, A, Y) = runner.train_model(con, cfg)
    actions = sorted(set(A) - {NONE})
    rows = uplift.compare_learners(X, A, Y, actions)

    print()
    print(f"  ESTIMATOR COMPARISON   (history n={len(X):,})")
    print("  " + "-" * 64)
    print(f"  {'action':<20}{'S-learner':>13}{'T-learner':>13}{'X-learner':>13}")
    print("  " + "-" * 64)
    for r in rows:
        print(f"  {r['action']:<20}{r['s_mean_tau']:>13.4f}"
              f"{r['t_mean_tau']:>13.4f}{r['x_mean_tau']:>13.4f}")
    s_tot = sum(abs(r["s_mean_tau"]) for r in rows)
    t_tot = sum(abs(r["t_mean_tau"]) for r in rows)
    ratio = s_tot / t_tot if t_tot else float("nan")
    print("  " + "-" * 64)
    print(f"  total |uplift|      {s_tot:>13.4f}{t_tot:>13.4f}")
    print(f"  S/T ratio           {ratio:>13.3f}")

    print()
    if ratio > 0.95:
        print("  READ: at this sample size the three agree. The S-learner here")
        print("  carries an explicit action x cause interaction, so it CAN")
        print("  express heterogeneity -- the textbook shrinkage warning does")
        print("  not bind when the interaction is present and data is ample.")
    else:
        print(f"  READ: the S-learner recovers {ratio*100:.0f}% of the T-learner's")
        print("  total effect size. Shared regularisation across arms is pulling")
        print("  its estimates toward zero.")

    print()
    print("  WHERE IT DOES BREAK: shrink the training log and watch.")
    print("  " + "-" * 64)
    print(f"  {'n':>8}{'S total|tau|':>16}{'T total|tau|':>16}{'S/T':>10}")
    for r in uplift.sweep_n(X, A, Y, actions, seed=a.seed):
        st, tt, rr = r.get("s_total_abs_tau"), r.get("t_total_abs_tau"), r.get("s_over_t")
        print(f"  {r['n']:>8}{(st if st is not None else float('nan')):>16.4f}"
              f"{(tt if tt is not None else float('nan')):>16.4f}"
              f"{(rr if rr is not None else float('nan')):>10.3f}")
    print()
    print("  The sharper demonstration is in `cli validate`: an S-learner with")
    print("  treatment entering ADDITIVELY (no interactions) scores 0.13")
    print("  correlation with true uplift where the T-learner scores 0.88.")
    print("  S-learners do not fail because they are S-learners. They fail when")
    print("  the treatment term cannot express heterogeneity.")
    print()


def cmd_schedules(a):
    from datetime import datetime as _dt
    cases = [("ISSUER_TRANSIENT", "bank server was down"),
             ("CUSTOMER_FIXABLE", "insufficient funds in the account"),
             ("CUSTOMER_FIXABLE", "incorrect OTP entered"),
             ("MANDATE_LIMIT", "mandate has expired"),
             ("HARD_DECLINE", "card reported stolen")]
    failed = _dt(2026, 8, 20, 21, 30)
    print()
    print(f"  RETRY SCHEDULES  ---  failure at {failed:%a %d %b %H:%M}")
    print("  " + "-" * 74)
    print(f"  Razorpay documented baseline (fixed T+3, not configurable):")
    print("    " + ", ".join(w.strftime("%d %b %H:%M") for w, _ in
                             timing.schedule("ANY", failed, adaptive=False)))
    print()
    for cause, reason in cases:
        plan = timing.schedule(cause, failed, adaptive=True,
                               customer_visible=True, reason_text=reason)
        print(f"  {cause}  ({reason})")
        if not plan:
            print("    no attempts -- terminal cause, stop immediately")
        for w, why in plan:
            print(f"    {w:%d %b %H:%M}   {why}")
        print()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="recovery_desk")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate"); g.set_defaults(f=cmd_generate)
    g.add_argument("--seed", type=int, default=7)
    g.add_argument("--history", type=int, default=6000)
    g.add_argument("--batch", type=int, default=2000)

    r = sub.add_parser("run"); r.set_defaults(f=cmd_run)
    r.add_argument("--seed", type=int, default=7)
    r.add_argument("--control-frac", type=float, default=0.2)
    r.add_argument("--live", action="store_true", help="hit Razorpay TEST mode API")
    r.add_argument("--llm", action="store_true", help="enable LLM cause fallback")
    r.add_argument("--no-failures", action="store_true",
                   help="disable injected channel failures")
    r.add_argument("--learner", default="t", choices=["s", "t", "x"],
                   help="uplift estimator: s/t/x-learner (default t)")
    r.add_argument("--fixed-schedule", action="store_true",
                   help="use Razorpay's documented fixed T+3 cron instead of "
                        "cause-conditional timing (the baseline)")
    r.add_argument("--no-timing", action="store_true",
                   help="disable the timing term in the outcome model")

    p = sub.add_parser("report"); p.set_defaults(f=cmd_report)
    p.add_argument("--run-id"); p.add_argument("--json", action="store_true")
    p.add_argument("--export", action="store_true")

    t = sub.add_parser("trace"); t.set_defaults(f=cmd_trace)
    t.add_argument("payment_id"); t.add_argument("--run-id")

    v = sub.add_parser("validate", help="validate the uplift machinery on an RCT")
    v.set_defaults(f=cmd_validate)
    v.add_argument("--dataset", default="synthetic",
                   choices=["synthetic", "criteo", "hillstrom"])
    v.add_argument("--n", type=int, default=40000)
    v.add_argument("--seed", type=int, default=7)
    v.add_argument("--json", action="store_true")

    lr = sub.add_parser("learners", help="S vs T vs X shrinkage comparison")
    lr.set_defaults(f=cmd_learners)
    lr.add_argument("--seed", type=int, default=7)

    sc = sub.add_parser("schedules", help="adaptive vs fixed T+3, side by side")
    sc.set_defaults(f=cmd_schedules)

    a = ap.parse_args(argv)
    a.f(a)


if __name__ == "__main__":
    main()
