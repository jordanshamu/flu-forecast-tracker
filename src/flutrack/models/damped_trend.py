"""Per-location damped trend on the log scale, with that location's own past errors as the spread.

z = log(count + 1). At the last observed week t the trend is the average weekly change over
the past `slope_weeks` weeks. The trend fades by a factor `damping` each week ahead:

    z(t + k) = z(t) + slope * (damping + damping^2 + ... + damping^k)

The spread comes from running the same rule at every earlier week in the location's last
`error_window_weeks` weeks and collecting the errors z(actual) - z(predicted) for each k.
Only earlier weeks with at least `min_origin_count` admissions are used: starting from 0-9
admissions, ordinary noise looks like a huge change on the log scale (0 -> 30 is a 30-fold
jump) and would blow up the upper quantiles. With fewer than `min_errors` errors, the errors of
all locations for that k are used.
Quantile q of the forecast is exp(z_hat + error quantile q) - 1.
"""

from datetime import date

import numpy as np
import pandas as pd

from ..hubformat import QUANTILES
from .common import last_observed, quantile_frame, steps_ahead


def _damp_sum(damping: float, k: int) -> float:
    return sum(damping**j for j in range(1, k + 1))


def _point(z: np.ndarray, i: int, k: int, cfg: dict) -> float:
    s = cfg["slope_weeks"]
    slope = (z[i] - z[i - s]) / s if i - s >= 0 and not np.isnan(z[i - s]) else 0.0
    return z[i] + slope * _damp_sum(cfg["damping"], k)


def _past_errors(z: np.ndarray, last_index: int, k: int, cfg: dict) -> np.ndarray:
    first = max(0, last_index - cfg["error_window_weeks"])
    errors = []
    min_z = np.log1p(cfg["min_origin_count"])
    for i in range(first, last_index - k + 1):
        if np.isnan(z[i]) or np.isnan(z[i + k]) or z[i] < min_z:
            continue
        errors.append(z[i + k] - _point(z, i, k, cfg))
    return np.array(errors)


def forecast(matrix: pd.DataFrame, reference_date: date, horizons: list[int], cfg: dict) -> pd.DataFrame:
    logs = np.log1p(matrix)
    plans = []  # (location, horizon, k, last_week, z, last_index)
    for location in matrix.columns:
        last = last_observed(matrix[location])
        if last is None:
            continue
        last_week = last[0]
        z = logs[location].to_numpy()
        last_index = int(matrix.index.get_loc(last_week))
        for horizon in horizons:
            plans.append((location, horizon, steps_ahead(last_week, reference_date, horizon), last_week, z,
                          last_index))

    own = {(p[0], p[2]): _past_errors(p[4], p[5], p[2], cfg) for p in plans}
    pooled = {}
    for (_, k), errs in own.items():
        pooled.setdefault(k, []).append(errs)
    pooled = {k: np.concatenate(v) for k, v in pooled.items()}

    rows = []
    for location, horizon, k, last_week, z, last_index in plans:
        errors = own[(location, k)]
        if len(errors) < cfg["min_errors"]:
            errors = pooled[k]
        z_hat = _point(z, last_index, k, cfg)
        quantiles = np.expm1(z_hat + np.quantile(errors, QUANTILES))
        rows.append({"location": location, "horizon": horizon, "steps": k, "last_week": last_week,
                     "quantiles": np.maximum(quantiles, 0)})
    return quantile_frame(rows)
