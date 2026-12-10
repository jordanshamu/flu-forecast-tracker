"""Turn saved pulls into tidy data, and answer "what was known at time t?" with as_of().

Tidy ("long") data has one row per location and week:
    location  FIPS string or "US"
    week      Saturday that ends the reporting week (pandas Timestamp)
    value     confirmed flu admissions that week
    hospitals hospitals reporting flu admissions (NaN for hub vintages, which do not carry it)
    released  UTC time the value became available to us

The national value is the sum of the 50 states, DC and Puerto Rico, as FluSight defines it,
and is missing for any week where one of those 52 is missing.
"""

import gzip
import io
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from .config import read_jsonl
from .dates import ET
from .locations import NATIONAL, abbreviation_to_fips, state_codes
from .paths import Paths

LONG_COLUMNS = ["location", "week", "value", "hospitals", "released"]


def utc_timestamp(value) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")


# ------------------------------------------------------------------ our own snapshots


def snapshot_records(paths: Paths, dataset: str | None = None) -> list[dict]:
    records = read_jsonl(paths.snapshot_index)
    return [r for r in records if dataset is None or r["dataset"] == dataset]


def latest_record(records: list[dict], when=None, dataset: str | None = None) -> dict | None:
    cutoff = utc_timestamp(when) if when is not None else None
    usable = [
        r for r in records
        if (dataset is None or r["dataset"] == dataset)
        and (cutoff is None or utc_timestamp(r["pulled_at"]) <= cutoff)
    ]
    return max(usable, key=lambda r: r["pulled_at"]) if usable else None


def read_raw_snapshot(paths: Paths, record: dict) -> pd.DataFrame:
    raw = gzip.decompress((paths.root / record["file"]).read_bytes())
    return pd.read_csv(io.BytesIO(raw), dtype=str, keep_default_na=False, na_values=[""])


def nhsn_to_long(raw: pd.DataFrame, locations: pd.DataFrame, released) -> pd.DataFrame:
    """Map NHSN jurisdictions to hub locations and add the national total of the 52."""
    fips = abbreviation_to_fips(locations)
    states = raw[raw["jurisdiction"].isin(fips)].copy()
    states["location"] = states["jurisdiction"].map(fips)
    states["week"] = pd.to_datetime(states["weekendingdate"].str[:10])
    states["value"] = pd.to_numeric(states["totalconfflunewadm"], errors="coerce")
    states["hospitals"] = pd.to_numeric(states["totalconfflunewadmhosprep"], errors="coerce")
    states = states[["location", "week", "value", "hospitals"]]

    n_states = len(state_codes(locations))
    national = states.groupby("week")[["value", "hospitals"]].sum(min_count=n_states).reset_index()
    national.insert(0, "location", NATIONAL)

    out = pd.concat([states, national], ignore_index=True)
    out["released"] = utc_timestamp(released)
    return out[LONG_COLUMNS].sort_values(["location", "week"]).reset_index(drop=True)


def snapshot_long(paths: Paths, record: dict, locations: pd.DataFrame) -> pd.DataFrame:
    return nhsn_to_long(read_raw_snapshot(paths, record), locations, record["pulled_at"])


def passed_validation(paths: Paths) -> set[str]:
    """Pulls whose validation passed (results/validation/log.jsonl)."""
    return {r["file"] for r in read_jsonl(paths.results / "validation" / "log.jsonl") if r["ok"]}


def usable_records(paths: Paths, dataset: str | None = None) -> list[dict]:
    """Pulls that passed validation. A pull that failed, or that was never checked (for example
    because a run stopped between saving and checking it), is kept but never used."""
    passed = passed_validation(paths)
    return [r for r in snapshot_records(paths, dataset) if r["file"] in passed]


def as_of_snapshots(paths: Paths, when, locations: pd.DataFrame) -> pd.DataFrame | None:
    """Newest value of every location-week among our pulls made at or before `when`.

    Only the newest pull of each dataset matters, because every pull is a full time series.
    Where the preliminary and official pulls overlap, the more recent pull wins. Only pulls
    that passed validation are used.
    """
    records = usable_records(paths)
    frames = []
    for dataset in sorted({r["dataset"] for r in records}):
        record = latest_record(records, when, dataset)
        if record is not None:
            frames.append(snapshot_long(paths, record, locations))
    if not frames:
        return None
    combined = pd.concat(frames, ignore_index=True).sort_values("released", kind="stable")
    combined = combined.drop_duplicates(["location", "week"], keep="last")
    return combined.sort_values(["location", "week"]).reset_index(drop=True)


# ------------------------------------------------------------------ FluSight hub vintages


def hub_release_time(label: date, hub_cfg: dict) -> pd.Timestamp:
    """When a time-series.csv vintage became available.

    Up to 2025-07-05 the as_of label is a Saturday and the vintage holds data through that same
    Saturday; it is treated as released saturday_label_release_lag_days later (Wednesday, label
    + 4; see docs/DESIGN.md). After that date the label is the release date.
    """
    until = pd.Timestamp(hub_cfg["saturday_label_until"]).date()
    release_day = label
    if label <= until and label.weekday() == 5:
        release_day = label + timedelta(days=hub_cfg["saturday_label_release_lag_days"])
    hour, minute = (int(x) for x in hub_cfg["release_time_et"].split(":"))
    local = datetime(release_day.year, release_day.month, release_day.day, hour, minute, tzinfo=ET)
    return pd.Timestamp(local).tz_convert("UTC")


def load_hub_vintages(time_series_csv: Path, hub_cfg: dict) -> pd.DataFrame:
    """Every vintage of the hub's weekly flu admissions, with a release time per vintage."""
    ts = pd.read_csv(
        time_series_csv,
        usecols=["as_of", "target", "target_end_date", "location", "observation"],
        dtype={"location": str, "as_of": str, "target_end_date": str},
    )
    ts = ts[ts["target"] == "wk inc flu hosp"]
    labels = sorted(ts["as_of"].unique())
    released = {lab: hub_release_time(date.fromisoformat(lab), hub_cfg) for lab in labels}
    ts = ts.reset_index(drop=True)
    return pd.DataFrame({
        "label": ts["as_of"],
        "location": ts["location"],
        "week": pd.to_datetime(ts["target_end_date"]),
        "value": ts["observation"].astype(float),
        "hospitals": float("nan"),
        "released": pd.to_datetime(ts["as_of"].map(released), utc=True),  # keeps the UTC timezone
    })


def as_of_hub(vintages: pd.DataFrame, when) -> pd.DataFrame | None:
    """The single newest hub vintage released at or before `when`."""
    cutoff = utc_timestamp(when)
    usable = vintages.loc[vintages["released"] <= cutoff, ["label", "released"]]
    if usable.empty:
        return None
    label = usable.sort_values("released")["label"].iloc[-1]
    out = vintages[vintages["label"] == label]
    return out[LONG_COLUMNS].sort_values(["location", "week"]).reset_index(drop=True)


# ------------------------------------------------------------------ the one entry point


def as_of(paths: Paths, when, locations: pd.DataFrame, hub_vintages: pd.DataFrame | None = None):
    """Data exactly as known at `when` (a UTC time).

    Our own pulls are used once any exists from before `when`; before that, the hub's vintages.
    Every row returned has released <= when. Returns None if nothing was known yet.
    """
    ours = as_of_snapshots(paths, when, locations)
    if ours is not None:
        return ours
    if hub_vintages is not None:
        return as_of_hub(hub_vintages, when)
    return None
