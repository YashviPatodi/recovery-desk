"""Export what the website needs: the fitted uplift model as plain numbers, the
recorded batch, and the T+3 baseline re-run on the same payments.

Works on a temporary copy of data/recovery.db, so the committed database is
never modified. Fails if the headline it reproduces is not the published one.
"""
import json, os, random, shutil, sys, tempfile
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "site" / "public" / "data"
sys.path.insert(0, str(ROOT))
work = Path(tempfile.mkdtemp(prefix="recovery-desk-"))
(work / "data").mkdir()
shutil.copy(ROOT / "data" / "recovery.db", work / "data" / "recovery.db")
os.chdir(work)                       # the runner saves its model relative to cwd
os.environ["RD_DB"] = str(work / "data" / "recovery.db")

import numpy as np  # noqa: E402
from recovery_desk import db, evaluation, metrics, outcomes, runner, validate  # noqa: E402
from recovery_desk.config import CONTACT_ACTIONS, FATIGUE_DECAY, MAX_CONTACTS_PER_CUSTOMER_WEEK, RunConfig  # noqa: E402
from recovery_desk.uplift import CAT, NUM  # noqa: E402

con = db.connect()
PUBLISHED = db.one(con, "SELECT run_id FROM runs ORDER BY started_at DESC LIMIT 1")["run_id"]

# ------------------------------------------------------------------ model
model, stats, _ = runner.train_model(con, RunConfig())


def arm_json(action, arm):
    out = {"n": arm.n, "trust": model.shrinkage(action), "rate": arm.fallback_rate}
    if arm.model is None:
        return out
    pre, m = arm.model.named_steps["pre"], arm.model.named_steps["m"]
    coef = m.coef_[0].tolist()
    out["intercept"], out["cat"], i = float(m.intercept_[0]), {}, 0
    for name, cats in zip(CAT, pre.named_transformers_["cat"].categories_):
        out["cat"][name] = {c: coef[i + j] for j, c in enumerate(cats)}
        i += len(cats)
    sc = pre.named_transformers_["num"]
    out["num"] = {n: [coef[i + j], float(sc.mean_[j]), float(sc.scale_[j])]
                  for j, n in enumerate(NUM)}
    return out


model_json = {"arms": {a: arm_json(a, arm) for a, arm in model.arms.items()},
              "n_history": stats["n_history"]}

# ------------------------------------------------------------ both schedules
fixed_run = runner.run(con, RunConfig(adaptive_schedule=False))
summary = {"adaptive": metrics.summarise(con, PUBLISHED), "fixed": metrics.summarise(con, fixed_run)}
assert round(summary["adaptive"]["incremental_rupees"]) == 407513
assert round(summary["fixed"]["incremental_rupees"]) == 249788, summary["fixed"]["incremental_rupees"]


def rows(run_id):
    return db.rows(con, """
        SELECT d.*, p.*, g.true_cause, g.organic_p, o.recovered, o.attempts_used, o.via_action
        FROM decisions d JOIN payments p USING (payment_id) JOIN ground_truth g USING (payment_id)
        JOIN outcomes o ON o.run_id = d.run_id AND o.payment_id = d.payment_id
        WHERE d.run_id = ? ORDER BY d.payment_id""", (run_id,))


def replay(records, roll):
    """The execution loop in runner._play, without the database.

    `roll(payment_id)` gives a payment's random stream. Returns what each
    payment did, and its chance of recovery given the messages everyone else
    received. A payment's own later attempts are followed to the end of the
    plan even after it pays, since their odds are part of that chance.
    """
    week, inbox, state, due = timedelta(days=7), defaultdict(list), {}, []
    for r in records:
        rng = roll(r["payment_id"])
        state[r["payment_id"]] = {"r": r, "rng": rng, "organic": rng.random() < r["organic_p"], "won": 0,
                                  "fired": [], "late": [], "miss": 1 - r["organic_p"], "stop": False}
        due += [(at, r["payment_id"], i, odds) for i, (at, odds) in enumerate(attempts(r))]
    for at, pid, i, odds in sorted(due):
        c = state[pid]
        r, contact = c["r"], c["r"]["chosen_action"] in CONTACT_ACTIONS
        if c["stop"]:
            continue
        others = sum(who != pid and at - t <= week for t, who in inbox[r["customer_id"]])
        own = sum(at - t <= week for t in c["fired"] + c["late"]) if contact else 0
        dead = r["stop_reason"] == "channel_dead_letter" and r["stopped_at_attempt"] == i + 1
        if dead or (contact and others + own >= MAX_CONTACTS_PER_CUSTOMER_WEEK):
            c["stop"] = True
            continue
        p = min(0.97, odds * FATIGUE_DECAY ** (others + len(c["fired"]) + len(c["late"])))
        c["miss"] *= 1 - p
        if c["won"]:
            c["late"].append(at)
            continue
        c["fired"].append(at)
        if contact:
            inbox[r["customer_id"]].append((at, pid))
        if not c["organic"] and c["rng"].random() < p:
            c["won"] = len(c["fired"])
    return state


ODDS = {}


def attempts(r):
    """(when, chance of working before fatigue) for each planned attempt."""
    key = r["run_id"], r["payment_id"]
    if key not in ODDS:
        failed = datetime.fromisoformat(r["failed_at"])
        ODDS[key] = [(at, outcomes.attempt_odds(r["true_cause"], r["chosen_action"], 0, at, failed, r["failure_reason"]))
                     for at in (datetime.fromisoformat(s["at"]) for s in json.loads(r["schedule"]))]
    return ODDS[key]


def true_odds(records, runs=120):
    """P(recovered) for each payment, averaged over many replays of the batch."""
    exact = replay(records, lambda pid: random.Random(f"{RunConfig().seed + 777}:{pid}"))
    for r in records:
        c = exact[r["payment_id"]]
        assert (len(c["fired"]), int(c["organic"] or c["won"] > 0)) == (r["attempts_fired"], r["recovered"]), \
            f"replay disagrees with the engine on {r['payment_id']}"
    total = defaultdict(float)
    for k in range(runs):
        for pid, c in replay(records, lambda pid: random.Random(f"replay:{k}:{pid}")).items():
            total[pid] += 1 - c["miss"]
    return {pid: t / runs for pid, t in total.items()}


adaptive, fixed = [dict(r) for r in rows(PUBLISHED)], [dict(r) for r in rows(fixed_run)]
odds_a, odds_f = true_odds(adaptive), true_odds(fixed)
whys, drift = [], {}
payments = []
for a, f in zip(adaptive, fixed):
    assert a["payment_id"] == f["payment_id"] and a["arm"] == f["arm"]
    alts = {k: v for k, v in json.loads(a["alternatives"]).items() if isinstance(v, dict) and k != "NONE"}
    for k, v in alts.items():
        drift.setdefault(k, []).append((runner._features(dict(a), a["cause_pred"], 0), v["tau"]))
    plan = []
    for s in json.loads(a["schedule"]):
        if s["why"] not in whys:
            whys.append(s["why"])
        plan.append([s["at"][:16], whys.index(s["why"])])
    payments.append({
        "id": a["payment_id"], "customer": a["customer_id"], "amount": a["amount_paise"],
        "method": a["method"], "tier": a["tier"], "sub": a["is_subscription"],
        "reason": a["failure_reason"], "failed": a["failed_at"][:16], "try": a["attempt_no"],
        "optedOut": a["opted_out"], "prior": [a["prior_failures"], a["prior_successes"]], "arm": a["arm"], "cause": a["cause_pred"], "rule": a["cause_source"],
        "trueCause": a["true_cause"], "p": round(a["p_hat"], 4), "action": a["chosen_action"],
        "alts": [[k, v["tau"], v["attempts"], round(v["delta_ev_paise"])] for k, v in alts.items()],
        "blocked": a["block_reason"], "plan": plan, "sent": a["attempts_fired"], "stopped": a["stop_reason"],
        "recovered": a["recovered"], "used": a["attempts_used"], "via": a["via_action"],
        "p0": round(a["organic_p"], 5), "pa": round(odds_a[a["payment_id"]], 5), "pf": round(odds_f[a["payment_id"]], 5)})
worst = max(float(np.abs(model.tau([f for f, _ in v], k) - np.array([t for _, t in v])).max()) for k, v in drift.items())
assert worst < 0.001, f"model no longer matches the recorded decisions: {worst}"

assert summary["adaptive"]["customers_over_weekly_cap"] == summary["fixed"]["customers_over_weekly_cap"] == 0
scored = [r for r in adaptive if r["tau_hat"] is not None]
deciles = evaluation.decile_table(
    np.array([r["recovered"] for r in scored], float),
    np.array([r["arm"] == "treated" for r in scored], int),
    np.array([r["tau_hat"] for r in scored], float), bins=10)
rct = validate.run()

silent = [r for r in adaptive if r["chosen_action"] == "RETRY_SAME_RAIL"]
messaged = [r for r in adaptive if r["chosen_action"] in CONTACT_ACTIONS and r["recovered"]]
keep = ("n_treated", "n_control", "treated_recovery_rate", "control_recovery_rate", "lift_pp", "lift_ci_pp",
        "treated_failed_volume_rupees", "gross_recovered_rupees", "counterfactual_rupees", "incremental_rupees",
        "incremental_ci_rupees", "contacts_sent", "actions_executed", "block_reasons", "action_mix",
        "cause_accuracy_batch", "dead_lettered")
results = {"adaptive": {k: summary["adaptive"][k] for k in keep}, "fixed": {k: summary["fixed"][k] for k in keep},
           "deciles": deciles,
           "rct": {k: rct[k] for k in ("n_total", "n_test", "true_ate")} | {"models": [
               {"label": m["label"], "u10": m["uplift_at_10"], "corr": m.get("corr_with_true_tau")} for m in rct["models"]]},
           "caveats": {
               "silent": {"all": len(silent), "oneOff": sum(not r["is_subscription"] for r in silent)},
               "capped": summary["adaptive"]["stopped_plans"]["contact_cap"],
               "customers": summary["adaptive"]["customers_contacted"],
               "toSelfPayers": sum(r["attempts_fired"] for r in messaged if not r["via_action"])}}

OUT.mkdir(parents=True, exist_ok=True)


def dump(name, data):
    (OUT / name).write_text(json.dumps(data, separators=(",", ":"), default=float), encoding="utf-8")


dump("model.json", model_json)
dump("batch.json", {"whys": whys, "payments": payments})
dump("results.json", results)


# what the parity fixture needs, so that it does not have to train or run again
import joblib  # noqa: E402
cache = ROOT / "site" / ".cache"
cache.mkdir(exist_ok=True)
joblib.dump({"model": model, "plans": [
    [r["true_cause"], r["failed_at"], r["failure_reason"], [s["at"] for s in json.loads(r["schedule"])]]
    for r in adaptive[:900] + fixed[:900]]}, cache / "export.joblib")
con.close()
os.chdir(ROOT)
shutil.rmtree(work, ignore_errors=True)
value = {k: sum((p[k] - p["p0"]) * p["amount"] for p in payments if p["arm"] == "treated") / 100 for k in ("pa", "pf")}
print(f"ok: {len(payments)} payments, model drift {worst:.6f}, value with luck removed: "
      f"Rs {value['pa']:,.0f} by cause, Rs {value['pf']:,.0f} fixed")
