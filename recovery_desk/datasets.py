"""Datasets for validating the uplift machinery on data we did not invent.

Three sources, in descending order of how convincing they are and ascending
order of how easy they are to obtain:

  criteo     ~14M rows assembled from real randomised incrementality tests
             (a random slice of the population withheld from advertising).
             The standard public benchmark for uplift modelling. Requires a
             download; CC BY-NC-SA 4.0, so cite it.

  hillstrom  64k customers, real randomised email campaign. Small and quick.

  synthetic  Generated here, with a KNOWN ground-truth uplift function.
             Runs offline in a second, and does something the real datasets
             cannot: because we know the true tau, we can check the estimator
             recovers it rather than merely check that it ranks well.

`make demo` uses `synthetic` so a clean clone works with no network. The real
datasets are one flag away and the harness is identical for all three, which
is the point -- the same code path is exercised either way.
"""
from __future__ import annotations
from dataclasses import dataclass

import numpy as np


@dataclass
class RCT:
    """A randomised trial: features, binary treatment, binary outcome, and
    the true individual effect where it is known."""
    X: np.ndarray
    treatment: np.ndarray
    y: np.ndarray
    true_tau: np.ndarray | None = None
    name: str = ""
    citation: str = ""

    @property
    def ate(self) -> float:
        """Observed average treatment effect. In a randomised trial this is
        an unbiased estimate of the truth, which is what makes these data
        worth using."""
        return float(self.y[self.treatment == 1].mean()
                     - self.y[self.treatment == 0].mean())


def synthetic_rct(n: int = 40000, seed: int = 7, treat_frac: float = 0.5) -> RCT:
    """A randomised trial with a known, heterogeneous treatment effect.

    Construction, stated plainly so nothing is hidden:

      * 8 features, standard normal.
      * Baseline response depends on x0, x1 -- these drive WHO CONVERTS.
      * True uplift depends on x2, x3 and is NEGATIVE for part of the
        population -- these are sleeping dogs, whom treatment actively harms.
      * Treatment is assigned by a coin flip, independent of everything.

    The separation of the baseline drivers (x0, x1) from the uplift drivers
    (x2, x3) is the whole test: a response model will latch onto x0/x1 and
    score well on AUC while targeting the wrong people. Only an uplift model
    finds x2/x3.
    """
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(n, 8))

    base = _sigmoid(-1.1 + 0.9 * X[:, 0] - 0.6 * X[:, 1] + 0.2 * X[:, 4])
    tau = 0.22 * _sigmoid(1.6 * X[:, 2]) - 0.10 * _sigmoid(1.4 * X[:, 3])

    t = (rng.random(n) < treat_frac).astype(int)
    p = np.clip(base + tau * t, 0.001, 0.999)
    y = (rng.random(n) < p).astype(int)
    return RCT(X=X, treatment=t, y=y, true_tau=tau, name="synthetic-rct",
               citation="generated locally; true tau known by construction")


def _sigmoid(z):
    return 1.0 / (1.0 + np.exp(-z))


def load(name: str = "synthetic", n: int = 40000, seed: int = 7) -> RCT:
    """Load one of the three. Real datasets need `scikit-uplift` and network;
    failures raise with an actionable message rather than silently falling
    back to synthetic data, because a silent fallback would make the
    validation claim false."""
    name = name.lower()
    if name in ("synthetic", "synthetic-rct"):
        return synthetic_rct(n=n, seed=seed)

    try:
        from sklift.datasets import fetch_criteo, fetch_hillstrom
    except ImportError as e:
        raise RuntimeError(
            "scikit-uplift is required for real datasets: pip install scikit-uplift"
        ) from e

    if name == "criteo":
        d = fetch_criteo(target_col="conversion", treatment_col="treatment")
        X = d.data.to_numpy(dtype=float)
        return RCT(X=X, treatment=d.treatment.to_numpy().astype(int),
                   y=d.target.to_numpy().astype(int), true_tau=None,
                   name="criteo",
                   citation="Diemert et al., 'A Large Scale Benchmark for "
                            "Uplift Modeling', AdKDD 2018. CC BY-NC-SA 4.0.")

    if name == "hillstrom":
        d = fetch_hillstrom(target_col="visit")
        df = d.data.copy()
        for c in df.columns:
            if df[c].dtype == object:
                df[c] = df[c].astype("category").cat.codes
        treat = (d.treatment != "No E-Mail").to_numpy().astype(int)
        return RCT(X=df.to_numpy(dtype=float), treatment=treat,
                   y=d.target.to_numpy().astype(int), true_tau=None,
                   name="hillstrom",
                   citation="Kevin Hillstrom, MineThatData E-Mail Analytics "
                            "And Data Mining Challenge, 2008.")

    raise ValueError(f"unknown dataset {name!r}; "
                     "expected synthetic, criteo or hillstrom")
