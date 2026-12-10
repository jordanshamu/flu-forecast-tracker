"""The models and the one function that runs them.

Every model takes the week x location table of admissions as known at forecast time and returns
one row per (location, horizon) with a column per quantile level (floats; rounding to integers
happens in hubformat.to_hub_frame).
"""

from datetime import date

import pandas as pd

from ..hubformat import QUANTILES
from . import baseline, damped_trend, lgbm_pool

MODEL_NAMES = ("baseline", "damped_trend", "lgbm_pool", "qavg")


def quantile_average(members: list[pd.DataFrame]) -> pd.DataFrame:
    """Average each quantile level across models, location by location (Vincent averaging)."""
    keys = ["location", "horizon"]
    stacked = pd.concat([m[keys + ["steps", "last_week"] + list(QUANTILES)] for m in members])
    averaged = stacked.groupby(keys, sort=True)[list(QUANTILES)].mean()
    info = stacked.groupby(keys, sort=True)[["steps", "last_week"]].first()
    counts = stacked.groupby(keys, sort=True).size()
    out = info.join(averaged)[counts == len(members)]  # only where every member forecast
    return out.reset_index()


def run_models(names: list[str], models_cfg: dict, matrix: pd.DataFrame, reference_date: date,
               horizons: list[int], population: dict[str, int]) -> dict[str, pd.DataFrame]:
    cfg = models_cfg["models"]
    needed = set(names)
    if "qavg" in needed:
        needed |= set(cfg["qavg"]["members"])
    out = {}
    if "baseline" in needed:
        out["baseline"] = baseline.forecast(matrix, reference_date, horizons, cfg["baseline"])
    if "damped_trend" in needed:
        out["damped_trend"] = damped_trend.forecast(matrix, reference_date, horizons, cfg["damped_trend"])
    if "lgbm_pool" in needed:
        out["lgbm_pool"] = lgbm_pool.forecast(matrix, reference_date, horizons, cfg["lgbm_pool"], population)
    if "qavg" in needed:
        out["qavg"] = quantile_average([out[m] for m in cfg["qavg"]["members"]])
    unknown = set(names) - set(MODEL_NAMES)
    if unknown:
        raise ValueError(f"unknown models {sorted(unknown)}")
    return {name: out[name] for name in names}
