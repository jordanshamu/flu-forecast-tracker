"""Scores for quantile forecasts.

WIS (weighted interval score, Bracher et al. 2021, PLOS Comput Biol 17(2): e1008618).
The 23 levels form a median and K = 11 central intervals (98%, 95%, 90%, 80%, ..., 10%):

    WIS = 1 / (K + 1/2) * ( 1/2 * |y - median|  +  sum_k (alpha_k / 2) * IS_alpha_k )
    IS_alpha = (upper - lower) + (2/alpha) * (lower - y) if y < lower + (2/alpha) * (y - upper) if y > upper

Also: absolute error of the median, and whether the 50% and 95% intervals contain the truth
(bounds included). Lower is better for WIS and AE; a well-calibrated 95% interval covers ~95%.
"""

import numpy as np
import pandas as pd

from .hubformat import QUANTILES

LEVELS = np.array(QUANTILES)
MEDIAN = QUANTILES.index(0.5)
INTERVALS = [(QUANTILES.index(lo), QUANTILES.index(round(1 - lo, 3))) for lo in QUANTILES if lo < 0.5]
ALPHAS = np.array([round(2 * QUANTILES[lo], 3) for lo, _ in INTERVALS])  # 0.02, 0.05, 0.1, ..., 0.9


def interval_score(lower: np.ndarray, upper: np.ndarray, y: np.ndarray, alpha: float) -> np.ndarray:
    width = upper - lower
    below = (2 / alpha) * (lower - y) * (y < lower)
    above = (2 / alpha) * (y - upper) * (y > upper)
    return width + below + above


def wis(quantiles: np.ndarray, y: np.ndarray) -> np.ndarray:
    """quantiles: (n, 23) in QUANTILES order; y: (n,). Returns (n,)."""
    q = np.asarray(quantiles, dtype=float)
    y = np.asarray(y, dtype=float)
    total = 0.5 * np.abs(y - q[:, MEDIAN])
    for (lo, hi), alpha in zip(INTERVALS, ALPHAS, strict=True):
        total = total + (alpha / 2) * interval_score(q[:, lo], q[:, hi], y, alpha)
    return total / (len(INTERVALS) + 0.5)


def coverage(quantiles: np.ndarray, y: np.ndarray, level: float) -> np.ndarray:
    lo = QUANTILES.index(round((1 - level) / 2, 3))
    hi = QUANTILES.index(round(1 - (1 - level) / 2, 3))
    q = np.asarray(quantiles, dtype=float)
    return ((q[:, lo] <= y) & (y <= q[:, hi])).astype(float)


def score_wide(forecasts: pd.DataFrame, truth: pd.DataFrame) -> pd.DataFrame:
    """forecasts: wide frame with location, horizon, target_end_date and the 23 level columns.
    truth: location, week, value. Returns one row per forecast target that has a truth value."""
    t = truth[["location", "week", "value"]].rename(columns={"value": "truth"})
    f = forecasts.copy()
    f["week"] = pd.to_datetime(f["target_end_date"])
    merged = f.merge(t, on=["location", "week"], how="inner")
    merged = merged[merged["truth"].notna()].reset_index(drop=True)
    q = merged[list(QUANTILES)].to_numpy(dtype=float)
    y = merged["truth"].to_numpy(dtype=float)
    merged["wis"] = wis(q, y)
    merged["ae"] = np.abs(y - q[:, MEDIAN])
    merged["cov50"] = coverage(q, y, 0.5)
    merged["cov95"] = coverage(q, y, 0.95)
    merged["median"] = q[:, MEDIAN]
    keep = [c for c in forecasts.columns if c not in QUANTILES and c not in ("week",)]
    return merged[keep + ["truth", "median", "wis", "ae", "cov50", "cov95"]]
