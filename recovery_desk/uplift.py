"""Uplift (heterogeneous treatment effect) estimation.

The central claim of this project is that recovery is an *uplift* problem, not
a response problem. A response model asks "who will pay after we contact
them?" and confidently targets people who were going to pay anyway. An uplift
model asks "how much does contacting them CHANGE the outcome?" -- the causal
quantity

    tau(x, a) = P(recover | X=x, do a) - P(recover | X=x, do nothing)

Three estimators are implemented so the choice can be argued rather than
asserted, and so the failure mode of the naive one is visible rather than
hidden.

  S-learner  one model, action as a feature, tau = mu(x,a) - mu(x,NONE).
             Simple, and biased: regularisation shrinks the action
             coefficients toward zero, which shrinks estimated uplift toward
             zero. `compare_learners` demonstrates this on our own data.

  T-learner  one model per action plus one for control. No shared
             regularisation across arms, so no cross-arm shrinkage. Costs
             sample efficiency: each arm only sees its own rows. Default.

  X-learner  T-learner, then impute each unit's individual effect and model
             THAT, blending the two arms by propensity. Designed for
             imbalanced arms, which is exactly our case once a real policy
             stops randomising uniformly.

References: Kunzel et al. (2019) on meta-learners; Radcliffe & Surry on
uplift; Gutierrez & Gerardy for the marketing framing.
"""
from __future__ import annotations
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from .config import NONE

CAT = ["method", "tier", "cause_pred"]
NUM = ["log_amount", "hour", "attempt_no", "prior_failures",
       "prior_successes", "is_subscription", "prior_contacts",
       "hours_since_failure", "days_to_refresh"]

# Minimum rows an arm needs before we fit a model on it at all. Below this the
# arm falls back to its observed rate and is named in `thin_arms`.
MIN_ARM_ROWS = 120

# Shrinkage constant. An arm's estimated uplift is pulled toward zero by
# n / (n + SHRINK_K), so a thin arm cannot assert a large effect on the
# strength of a few hundred rows.
#
# This was added after the Decision Explorer surfaced the problem in the most
# direct way possible: HUMAN_ESCALATE is only offered on payments above
# Rs 15,000, so its arm held a few hundred selected rows, and the unshrunk
# T-learner returned an uplift of +0.75 -- three times the largest effect that
# exists anywhere in the generative model. A confident number from a thin arm
# is not a strong signal, it is an overfit, and the honest response is to say
# so in the estimate itself rather than in a footnote.
SHRINK_K = 400


def _design(cat=CAT, num=NUM) -> ColumnTransformer:
    return ColumnTransformer([
        ("cat", OneHotEncoder(handle_unknown="ignore"), cat),
        ("num", StandardScaler(), num),
    ])


def _clf() -> Pipeline:
    return Pipeline([("pre", _design()),
                     ("m", LogisticRegression(max_iter=3000, C=1.0))])


def _reg() -> Pipeline:
    return Pipeline([("pre", _design()), ("m", Ridge(alpha=1.0))])


def _frame(recs: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(recs)
    for c in CAT:
        if c not in df:
            df[c] = "unknown"
    for c in NUM:
        if c not in df:
            df[c] = 0.0
    return df


# ---------------------------------------------------------------- S-learner
class SLearner:
    """One model, action as a feature. Kept for comparison, not for use."""
    name = "S-learner"

    def __init__(self):
        self.pipe = None

    def fit(self, X: list[dict], a: list[str], y: list[int]):
        df = _frame(X)
        df["action"] = a
        df["action_cause"] = df["action"] + "|" + df["cause_pred"]
        self.pipe = Pipeline([
            ("pre", _design(CAT + ["action", "action_cause"], NUM)),
            ("m", LogisticRegression(max_iter=3000, C=1.0))])
        self.pipe.fit(df, np.asarray(y))
        return self

    def _p(self, X: list[dict], action: str) -> np.ndarray:
        df = _frame(X)
        df["action"] = action
        df["action_cause"] = df["action"] + "|" + df["cause_pred"]
        return self.pipe.predict_proba(df)[:, 1]

    def tau(self, X: list[dict], action: str) -> np.ndarray:
        return self._p(X, action) - self._p(X, NONE)

    def arm_n(self, action: str) -> int:
        return 0        # one pooled model; there is no per-arm count

    def shrinkage(self, action: str) -> float:
        return 1.0

    def p_control(self, X: list[dict]) -> np.ndarray:
        return self._p(X, NONE)


# ---------------------------------------------------------------- T-learner
@dataclass
class _Arm:
    model: Pipeline | None = None
    n: int = 0
    fallback_rate: float = 0.0

    def predict(self, df: pd.DataFrame) -> np.ndarray:
        if self.model is None:
            return np.full(len(df), self.fallback_rate)
        return self.model.predict_proba(df)[:, 1]


class TLearner:
    """One outcome model per arm. Default estimator."""
    name = "T-learner"

    def __init__(self):
        self.arms: dict[str, _Arm] = {}
        self.thin_arms: list[str] = []

    def fit(self, X: list[dict], a: list[str], y: list[int]):
        df = _frame(X)
        a = np.asarray(a)
        y = np.asarray(y)
        for action in sorted(set(a.tolist())):
            m = a == action
            arm = _Arm(n=int(m.sum()), fallback_rate=float(y[m].mean()) if m.any() else 0.0)
            # A single-class arm cannot be fitted; fall back to its rate.
            if arm.n >= MIN_ARM_ROWS and len(set(y[m].tolist())) > 1:
                arm.model = _clf().fit(df[m], y[m])
            else:
                self.thin_arms.append(f"{action}(n={arm.n})")
            self.arms[action] = arm
        return self

    def _p(self, X: list[dict], action: str) -> np.ndarray:
        df = _frame(X)
        arm = self.arms.get(action)
        if arm is None:
            return self.p_control(X)
        return arm.predict(df)

    def shrinkage(self, action: str) -> float:
        """How much of a raw estimate this arm has earned the right to assert."""
        arm = self.arms.get(action)
        n = arm.n if arm else 0
        return n / (n + SHRINK_K)

    def arm_n(self, action: str) -> int:
        arm = self.arms.get(action)
        return arm.n if arm else 0

    def tau(self, X: list[dict], action: str) -> np.ndarray:
        raw = self._p(X, action) - self._p(X, NONE)
        return raw * self.shrinkage(action)

    def p_control(self, X: list[dict]) -> np.ndarray:
        arm = self.arms.get(NONE)
        if arm is None:
            return np.zeros(len(X))
        return arm.predict(_frame(X))


# ---------------------------------------------------------------- X-learner
class XLearner:
    """T-learner, then model the imputed individual effects and blend by
    propensity. Better when arms are imbalanced -- which they become the
    moment a real policy stops randomising uniformly."""
    name = "X-learner"

    def __init__(self):
        self.base = TLearner()
        self.tau_t: dict[str, Pipeline] = {}
        self.tau_c: dict[str, Pipeline] = {}
        self.prop: dict[str, float] = {}

    def fit(self, X: list[dict], a: list[str], y: list[int]):
        df = _frame(X)
        a_arr = np.asarray(a)
        y_arr = np.asarray(y).astype(float)
        self.base.fit(X, a, y)

        ctrl = a_arr == NONE
        for action in sorted(set(a_arr.tolist())):
            if action == NONE:
                continue
            trt = a_arr == action
            if trt.sum() < MIN_ARM_ROWS or ctrl.sum() < MIN_ARM_ROWS:
                continue
            # imputed individual effects, both directions
            d1 = y_arr[trt] - self.base._p([X[i] for i in np.where(trt)[0]], NONE)
            d0 = self.base._p([X[i] for i in np.where(ctrl)[0]], action) - y_arr[ctrl]
            self.tau_t[action] = _reg().fit(df[trt], d1)
            self.tau_c[action] = _reg().fit(df[ctrl], d0)
            self.prop[action] = float(trt.sum() / (trt.sum() + ctrl.sum()))
        return self

    def arm_n(self, action: str) -> int:
        return self.base.arm_n(action)

    def shrinkage(self, action: str) -> float:
        return self.base.shrinkage(action)

    def tau(self, X: list[dict], action: str) -> np.ndarray:
        if action == NONE:
            return np.zeros(len(X))
        if action not in self.tau_t:
            return self.base.tau(X, action)
        df = _frame(X)
        g = self.prop[action]
        # weight the arm estimated from the smaller group more heavily
        raw = (g * self.tau_c[action].predict(df)
               + (1 - g) * self.tau_t[action].predict(df))
        return raw * self.base.shrinkage(action)

    def p_control(self, X: list[dict]) -> np.ndarray:
        return self.base.p_control(X)


LEARNERS = {"s": SLearner, "t": TLearner, "x": XLearner}


def build(kind: str = "t"):
    if kind not in LEARNERS:
        raise ValueError(f"unknown learner {kind!r}, expected one of {sorted(LEARNERS)}")
    return LEARNERS[kind]()


def compare_learners(X: list[dict], a: list[str], y: list[int],
                     actions: list[str]) -> list[dict]:
    """Fit all three and report mean tau per action.

    No claim is asserted here -- the numbers are printed and interpreted
    against what they actually show. On a large, well-balanced exploration
    log the three agree closely; the S-learner's failure mode appears when
    data is scarce relative to the interaction terms it needs. `sweep_n`
    below locates that boundary rather than assuming it.
    """
    out = []
    fitted = {k: build(k).fit(X, a, y) for k in ("s", "t", "x")}
    for action in actions:
        if action == NONE:
            continue
        row = {"action": action}
        for k, m in fitted.items():
            t = m.tau(X, action)
            row[f"{k}_mean_tau"] = float(np.mean(t))
            row[f"{k}_mean_abs_tau"] = float(np.mean(np.abs(t)))
        out.append(row)
    return out


def sweep_n(X: list[dict], a: list[str], y: list[int], actions: list[str],
            sizes: tuple[int, ...] = (400, 1000, 2500, 6000, 20000),
            seed: int = 7) -> list[dict]:
    """How the estimators diverge as the training log shrinks.

    The S-learner in this codebase carries an explicit action x cause
    interaction, so it CAN express heterogeneity -- which is why it tracks
    the T-learner closely when data is plentiful. The interesting question is
    where that breaks down, and the answer is empirical, not rhetorical.
    """
    import random as _random
    out = []
    for n in sizes:
        if n > len(X):
            continue
        rng = _random.Random(seed)
        idx = rng.sample(range(len(X)), n)
        Xs = [X[i] for i in idx]
        As = [a[i] for i in idx]
        Ys = [y[i] for i in idx]
        row = {"n": n}
        for k in ("s", "t"):
            try:
                m = build(k).fit(Xs, As, Ys)
                tot = sum(abs(float(np.mean(m.tau(Xs, act))))
                          for act in actions if act != NONE)
                row[f"{k}_total_abs_tau"] = round(tot, 4)
            except Exception as e:
                row[f"{k}_total_abs_tau"] = None
                row[f"{k}_error"] = type(e).__name__
        s_v, t_v = row.get("s_total_abs_tau"), row.get("t_total_abs_tau")
        row["s_over_t"] = round(s_v / t_v, 3) if (s_v and t_v) else None
        out.append(row)
    return out


# ---------------------------------------------------------------- persistence
MODEL_PATH = "data/model.joblib"


def save(model, path: str = MODEL_PATH) -> str:
    """Persist a fitted estimator so the API can score a single hypothetical
    payment without retraining. The Decision Explorer has to answer in
    milliseconds; refitting on twenty thousand rows per keystroke would make
    the interaction useless."""
    import os
    import joblib
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    joblib.dump(model, path)
    return path


def load(path: str = MODEL_PATH):
    import joblib
    return joblib.load(path)
