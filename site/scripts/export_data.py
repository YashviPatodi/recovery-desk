"""Export what the website needs: the fitted uplift model as plain numbers, the
recorded batch, and the T+3 baseline re-run on the same payments.

Works on a temporary copy of data/recovery.db, so the committed database is
never modified. Fails if the headline it reproduces is not the published one.
"""
import json, os, shutil, sys, tempfile
from datetime import datetime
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
from recovery_desk.config import CONTACT_ACTIONS, FATIGUE_DECAY, RunConfig  # noqa: E402
from recovery_desk.uplift import CAT, NUM  # noqa: E402

PUBLISHED = "run_20260904065438_e9abea"
con = db.connect()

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
assert round(summary["adaptive"]["incremental_rupees"]) == 300688
assert round(summary["fixed"]["incremental_rupees"]) == 173506, summary["fixed"]["incremental_rupees"]


def rows(run_id):
    return db.rows(con, """
        SELECT d.*, p.*, g.true_cause, g.organic_p, o.recovered, o.attempts_used, o.via_action
        FROM decisions d JOIN payments p USING (payment_id) JOIN ground_truth g USING (payment_id)
        JOIN outcomes o ON o.run_id = d.run_id AND o.payment_id = d.payment_id
        WHERE d.run_id = ? ORDER BY d.payment_id""", (run_id,))


def true_odds(r):
    """P(recovered) under the simulator's own rules for the attempts really sent."""
    miss = 1 - r["organic_p"]
    failed = datetime.fromisoformat(r["failed_at"])
    effect = outcomes.UPLIFT.get(r["true_cause"], {}).get(r["chosen_action"], 0.0)
    for i, a in enumerate(json.loads(r["schedule"])[:r["attempts_fired"]]):
        m = outcomes.timing_multiplier(r["true_cause"], datetime.fromisoformat(a["at"]), failed, r["failure_reason"])
        miss *= 1 - min(0.97, max(0.0, effect * FATIGUE_DECAY ** i * m))
    return 1 - miss


adaptive, fixed = rows(PUBLISHED), rows(fixed_run)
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
        "p0": round(a["organic_p"], 5), "pa": round(true_odds(a), 5), "pf": round(true_odds(f), 5)})
worst = max(float(np.abs(model.tau([f for f, _ in v], k) - np.array([t for _, t in v])).max()) for k, v in drift.items())
assert worst < 0.001, f"model no longer matches the recorded decisions: {worst}"

# ------------------------------------------------- weekly cap across payments
sends = {}
for r in adaptive:
    if r["chosen_action"] in CONTACT_ACTIONS:
        for s in json.loads(r["schedule"])[:r["attempts_fired"]]:
            sends.setdefault(r["customer_id"], []).append(datetime.fromisoformat(s["at"]))
over = sum(any(sum(0 <= (t - u).total_seconds() < 7 * 86400 for u in ts) > 3 for t in ts) for ts in sends.values())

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
           "cap": {"customers": len(sends), "over": over},
           "caveats": {
               "silent": {"all": len(silent), "oneOff": sum(not r["is_subscription"] for r in silent)},
               "late": {"afterPaying": sum(r["attempts_fired"] - r["attempts_used"] for r in messaged if r["via_action"]),
                        "toSelfPayers": sum(r["attempts_fired"] for r in messaged if not r["via_action"])}}}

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
print(f"ok: {len(payments)} payments, model drift {worst:.6f}, {over} of {len(sends)} customers over the weekly cap")
