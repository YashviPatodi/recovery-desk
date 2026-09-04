"""Uplift evaluation: Qini, AUUC, uplift@k, decile tables.

Accuracy and AUC are the wrong metrics here. A model can rank *responders*
perfectly and rank *persuadables* terribly -- and it is persuadables the
budget should be spent on. The Qini curve is the standard answer: it plots
cumulative incremental outcomes against the fraction of the population
targeted, in the order the model ranks them.

    qini(k) = Y_t(k) - Y_c(k) * N_t(k) / N_c(k)

where Y_t(k), N_t(k) are treated conversions and counts in the top k by
model score, and likewise for control. The second term rescales control to
the treated group's size, so the difference is an incremental count rather
than an artefact of unequal arms.

Implemented from the definition rather than imported, so the number can be
explained under questioning. `tests/test_evaluation.py` cross-checks it
against scikit-uplift where that package is available.
"""
from __future__ import annotations

import numpy as np


def _finite(x) -> float | None:
    """NaN is a fine sentinel inside numpy and an invalid value in JSON.
    Every value that leaves this module and may be non-finite is converted
    to None here, rather than being patched at the serialisation boundary
    where the next new endpoint would forget to do it."""
    v = float(x)
    return v if np.isfinite(v) else None


def _order(score: np.ndarray) -> np.ndarray:
    # Descending by score, with a deterministic tiebreak so the curve is
    # reproducible across runs and platforms.
    return np.lexsort((np.arange(len(score)), -score))


def qini_curve(y: np.ndarray, treatment: np.ndarray,
               score: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Returns (x, y) where x is number targeted and y is incremental
    conversions. x[0] = y[0] = 0."""
    y = np.asarray(y).astype(float)
    t = np.asarray(treatment).astype(int)
    idx = _order(np.asarray(score, dtype=float))
    y, t = y[idx], t[idx]

    nt = np.cumsum(t)
    nc = np.cumsum(1 - t)
    yt = np.cumsum(y * t)
    yc = np.cumsum(y * (1 - t))

    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.where(nc > 0, nt / np.maximum(nc, 1), 0.0)
    q = yt - yc * ratio
    return np.r_[0, np.arange(1, len(y) + 1)], np.r_[0, q]


def uplift_curve(y: np.ndarray, treatment: np.ndarray,
                 score: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Like the Qini curve but expressed as a rate difference scaled by the
    number targeted. Reported alongside Qini because the two disagree when
    the arms are badly imbalanced, and that disagreement is informative."""
    y = np.asarray(y).astype(float)
    t = np.asarray(treatment).astype(int)
    idx = _order(np.asarray(score, dtype=float))
    y, t = y[idx], t[idx]

    nt = np.cumsum(t)
    nc = np.cumsum(1 - t)
    yt = np.cumsum(y * t)
    yc = np.cumsum(y * (1 - t))
    n = np.arange(1, len(y) + 1)

    with np.errstate(divide="ignore", invalid="ignore"):
        rt = np.where(nt > 0, yt / np.maximum(nt, 1), 0.0)
        rc = np.where(nc > 0, yc / np.maximum(nc, 1), 0.0)
    return np.r_[0, n], np.r_[0, (rt - rc) * n]


def auuc(y, treatment, score, normalize: bool = True) -> float:
    """Area under the uplift curve, minus the area under random targeting.
    Positive means the ranking beats shuffling the same population."""
    x, q = qini_curve(y, treatment, score)
    area = float(np.trapezoid(q, x)) if hasattr(np, "trapezoid") else float(np.trapz(q, x))
    rand = 0.5 * float(q[-1]) * float(x[-1])       # straight line to the endpoint
    out = area - rand
    if normalize and x[-1] > 0:
        out /= x[-1]
    return out


def qini_coefficient(y, treatment, score) -> float:
    """AUUC of the model divided by AUUC of a perfect ranking. Scale-free,
    so it can be compared across datasets of different sizes."""
    model = auuc(y, treatment, score, normalize=False)
    # Perfect ranking: everyone who converts under treatment first, then
    # everyone who converts under control last (they subtract).
    perfect_score = np.asarray(treatment, dtype=float) * np.asarray(y, dtype=float) \
        - (1 - np.asarray(treatment, dtype=float)) * np.asarray(y, dtype=float)
    best = auuc(y, treatment, perfect_score, normalize=False)
    return float(model / best) if best else 0.0


def uplift_at_k(y, treatment, score, k: float = 0.3) -> float | None:
    """Incremental response rate within the top k fraction by score.

    Returns None when the slice contains no treated or no control units --
    there is genuinely no estimate in that case, and returning 0.0 would be
    a lie that looks like data.
    """
    y = np.asarray(y).astype(float)
    t = np.asarray(treatment).astype(int)
    idx = _order(np.asarray(score, dtype=float))
    n = max(1, int(round(k * len(y))))
    ys, ts = y[idx][:n], t[idx][:n]
    if ts.sum() == 0 or (1 - ts).sum() == 0:
        return None
    return float(ys[ts == 1].mean() - ys[ts == 0].mean())


def decile_table(y, treatment, score, bins: int = 10) -> list[dict]:
    """Per-decile treated rate, control rate, and observed uplift.

    This is the table that shows whether the model has actually found
    heterogeneity: a working uplift model produces a monotone-ish gradient
    and a top decile far above the bottom. A flat table means the ranking is
    noise, however good the AUUC looks.
    """
    y = np.asarray(y).astype(float)
    t = np.asarray(treatment).astype(int)
    idx = _order(np.asarray(score, dtype=float))
    y, t, s = y[idx], t[idx], np.asarray(score, dtype=float)[idx]

    out = []
    edges = np.linspace(0, len(y), bins + 1).astype(int)
    for i, (lo, hi) in enumerate(zip(edges[:-1], edges[1:]), start=1):
        if hi <= lo:
            continue
        yy, tt, ss = y[lo:hi], t[lo:hi], s[lo:hi]
        n_t, n_c = int(tt.sum()), int((1 - tt).sum())
        r_t = float(yy[tt == 1].mean()) if n_t else None
        r_c = float(yy[tt == 0].mean()) if n_c else None
        out.append({
            "decile": i, "n": int(hi - lo), "n_treated": n_t, "n_control": n_c,
            "mean_score": _finite(ss.mean()),
            "treated_rate": _finite(r_t) if r_t is not None else None,
            "control_rate": _finite(r_c) if r_c is not None else None,
            "observed_uplift": (_finite(r_t - r_c)
                                if (n_t and n_c) else None),
        })
    return out


def summarise(y, treatment, score, label: str = "") -> dict:
    x, q = qini_curve(y, treatment, score)
    return {
        "label": label,
        "n": int(len(y)),
        "n_treated": int(np.sum(treatment)),
        "auuc": _finite(auuc(y, treatment, score)),
        "qini_coefficient": _finite(qini_coefficient(y, treatment, score)),
        "uplift_at_10": uplift_at_k(y, treatment, score, 0.1),
        "uplift_at_30": uplift_at_k(y, treatment, score, 0.3),
        "curve_x": [int(v) for v in x[:: max(1, len(x) // 120)]],
        "curve_y": [round(float(v), 3) for v in q[:: max(1, len(q) // 120)]],
        "deciles": decile_table(y, treatment, score),
    }
