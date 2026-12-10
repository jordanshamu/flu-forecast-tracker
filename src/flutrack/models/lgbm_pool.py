"""One LightGBM quantile model per quantile level, trained on all locations together.

What is predicted: the change in log(count + 1) from the last observed week t to week t + k.
Features at week t (all on the log scale, so large and small states share one model):
    log_rate     log(count + 1) minus log(population / 100,000)
    g1, g2, g4   change over the past 1, 2 and 4 weeks
    g1_prev      the previous week's 1-week change
    below_peak   log_rate minus the highest log_rate so far this season
    week_of_season, steps (k)
Missing features (for example around the excluded 2024 weeks) are left missing; LightGBM
sends them down a learned branch.

Training rows are every (location, week t, k) where week t + k is observed in the data as known
at forecast time. Predicted quantiles are sorted per row, so they never cross.
"""

from datetime import date

import lightgbm as lgb
import numpy as np
import pandas as pd

from ..dates import season_of, week_of_season
from ..hubformat import QUANTILES
from .common import last_observed, quantile_frame, steps_ahead

FEATURES = ["log_rate", "g1", "g2", "g4", "g1_prev", "below_peak", "week_of_season", "steps"]


def _origin_features(matrix: pd.DataFrame, population: dict[str, int]) -> dict[str, pd.DataFrame]:
    """Feature tables (weeks x locations), one per feature except steps."""
    z = np.log1p(matrix)
    log_pop100k = pd.Series({c: np.log(population[c] / 1e5) for c in matrix.columns})
    log_rate = z - log_pop100k
    seasons = pd.Series([season_of(w.date()) for w in matrix.index], index=matrix.index)
    peak_so_far = log_rate.groupby(seasons).cummax()
    wos = pd.Series([week_of_season(w.date()) for w in matrix.index], index=matrix.index, dtype=float)
    return {
        "log_rate": log_rate,
        "g1": z - z.shift(1),
        "g2": z - z.shift(2),
        "g4": z - z.shift(4),
        "g1_prev": z.shift(1) - z.shift(2),
        "below_peak": log_rate - peak_so_far,
        "week_of_season": pd.DataFrame({c: wos for c in matrix.columns}),
    }


def training_rows(matrix: pd.DataFrame, population: dict[str, int], steps: list[int]):
    z = np.log1p(matrix)
    feats = _origin_features(matrix, population)
    parts = []
    for k in steps:
        target = z.shift(-k) - z  # change from week t to week t + k
        stacked = {name: table.stack(future_stack=True) for name, table in feats.items()}
        frame = pd.DataFrame(stacked)
        frame["steps"] = float(k)
        frame["target"] = target.stack(future_stack=True)
        parts.append(frame)
    rows = pd.concat(parts)
    rows = rows[rows["target"].notna() & rows["log_rate"].notna()]
    return rows[FEATURES], rows["target"]


def forecast(matrix: pd.DataFrame, reference_date: date, horizons: list[int], cfg: dict,
             population: dict[str, int]) -> pd.DataFrame:
    X, y = training_rows(matrix, population, cfg["steps"])
    models = {}
    for q in QUANTILES:
        model = lgb.LGBMRegressor(objective="quantile", alpha=q, verbose=-1, **cfg["params"])
        model.fit(X, y)
        models[q] = model

    feats = _origin_features(matrix, population)
    z = np.log1p(matrix)
    plans, rows_x = [], []
    for location in matrix.columns:
        last = last_observed(matrix[location])
        if last is None:
            continue
        last_week = last[0]
        base = {name: table.at[last_week, location] for name, table in feats.items()}
        for horizon in horizons:
            k = steps_ahead(last_week, reference_date, horizon)
            rows_x.append({**base, "steps": float(k)})
            plans.append((location, horizon, k, last_week, z.at[last_week, location]))
    X_new = pd.DataFrame(rows_x)[FEATURES]
    predicted = np.column_stack([models[q].predict(X_new) for q in QUANTILES])
    predicted = np.sort(predicted, axis=1)

    rows = []
    for (location, horizon, k, last_week, z_last), change in zip(plans, predicted, strict=True):
        rows.append({"location": location, "horizon": horizon, "steps": k, "last_week": last_week,
                     "quantiles": np.maximum(np.expm1(z_last + change), 0)})
    return quantile_frame(rows)
