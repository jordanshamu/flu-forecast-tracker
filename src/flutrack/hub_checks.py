"""Checks on the FluSight hub archive behind two design decisions (see docs/DESIGN.md).

Writes results/hub_checks.json:
  vintage_lags       for each kind of as_of label (weekday), how many days after the newest
                     week in the vintage the label falls
  ensemble_h_minus_1 for 2023-24 rounds, FluSight-ensemble's US horizon -1 forecast (the week
                     before the reference date): 95% interval width relative to its median, and
                     whether its median equals the value in the vintage labeled with that week
  us_monthly_2024    average weekly US admissions by month in 2024, from the newest vintage,
                     to show the voluntary-reporting dip (May 1 to Nov 1, 2024)
  flusight_baseline_last_value
                     FluSight-baseline's horizon-0 median is its last observed value. For each
                     development season: the share of locations and rounds where it equals week
                     R-7 in the vintage labeled R-7, and week R-14 in the vintage labeled R-14.
                     This shows which week real-time forecasters had on the due date.
  backtest_data_timing
                     for every development and held-out round: the vintage the backtest used
                     (as_of at the round's deadline, with the configured release rule), its
                     newest week, and the share of locations where FluSight-baseline's real-time
                     horizon-0 median equals that newest week's value, and equals the newest
                     week of the vintage a week older. timing is "same" when they match,
                     "behind" when the hub has no vintage for that Wednesday (the backtest used
                     an older week), "ahead" when FluSight-baseline instead matches the older
                     vintage (the backtest saw a week real-time forecasters did not have).
"""

from pathlib import Path

import pandas as pd

from .config import load_config, write_json
from .dates import deadline, season_of
from .hubformat import read_forecast, to_wide
from .paths import Paths
from .snapshots import as_of_hub, load_hub_vintages


def run(paths: Paths, hub: Path) -> dict:
    ts = pd.read_csv(hub / "target-data" / "time-series.csv",
                     usecols=["as_of", "target", "target_end_date", "location", "observation"],
                     dtype={"location": str, "as_of": str, "target_end_date": str})
    ts = ts[ts["target"] == "wk inc flu hosp"]
    labels = ts.groupby("as_of")["target_end_date"].max().reset_index()
    labels["weekday"] = pd.to_datetime(labels["as_of"]).dt.day_name()
    labels["lag_days"] = (pd.to_datetime(labels["as_of"]) - pd.to_datetime(labels["target_end_date"])).dt.days
    lags = labels.groupby(["weekday", "lag_days"]).agg(n=("as_of", "size"), first=("as_of", "min"),
                                                        last=("as_of", "max")).reset_index()

    us = ts[ts["location"] == "US"]
    rows = []
    for path in sorted((hub / "model-output" / "FluSight-ensemble").glob("*.csv")):
        R = pd.Timestamp(path.name[:10])
        if season_of(R.date()) != "2023-24":
            continue
        wide = to_wide(read_forecast(path))
        h = wide[(wide["location"] == "US") & (wide["horizon"] == -1)]
        if h.empty:
            continue
        week = (R - pd.Timedelta(days=7)).strftime("%Y-%m-%d")
        reported = us[(us["as_of"] == week) & (us["target_end_date"] == week)]["observation"]
        median = float(h[0.5].iloc[0])
        rows.append({"reference_date": R.strftime("%Y-%m-%d"), "median": median,
                     "width95_over_median": float((h[0.975].iloc[0] - h[0.025].iloc[0]) / median),
                     "reported_in_vintage": float(reported.iloc[0]) if len(reported) else None,
                     "median_equals_reported": bool(len(reported) and reported.iloc[0] == median)})
    ens = pd.DataFrame(rows)

    newest = us[us["as_of"] == us["as_of"].max()].copy()
    newest["week"] = pd.to_datetime(newest["target_end_date"])
    in_2024 = newest[newest["week"].dt.year == 2024]
    monthly = in_2024.groupby(in_2024["week"].dt.strftime("%Y-%m"))["observation"].mean().round(0)

    by_label = {lab: g.set_index(["location", "target_end_date"])["observation"] for lab, g in
                ts[ts["as_of"] < "2025-07-23"].groupby("as_of")}
    matches = {}
    for path in sorted((hub / "model-output" / "FluSight-baseline").glob("*.csv")):
        R = pd.Timestamp(path.name[:10])
        season = season_of(R.date())
        if season not in ("2023-24", "2024-25"):
            continue
        wide = to_wide(read_forecast(path))
        h0 = wide[wide["horizon"] == 0].set_index("location")[0.5]
        for lag in (7, 14):
            week = (R - pd.Timedelta(days=lag)).strftime("%Y-%m-%d")
            vintage = by_label.get(week)
            if vintage is None:
                continue
            for loc, median in h0.items():
                value = vintage.get((loc, week))
                if value is not None:
                    matches.setdefault((season, lag), []).append(float(value) == float(median))
    last_value = {f"{season} week R-{lag}": {"targets": len(v), "share_equal": round(sum(v) / len(v), 4)}
                  for (season, lag), v in sorted(matches.items())}

    timing = backtest_data_timing(paths, hub)

    out = {
        "hub_newest_vintage": str(us["as_of"].max()),
        "vintage_lags": lags.to_dict(orient="records"),
        "ensemble_h_minus_1_2023_24": {
            "rounds": int(len(ens)),
            "median_width95_over_median": float(ens["width95_over_median"].median()) if len(ens) else None,
            "rounds_where_median_equals_reported": int(ens["median_equals_reported"].sum()) if len(ens) else None,
            "by_round": rows,
        },
        "us_monthly_mean_weekly_admissions_2024": monthly.to_dict(),
        "flusight_baseline_last_value": last_value,
        "backtest_data_timing": timing,
    }
    write_json(paths.results / "hub_checks.json", out)
    return out


def _newest_values(history: pd.DataFrame) -> tuple[pd.Timestamp, pd.Series]:
    observed = history[history["value"].notna()]
    newest = observed["week"].max()
    return newest, observed[observed["week"] == newest].set_index("location")["value"]


def _share_equal(medians: pd.Series, values: pd.Series) -> float | None:
    common = medians.index.intersection(values.index)
    if not len(common):
        return None
    return round(float((medians[common].astype(float) == values[common].astype(float)).mean()), 4)


def backtest_data_timing(paths: Paths, hub: Path) -> list[dict]:
    hub_cfg = load_config(paths, "pipeline")["hub_vintages"]
    vintages = load_hub_vintages(hub / "target-data" / "time-series.csv", hub_cfg)
    seasons = {s for stage in load_config(paths, "backtest")["seasons"].values() for s in stage}
    rows = []
    for path in sorted((hub / "model-output" / "FluSight-baseline").glob("*.csv")):
        R = pd.Timestamp(path.name[:10])
        if season_of(R.date()) not in seasons:
            continue
        used = as_of_hub(vintages, deadline(R.date()))
        older = as_of_hub(vintages, deadline(R.date()) - pd.Timedelta(days=7))
        if used is None:
            continue
        wide = to_wide(read_forecast(path))
        medians = wide[wide["horizon"] == 0].set_index("location")[0.5]
        newest, values = _newest_values(used)
        share_used = _share_equal(medians, values)
        share_older = _share_equal(medians, _newest_values(older)[1]) if older is not None else None
        if newest < R - pd.Timedelta(days=7):
            timing = "behind"
        elif share_used is not None and share_used < 0.5 and (share_older or 0) >= 0.5:
            timing = "ahead"
        else:
            timing = "same"
        rows.append({"reference_date": R.strftime("%Y-%m-%d"), "season": season_of(R.date()),
                     "vintage_used": str(used["released"].iloc[0].date()), "newest_week": str(newest.date()),
                     "share_equal_newest_week": share_used, "share_equal_week_older_vintage": share_older,
                     "timing": timing})
    return rows
