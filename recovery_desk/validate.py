"""Validation harness: does the uplift machinery work on data we did not write?

This exists to answer the sharpest possible question about this project --
"your payments numbers come from your own simulator, so why should I believe
any of it?" -- with something better than assurance.

Two things are demonstrated, and they are different:

  1. RECOVERY. On the synthetic RCT the true individual effect is known, so
     the estimate can be compared against it directly: correlation with true
     tau, and estimated ATE against the true ATE. A response model fails this
     badly while still looking fine on AUC, which is the point.

  2. RANKING. On any RCT, real or synthetic, the Qini curve and AUUC measure
     whether the model's ordering beats targeting at random. This is the
     comparison that transfers to the payments problem, where the true effect
     is never observable.

Run offline: `python -m recovery_desk.cli validate`
Run on real randomised data: `python -m recovery_desk.cli validate --dataset criteo`
"""
from __future__ import annotations

import numpy as np
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler

from . import datasets, evaluation


def _fit_two_model(Xtr, ttr, ytr):
    """T-learner on dense arrays: one outcome model per arm."""
    sc = StandardScaler().fit(Xtr)
    Z = sc.transform(Xtr)
    m1 = LogisticRegression(max_iter=2000).fit(Z[ttr == 1], ytr[ttr == 1])
    m0 = LogisticRegression(max_iter=2000).fit(Z[ttr == 0], ytr[ttr == 0])
    return lambda X: (m1.predict_proba(sc.transform(X))[:, 1]
                      - m0.predict_proba(sc.transform(X))[:, 1])


def _fit_x_learner(Xtr, ttr, ytr):
    sc = StandardScaler().fit(Xtr)
    Z = sc.transform(Xtr)
    m1 = LogisticRegression(max_iter=2000).fit(Z[ttr == 1], ytr[ttr == 1])
    m0 = LogisticRegression(max_iter=2000).fit(Z[ttr == 0], ytr[ttr == 0])
    d1 = ytr[ttr == 1] - m0.predict_proba(Z[ttr == 1])[:, 1]
    d0 = m1.predict_proba(Z[ttr == 0])[:, 1] - ytr[ttr == 0]
    t1 = Ridge(alpha=1.0).fit(Z[ttr == 1], d1)
    t0 = Ridge(alpha=1.0).fit(Z[ttr == 0], d0)
    g = float(ttr.mean())
    return lambda X: (g * t0.predict(sc.transform(X))
                      + (1 - g) * t1.predict(sc.transform(X)))


def _fit_response(Xtr, ttr, ytr):
    """The naive baseline: predict who converts, ignore treatment entirely.
    Included because it is what most systems actually do, and showing it lose
    on Qini while winning on AUC is the clearest possible demonstration of
    why uplift is a different problem."""
    sc = StandardScaler().fit(Xtr)
    m = LogisticRegression(max_iter=2000).fit(sc.transform(Xtr), ytr)
    return lambda X: m.predict_proba(sc.transform(X))[:, 1]


def _fit_s_learner(Xtr, ttr, ytr):
    """S-learner, treatment appended as a single column and nothing else.

    This is the version people write by default, and it CANNOT represent a
    heterogeneous effect: with treatment entering additively, the estimated
    uplift is the same constant for everyone, so its ranking is driven purely
    by the baseline. It scores near-random on Qini while looking fine on AUC.
    """
    sc = StandardScaler().fit(Xtr)
    Z = np.c_[sc.transform(Xtr), ttr]
    m = LogisticRegression(max_iter=2000).fit(Z, ytr)

    def f(X):
        Zs = sc.transform(X)
        p1 = m.predict_proba(np.c_[Zs, np.ones(len(X))])[:, 1]
        p0 = m.predict_proba(np.c_[Zs, np.zeros(len(X))])[:, 1]
        return p1 - p0
    return f


def _fit_s_learner_interactions(Xtr, ttr, ytr):
    """S-learner WITH treatment x feature interactions.

    Included to isolate the mechanism. The naive S-learner does not fail
    because it is an S-learner; it fails because an additive treatment term
    cannot express heterogeneity. Give it the interactions and it recovers
    most of the T-learner's performance -- which is the honest finding, and
    a more useful one than "S-learners are bad".
    """
    sc = StandardScaler().fit(Xtr)

    def design(Z, t):
        t = t.reshape(-1, 1)
        return np.c_[Z, t, Z * t]

    m = LogisticRegression(max_iter=3000).fit(
        design(sc.transform(Xtr), ttr.astype(float)), ytr)

    def f(X):
        Zs = sc.transform(X)
        p1 = m.predict_proba(design(Zs, np.ones(len(X))))[:, 1]
        p0 = m.predict_proba(design(Zs, np.zeros(len(X))))[:, 1]
        return p1 - p0
    return f


# `estimates_effect` marks models whose score IS an effect estimate, so an
# ATE error is meaningful for them. The response model outputs P(convert),
# not an effect, so comparing its mean to the true ATE would be a category
# error -- its ranking is still scored, which is the fair comparison.
MODELS = {
    "response (naive)": (_fit_response, False),
    "S-learner (naive)": (_fit_s_learner, True),
    "S-learner (+interact)": (_fit_s_learner_interactions, True),
    "T-learner": (_fit_two_model, True),
    "X-learner": (_fit_x_learner, True),
}


def run(dataset: str = "synthetic", n: int = 40000, seed: int = 7,
        test_frac: float = 0.35) -> dict:
    d = datasets.load(dataset, n=n, seed=seed)
    idx = np.arange(len(d.y))
    tr, te = train_test_split(idx, test_size=test_frac, random_state=seed,
                              stratify=d.treatment)

    Xtr, ttr, ytr = d.X[tr], d.treatment[tr], d.y[tr]
    Xte, tte, yte = d.X[te], d.treatment[te], d.y[te]

    results = []
    for name, (fit, estimates_effect) in MODELS.items():
        scorer = fit(Xtr, ttr, ytr)
        s = scorer(Xte)
        row = evaluation.summarise(yte, tte, s, label=name)
        if d.true_tau is not None:
            true_te = d.true_tau[te]
            # Ranking quality is comparable for every model.
            row["corr_with_true_tau"] = float(np.corrcoef(s, true_te)[0, 1])
            if estimates_effect:
                row["est_ate"] = float(np.mean(s))
                row["true_ate"] = float(np.mean(true_te))
                row["ate_error"] = row["est_ate"] - row["true_ate"]
        results.append(row)

    # random targeting, as the floor everything must clear
    rng = np.random.default_rng(seed)
    results.append(evaluation.summarise(yte, tte, rng.random(len(yte)),
                                        label="random targeting"))

    return {"dataset": d.name, "citation": d.citation,
            "n_total": int(len(d.y)), "n_test": int(len(te)),
            "observed_ate": d.ate,
            "true_ate": float(np.mean(d.true_tau)) if d.true_tau is not None else None,
            "models": results}


def format_report(r: dict) -> str:
    L, A = [], None
    A = L.append
    A("")
    A(f"  UPLIFT VALIDATION  ---  dataset: {r['dataset']}")
    A("  " + "-" * 72)
    A(f"  rows {r['n_total']:,}   test {r['n_test']:,}   "
      f"observed ATE {r['observed_ate']:+.4f}"
      + (f"   true ATE {r['true_ate']:+.4f}" if r["true_ate"] is not None else ""))
    A("")
    has_truth = any("corr_with_true_tau" in m for m in r["models"])
    if has_truth:
        A(f"  {'model':<22} {'AUUC':>9} {'Qini':>7} {'u@10%':>8} {'u@30%':>8}"
          f" {'corr(tau)':>10} {'ATE err':>9}")
    else:
        A(f"  {'model':<22} {'AUUC':>9} {'Qini':>7} {'u@10%':>8} {'u@30%':>8}")
    A("  " + "-" * 72)
    for m in r["models"]:
        def _n(v, w, p=4):
            return f"{v:>{w}.{p}f}" if isinstance(v, (int, float)) else f"{'n/a':>{w}}"
        line = (f"  {m['label']:<22} {_n(m['auuc'], 9)} "
                f"{_n(m['qini_coefficient'], 7, 3)} "
                f"{_n(m['uplift_at_10'], 8)} {_n(m['uplift_at_30'], 8)}")
        if has_truth and "corr_with_true_tau" in m:
            err = (f"{m['ate_error']:>+9.4f}" if "ate_error" in m
                   else f"{'n/a':>9}")
            line += f" {m['corr_with_true_tau']:>10.3f} {err}"
        A(line)
    A("")
    A("  corr(tau) is the correlation between each model's score and the TRUE")
    A("  individual treatment effect. ATE err is shown only for models whose")
    A("  score is an effect estimate; the response model outputs P(convert),")
    A("  so an ATE error would be a category error. Its ranking is still scored.")
    A("")
    A(f"  citation: {r['citation']}")
    A("")
    return "\n".join(L)
