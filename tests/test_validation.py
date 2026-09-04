"""The validation harness is the answer to 'your data is synthetic'. If it
does not itself hold up, the answer is worthless."""
import numpy as np

from recovery_desk import datasets, validate


def test_synthetic_rct_treatment_is_independent_of_features():
    d = datasets.synthetic_rct(n=20000, seed=5)
    for j in range(d.X.shape[1]):
        r = abs(float(np.corrcoef(d.X[:, j], d.treatment)[0, 1]))
        assert r < 0.05, f"feature {j} correlates {r:.3f} with assignment"


def test_synthetic_rct_contains_sleeping_dogs():
    """Part of the population must be HARMED by treatment, or the dataset
    cannot distinguish an uplift model from a response model."""
    d = datasets.synthetic_rct(n=20000, seed=5)
    assert (d.true_tau < 0).mean() > 0.05


def test_observed_ate_matches_true_ate():
    d = datasets.synthetic_rct(n=60000, seed=5)
    assert abs(d.ate - float(d.true_tau.mean())) < 0.015


def test_uplift_learners_beat_the_response_model_on_ranking():
    r = validate.run("synthetic", n=30000, seed=5)
    by = {m["label"]: m for m in r["models"]}
    assert by["T-learner"]["auuc"] > by["response (naive)"]["auuc"] * 2
    assert by["T-learner"]["auuc"] > by["random targeting"]["auuc"]


def test_naive_s_learner_fails_and_interactions_fix_it():
    """The precise finding: an S-learner does not fail because it is an
    S-learner, it fails when treatment enters additively."""
    r = validate.run("synthetic", n=30000, seed=5)
    by = {m["label"]: m for m in r["models"]}
    assert by["S-learner (naive)"]["corr_with_true_tau"] < 0.4
    assert by["S-learner (+interact)"]["corr_with_true_tau"] > 0.7


def test_estimators_are_approximately_unbiased_for_the_ate():
    r = validate.run("synthetic", n=30000, seed=5)
    by = {m["label"]: m for m in r["models"]}
    for name in ("T-learner", "X-learner"):
        assert abs(by[name]["ate_error"]) < 0.01


def test_unknown_dataset_raises_rather_than_falling_back():
    """A silent fallback to synthetic data would make the validation claim
    false, which is worse than an error."""
    import pytest
    with pytest.raises(ValueError):
        datasets.load("nonexistent")
