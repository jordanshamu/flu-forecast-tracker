"""FluSight hub format: build forecast files and check them before anything is written.

Rules come from the hub's model-output/README.md and hub-config (checked 2026-12-10):
- columns exactly: reference_date, target, horizon, target_end_date, location, output_type,
  output_type_id, value
- target "wk inc flu hosp", output_type "quantile", the 23 quantile levels, horizons -1..3
- target_end_date = reference_date + 7 x horizon
- values are non-negative integers, non-decreasing across quantile levels, and at most
  popn_frac_max (0.5%) of the location's population
- file name YYYY-MM-DD-team-model.csv; team and model each under 15 characters, letters,
  digits and underscores only
"""

import re
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

TARGET = "wk inc flu hosp"
COLUMNS = ["reference_date", "target", "horizon", "target_end_date", "location", "output_type",
           "output_type_id", "value"]
QUANTILES = (0.01, 0.025, 0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.35, 0.4, 0.45, 0.5,
             0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95, 0.975, 0.99)
QUANTILE_IDS = tuple(f"{q:g}" for q in QUANTILES)  # "0.01", "0.025", ..., "0.99"
VALID_HORIZONS = (-1, 0, 1, 2, 3)
NAME_PART = re.compile(r"^[A-Za-z0-9_]{1,14}$")
FILE_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})-([A-Za-z0-9_]+)-([A-Za-z0-9_]+)\.csv$")


def file_name(reference_date: date, team: str, model: str) -> str:
    for part in (team, model):
        if not NAME_PART.match(part):
            raise ValueError(f"team/model name {part!r} must be under 15 characters: letters, digits, _")
    return f"{reference_date.isoformat()}-{team}-{model}.csv"


def to_hub_frame(reference_date: date, quantiles: pd.DataFrame) -> pd.DataFrame:
    """Wide quantiles (one row per location and horizon, one column per level) to hub rows.

    Values are rounded to integers and made non-decreasing across levels.
    """
    values = quantiles[list(QUANTILES)].to_numpy(dtype=float)
    values = np.maximum.accumulate(np.clip(np.rint(values), 0, None), axis=1).astype(np.int64)
    n_levels = len(QUANTILES)
    horizons = quantiles["horizon"].astype(int).to_numpy()
    return pd.DataFrame({
        "reference_date": reference_date.isoformat(),
        "target": TARGET,
        "horizon": np.repeat(horizons, n_levels),
        "target_end_date": [(reference_date + timedelta(days=7 * int(h))).isoformat()
                            for h in np.repeat(horizons, n_levels)],
        "location": np.repeat(quantiles["location"].astype(str).to_numpy(), n_levels),
        "output_type": "quantile",
        "output_type_id": np.tile(QUANTILE_IDS, len(quantiles)),
        "value": values.reshape(-1),
    })[COLUMNS]


def check_forecast(frame: pd.DataFrame, reference_date: date, population: dict[str, int],
                   popn_frac_max: float, name: str | None = None) -> list[str]:
    """All format problems found; an empty list means the file is valid."""
    errors = []
    if list(frame.columns) != COLUMNS:
        return [f"columns {list(frame.columns)} != {COLUMNS}"]
    if frame.empty:
        return ["no rows"]
    if name is not None:
        match = FILE_NAME.match(name)
        if not match:
            errors.append(f"file name {name!r} is not YYYY-MM-DD-team-model.csv")
        else:
            if match.group(1) != reference_date.isoformat():
                errors.append(f"file name date {match.group(1)} != reference_date {reference_date}")
            for part in match.group(2, 3):
                if not NAME_PART.match(part):
                    errors.append(f"team/model {part!r} must be under 15 characters: letters, digits, _")

    if reference_date.weekday() != 5:
        errors.append(f"reference_date {reference_date} is not a Saturday")
    if set(frame["reference_date"].astype(str)) != {reference_date.isoformat()}:
        errors.append("reference_date column does not match")
    if set(frame["target"]) != {TARGET}:
        errors.append(f"target must be {TARGET!r}")
    if set(frame["output_type"]) != {"quantile"}:
        errors.append("output_type must be 'quantile'")

    horizon = pd.to_numeric(frame["horizon"], errors="coerce")
    if horizon.isna().any() or not set(horizon.astype(int)) <= set(VALID_HORIZONS):
        errors.append(f"horizons must be in {VALID_HORIZONS}")
        return errors
    expected_end = [(reference_date + timedelta(days=7 * int(h))).isoformat() for h in horizon]
    if (frame["target_end_date"].astype(str).to_numpy() != np.array(expected_end)).any():
        errors.append("target_end_date != reference_date + 7 x horizon")

    unknown = set(frame["location"].astype(str)) - set(population)
    if unknown:
        errors.append(f"unknown locations {sorted(unknown)}")

    ids = frame["output_type_id"].astype(str)
    if not set(ids) <= set(QUANTILE_IDS):
        errors.append(f"unexpected quantile levels {sorted(set(ids) - set(QUANTILE_IDS))}")
    if frame.duplicated(["location", "horizon", "output_type_id"]).any():
        errors.append("duplicate rows for a location, horizon and quantile level")

    value = pd.to_numeric(frame["value"], errors="coerce")
    if value.isna().any():
        errors.append("value has missing or non-numeric entries")
        return errors
    if (value < 0).any():
        errors.append("negative values")
    if (value != np.floor(value)).any():
        errors.append("values must be integers")

    level = ids.map({qid: q for qid, q in zip(QUANTILE_IDS, QUANTILES, strict=True)})
    work = pd.DataFrame({"location": frame["location"].astype(str), "horizon": horizon, "level": level,
                         "value": value})
    for (loc, h), group in work.groupby(["location", "horizon"]):
        if len(group) != len(QUANTILES) or group["level"].isna().any():
            errors.append(f"{loc} horizon {h}: needs all {len(QUANTILES)} quantile levels")
            continue
        if (np.diff(group.sort_values("level")["value"].to_numpy()) < 0).any():
            errors.append(f"{loc} horizon {h}: quantiles decrease")
    limit = work["location"].map(lambda c: popn_frac_max * population.get(c, np.inf))
    over = work[work["value"] > limit]
    if not over.empty:
        errors.append(f"{len(over)} values above {popn_frac_max:.1%} of population, e.g. "
                      f"{over.iloc[0]['location']} = {over.iloc[0]['value']:.0f}")
    return errors


def write_forecast(frame: pd.DataFrame, path: Path, reference_date: date, population: dict[str, int],
                   popn_frac_max: float) -> None:
    """Check, then write. Refuses to overwrite: a committed forecast is never changed."""
    errors = check_forecast(frame, reference_date, population, popn_frac_max, name=path.name)
    if errors:
        raise ValueError(f"{path.name} fails the hub format check: " + "; ".join(errors[:5]))
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x", newline="") as fh:  # "x" fails if the file exists
        frame.to_csv(fh, index=False)


def read_forecast(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, dtype={"location": str, "output_type_id": str, "reference_date": str,
                                    "target_end_date": str})


def to_wide(frame: pd.DataFrame) -> pd.DataFrame:
    """Hub rows to one row per (reference_date, location, horizon) with a column per level (float)."""
    q = frame[(frame["target"] == TARGET) & (frame["output_type"] == "quantile")].copy()
    q["level"] = q["output_type_id"].astype(float)
    wide = q.pivot_table(index=["reference_date", "location", "horizon", "target_end_date"],
                         columns="level", values="value", aggfunc="first")
    wide = wide.reindex(columns=list(QUANTILES))
    return wide.reset_index()
