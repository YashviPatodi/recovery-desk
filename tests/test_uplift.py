"""The estimators must recover a treatment effect they were not told about."""
import numpy as np
import pytest

from recovery_desk import uplift
from recovery_desk.config import NONE


def make_log(n=4000, seed=11):
    """A randomised exploration log where LINK_WHATSAPP genuinely helps
    CUSTOMER_FIXABLE and genuinely does nothing for HARD_DECLINE."""
    rng = np.random.default_rng(seed)
    causes = rng.choice(["CUSTOMER_FIXABLE", "HARD_DECLINE"], n, p=[0.7, 0.3])
    actions = rng.choice([NONE, "LINK_WHATSAPP", "RETRY_SAME_RAIL"], n)
    X, A, Y = [], [], []
    for c, a in zip(causes, actions):
        rec = {"method": "upi", "tier": "metro", "cause_pred": c,
               "log_amount": float(rng.normal(5, .4)), "hour": 14,
               "attempt_no": 1, "prior_failures": 0, "prior_successes": 1,
               "is_subscription": 0, "prior_contacts": 0,
               "hours_since_failure": 0.0, "days_to_refresh": 5.0}
        base = 0.10
        lift = 0.0
        if c == "CUSTOMER_FIXABLE":
            lift = {"LINK_WHATSAPP": 0.30, "RETRY_SAME_RAIL": 0.05}.get(a, 0.0)
        X.append(rec); A.append(a)
        Y.append(int(rng.random() < base + lift))
    return X, A, Y


@pytest.mark.parametrize("kind", ["s", "t", "x"])
def test_recovers_a_known_effect(kind):
    X, A, Y = make_log()
    m = uplift.build(kind).fit(X, A, Y)
    fix = [r for r in X if r["cause_pred"] == "CUSTOMER_FIXABLE"][:400]
    tau = float(np.mean(m.tau(fix, "LINK_WHATSAPP")))
    assert 0.15 < tau < 0.45, f"{kind}-learner estimated {tau:.3f}, truth is 0.30"


@pytest.mark.parametrize("kind", ["s", "t", "x"])
def test_finds_no_effect_where_there_is_none(kind):
    X, A, Y = make_log()
    m = uplift.build(kind).fit(X, A, Y)
    hard = [r for r in X if r["cause_pred"] == "HARD_DECLINE"][:400]
    tau = float(np.mean(m.tau(hard, "LINK_WHATSAPP")))
    assert abs(tau) < 0.10, f"{kind}-learner invented {tau:.3f} of uplift"


def test_tau_of_doing_nothing_is_zero_by_definition():
    X, A, Y = make_log()
    for kind in ("s", "t", "x"):
        m = uplift.build(kind).fit(X, A, Y)
        assert np.allclose(m.tau(X[:50], NONE), 0.0, atol=1e-9)


def test_thin_arms_are_reported_not_silently_modelled():
    """An arm with almost no data must fall back and say so, rather than
    fitting a model on noise and presenting it as an estimate."""
    X, A, Y = make_log(n=1500)
    X.append(X[0]); A.append("HUMAN_ESCALATE"); Y.append(1)
    m = uplift.build("t").fit(X, A, Y)
    assert any("HUMAN_ESCALATE" in t for t in m.thin_arms)


def test_unknown_learner_is_rejected_loudly():
    with pytest.raises(ValueError):
        uplift.build("q")
