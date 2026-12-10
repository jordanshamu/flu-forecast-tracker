"""Flat baseline, after the FluSight baseline idea.

Median: the last observed count. Spread: past week-over-week changes of the same location,
mirrored (each change d also counted as -d) so the distribution is centered on zero.
For a forecast k weeks past the last observation, k changes are drawn at random and added up.
Every draw is paired with its negative, so the median of the sums is exactly zero and the
median forecast is exactly the last count.
"""

import zlib
from datetime import date

import numpy as np
import pandas as pd

from ..hubformat import QUANTILES
from .common import last_observed, quantile_frame, steps_ahead


def forecast(matrix: pd.DataFrame, reference_date: date, horizons: list[int], cfg: dict) -> pd.DataFrame:
    rows = []
    for location in matrix.columns:
        series = matrix[location]
        last = last_observed(series)
        if last is None:
            continue
        last_week, last_value = last
        changes = series.diff().dropna().to_numpy()  # consecutive weeks only: the index has every week
        mirrored = np.concatenate([changes, -changes])
        rng = np.random.default_rng([cfg["seed"], zlib.crc32(location.encode())])
        for horizon in horizons:
            k = steps_ahead(last_week, reference_date, horizon)
            sums = rng.choice(mirrored, size=(cfg["n_samples"], k)).sum(axis=1)
            sums = np.concatenate([sums, -sums])
            rows.append({"location": location, "horizon": horizon, "steps": k, "last_week": last_week,
                         "quantiles": np.maximum(last_value + np.quantile(sums, QUANTILES), 0)})
    return quantile_frame(rows)
