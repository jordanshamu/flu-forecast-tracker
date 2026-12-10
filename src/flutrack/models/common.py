"""Shared steps for every model: arrange history as a week x location table, and count steps ahead."""

from datetime import date

import numpy as np
import pandas as pd

from ..hubformat import QUANTILES


def weekly_matrix(history: pd.DataFrame, training_cfg: dict) -> pd.DataFrame:
    """Weeks (rows, every Saturday) by locations (columns) of admissions, as known.

    Weeks before training_cfg["first_week"] are dropped. Weeks in training_cfg["exclude"] ranges
    are set to missing (the 2024 voluntary-reporting period), so no model learns from them.
    """
    table = history.pivot_table(index="week", columns="location", values="value", aggfunc="first")
    first = pd.Timestamp(training_cfg["first_week"])
    weeks = pd.date_range(first, table.index.max(), freq="7D")
    table = table.reindex(weeks)
    for start, end in training_cfg.get("exclude", []):
        table.loc[pd.Timestamp(start):pd.Timestamp(end)] = np.nan
    table.index.name = "week"
    return table.sort_index(axis=1)


def last_observed(series: pd.Series) -> tuple[pd.Timestamp, float] | None:
    observed = series.dropna()
    if observed.empty:
        return None
    return observed.index[-1], float(observed.iloc[-1])


def steps_ahead(last_week: pd.Timestamp, reference_date: date, horizon: int) -> int:
    """Weeks from the last observed week to the target week (reference_date + 7 x horizon)."""
    target = pd.Timestamp(reference_date) + pd.Timedelta(days=7 * horizon)
    return int((target - last_week).days // 7)


def quantile_frame(rows: list[dict]) -> pd.DataFrame:
    """Rows of {location, horizon, steps, last_week, quantiles: array} to a wide frame."""
    records = []
    for row in rows:
        record = {"location": row["location"], "horizon": row["horizon"], "steps": row["steps"],
                  "last_week": row["last_week"]}
        record.update(dict(zip(QUANTILES, row["quantiles"], strict=True)))
        records.append(record)
    return pd.DataFrame.from_records(records)
