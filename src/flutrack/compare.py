"""Summaries and relative WIS, with bootstrap intervals over reference dates.

Relative WIS of model A against comparator B:
    ratio = mean WIS of A / mean WIS of B, over exactly the targets (reference_date, location,
    horizon) that both scored. Below 1 means A had lower error than B on those targets.

Interval: forecasts made on the same date share the same data and the same epidemic phase, so
they are not independent. The bootstrap therefore resamples whole reference dates with
replacement (2,000 times), recomputes the ratio each time, and reports the 2.5th and 97.5th
percentiles. With fewer than 2 dates no interval is given.

This is a plain ratio against one comparator. FluSight's own reports use a pairwise
geometric-mean version across all teams (Cramer et al. 2022); the two are not the same number.
"""

import numpy as np
import pandas as pd

KEYS = ["reference_date", "location", "horizon"]


def matched(scores: pd.DataFrame, model: str, comparator: str) -> pd.DataFrame:
    a = scores.loc[scores["model"] == model, KEYS + ["wis"]]
    b = scores.loc[scores["model"] == comparator, KEYS + ["wis"]]
    return a.merge(b, on=KEYS, suffixes=("_model", "_comp"))


def _date_bootstrap(per_date: pd.DataFrame, statistic, n_boot: int, seed: int):
    if len(per_date) < 2:
        return None, None
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(per_date), size=(n_boot, len(per_date)))
    values = np.array([statistic(per_date.iloc[row]) for row in idx])
    lo, hi = np.quantile(values, [0.025, 0.975])
    return float(lo), float(hi)


def relative_wis(scores: pd.DataFrame, model: str, comparator: str, n_boot: int = 2000, seed: int = 20261216):
    m = matched(scores, model, comparator)
    if m.empty:
        return None
    per_date = m.groupby("reference_date")[["wis_model", "wis_comp"]].sum()

    def ratio(frame):
        return frame["wis_model"].sum() / frame["wis_comp"].sum()

    lo, hi = _date_bootstrap(per_date, ratio, n_boot, seed)
    return {"model": model, "comparator": comparator, "ratio": float(ratio(per_date)), "lo": lo, "hi": hi,
            "n_targets": int(len(m)), "n_dates": int(len(per_date))}


def summary(scores: pd.DataFrame, model: str, n_boot: int = 2000, seed: int = 20261216) -> dict | None:
    s = scores[scores["model"] == model]
    if s.empty:
        return None
    per_date = s.groupby("reference_date").agg(wis=("wis", "sum"), ae=("ae", "sum"), cov50=("cov50", "sum"),
                                                cov95=("cov95", "sum"), n=("wis", "size"))
    out = {"model": model, "n_targets": int(len(s)), "n_dates": int(len(per_date))}
    for col in ("wis", "ae", "cov50", "cov95"):
        def mean(frame, col=col):
            return frame[col].sum() / frame["n"].sum()
        lo, hi = _date_bootstrap(per_date, mean, n_boot, seed)
        out[col] = {"mean": float(mean(per_date)), "lo": lo, "hi": hi}
    return out
