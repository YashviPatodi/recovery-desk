"""Record what the Python engine answers, so tests can hold the JavaScript port to it.
Run after export_data.py, which leaves the trained model in site/.cache."""
import json, random, sqlite3, sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import joblib  # noqa: E402
from recovery_desk import diagnose, explain, generate, outcomes  # noqa: E402

cached = joblib.load(ROOT / "site" / ".cache" / "export.joblib")
model = cached["model"]
rng = random.Random(11)
reasons = [f[1] for f in generate.FAILURE_CATALOG] + ["", "ERR_204: unable to process"]
cases = []
for _ in range(600):
    reason = rng.choice(reasons)
    kw = dict(amount_paise=rng.choice([4900, 18000, 49900, 499900, 500000, 1500000, rng.randrange(100, 8_000_000)]),
              cause=diagnose.classify("", reason)[0] if rng.random() < .7 else rng.choice(list(explain.CAUSE_LABEL)),
              method=rng.choice(["upi", "card", "netbanking", "wallet"]), tier=rng.choice(["metro", "tier2", "tier3"]),
              is_subscription=rng.randrange(2), hour=rng.randrange(24), attempt_no=rng.choice([1, 1, 2, 3, 4]),
              prior_failures=rng.randrange(5), prior_successes=rng.choice([0, 1, 2, 5, 12]),
              prior_contacts=rng.randrange(5), opted_out=int(rng.random() < .2), reason_text=reason,
              adaptive=rng.random() < .7)
    at = datetime(2026, rng.randrange(1, 13), rng.randrange(1, 29), 0, rng.randrange(60))
    e = explain.explain(model, failed_at=at, **kw)
    cases.append({"in": kw | {"failed_at": at.isoformat(timespec="minutes")},
                  "chosen": e["chosen"]["action"], "break_even": e["break_even_rupees"],
                  "blocked": e["best_blocked"] and e["best_blocked"]["action"], "p": e["baseline"]["p_control"],
                  "options": [{k: o[k] for k in ("action", "tau", "attempts", "cost_paise", "ev_paise", "allowed", "block_reason", "trust")}
                              | {"gates": [[g["gate"], g["passed"]] for g in o["gates"]],
                                 "schedule": [[s["at"], s["why"]] for s in o["schedule"]]} for o in e["options"]]})
con = sqlite3.connect(f"file:{(ROOT / 'data' / 'recovery.db').as_posix()}?mode=ro", uri=True)
seen = sorted(r[0] for r in con.execute("SELECT DISTINCT failure_reason FROM payments"))
con.close()
timing_cases = [[cause, at, failed, reason, outcomes.timing_multiplier(
    cause, datetime.fromisoformat(at), datetime.fromisoformat(failed), reason)]
    for cause, failed, reason, plan in cached["plans"] for at in plan]
fx = ROOT / "site" / "tests" / "fixtures"
fx.mkdir(parents=True, exist_ok=True)
(fx / "parity.json").write_text(json.dumps({"cases": cases, "timing": timing_cases,
    "reasons": [[r, *diagnose.classify("", r)] for r in seen]}), encoding="utf-8")
print(f"ok: {len(cases)} decisions, {len(timing_cases)} timings, {len(seen)} messages")
