"""Qini/AUUC implemented from the definition -- so it must be checked against
an independent implementation, not just against itself."""
import numpy as np
import pytest

from recovery_desk import evaluation


def rct(n=6000, seed=3, effect=0.15):
    rng = np.random.default_rng(seed)
    x = rng.normal(size=n)
    t = (rng.random(n) < 0.5).astype(int)
    tau = effect * (x > 0)                      # only half the population responds
    p = np.clip(0.2 + tau * t, 0, 1)
    y = (rng.random(n) < p).astype(int)
    return x, t, y, tau


def test_qini_starts_at_origin_and_is_monotone_in_length():
    x, t, y, tau = rct()
    xs, q = evaluation.qini_curve(y, t, tau)
    assert xs[0] == 0 and q[0] == 0
    assert len(xs) == len(y) + 1


def test_informative_score_beats_random():
    x, t, y, tau = rct()
    rng = np.random.default_rng(0)
    assert evaluation.auuc(y, t, tau) > evaluation.auuc(y, t, rng.random(len(y)))


def test_random_targeting_auuc_is_near_zero():
    x, t, y, tau = rct()
    rng = np.random.default_rng(1)
    vals = [evaluation.auuc(y, t, rng.random(len(y))) for _ in range(12)]
    assert abs(float(np.mean(vals))) < 0.5 * abs(evaluation.auuc(y, t, tau))


def test_reversed_score_flips_the_sign():
    x, t, y, tau = rct()
    assert evaluation.auuc(y, t, -tau) < 0 < evaluation.auuc(y, t, tau)


def test_uplift_at_k_finds_the_responsive_half():
    x, t, y, tau = rct()
    top = evaluation.uplift_at_k(y, t, tau, 0.3)
    bottom = evaluation.uplift_at_k(y, t, -tau, 0.3)
    assert top > bottom


def test_deciles_are_ordered_and_cover_everyone():
    x, t, y, tau = rct()
    d = evaluation.decile_table(y, t, tau, bins=10)
    assert len(d) == 10
    assert sum(r["n"] for r in d) == len(y)
    assert d[0]["mean_score"] >= d[-1]["mean_score"]


def test_qini_coefficient_is_bounded_by_perfect_ranking():
    x, t, y, tau = rct()
    assert 0 < evaluation.qini_coefficient(y, t, tau) <= 1.0


def test_matches_scikit_uplift_where_available():
    """Cross-check against an independent implementation. Skipped rather than
    failed when the optional dependency is absent."""
    sk = pytest.importorskip("sklift.metrics")
    x, t, y, tau = rct()
    ours = evaluation.qini_coefficient(y, t, tau)
    theirs = sk.qini_auc_score(y, tau, t)
    # different normalisations; what must agree is the sign and the ordering
    assert np.sign(ours) == np.sign(theirs)
    rng = np.random.default_rng(5)
    noise = rng.random(len(y))
    assert (ours > evaluation.qini_coefficient(y, t, noise)) == \
           (theirs > sk.qini_auc_score(y, noise, t))


def test_no_non_finite_values_escape_to_json():
    """A decile with no control units produced NaN, and NaN is not valid
    JSON -- it took the whole dashboard down with a 500. Non-finite values
    must leave this module as None."""
    import json
    import numpy as np
    y = np.array([1, 0, 1, 0, 1, 1, 0, 0], dtype=float)
    t = np.array([1, 1, 1, 1, 1, 1, 1, 1], dtype=int)      # no control at all
    s = np.linspace(1, 0, 8)
    payload = {"deciles": evaluation.decile_table(y, t, s, bins=4),
               "summary": evaluation.summarise(y, t, s, label="all-treated")}
    json.dumps(payload, allow_nan=False)      # raises if any NaN survived
    assert all(d["observed_uplift"] is None for d in payload["deciles"])
