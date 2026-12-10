"""Build the small test fixtures from a local copy of the FluSight hub.

    python tests/fixtures/build_fixtures.py /path/to/FluSight-forecast-hub

Counts come from the hub's newest time-series.csv vintage. Two things are made up and marked
as such: the reporting-hospital counts (the hub does not publish them) and the small changes
that turn one vintage into a preliminary pull, an official pull and a revision.

Outputs (all in tests/fixtures/):
  hub_time_series.csv.gz        hub vintages for US, AZ (04) and PR (72), weeks from 2025-01-04
  nhsn_prelim_20261104.csv      preliminary pull, data through 2026-10-31 (one week behind)
  nhsn_prelim_20261111.csv      preliminary pull, data through 2026-11-07
  nhsn_official_20261212.csv    official pull, data through 2026-12-05, with revisions
  flusight/<model>_2026-11-14.csv.gz   FluSight-ensemble and FluSight-baseline rows (CC-BY-4.0)
"""

import csv
import sys
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path(__file__).resolve().parent
FIRST_WEEK = "2025-08-02"
EXTRA_ROWS = {"GU": 3, "Region 1": 500}  # rows NHSN publishes that are not FluSight locations


def socrata_csv(frame: pd.DataFrame, path: Path) -> None:
    """Write the way data.cdc.gov's CSV endpoint does: header of field names, every value quoted."""
    out = frame.copy()
    out["weekendingdate"] = pd.to_datetime(out["weekendingdate"]).dt.strftime("%Y-%m-%dT00:00:00.000")
    for col in ("totalconfflunewadm", "totalconfflunewadmhosprep"):
        out[col] = out[col].map(lambda v: "" if pd.isna(v) else str(int(v)))
    out.to_csv(path, index=False, quoting=csv.QUOTE_ALL)


def nhsn_pull(final: pd.DataFrame, locations: pd.DataFrame, last_week: str, noise_seed: int | None) -> pd.DataFrame:
    abbr = dict(zip(locations["location"], locations["abbreviation"], strict=True))
    pop = dict(zip(locations["location"], locations["population"], strict=True))
    rows = final[(final["week"] >= FIRST_WEEK) & (final["week"] <= last_week) & (final["location"] != "US")].copy()
    if noise_seed is not None:  # made-up revisions to the four newest weeks
        rng = np.random.default_rng(noise_seed)
        recent = rows["week"] >= sorted(rows["week"].unique())[-4]
        rows.loc[recent, "value"] = (rows.loc[recent, "value"] * rng.uniform(0.9, 1.0, recent.sum())).round()
    rows["jurisdiction"] = rows["location"].map(abbr)
    rows["totalconfflunewadmhosprep"] = rows["location"].map(lambda c: max(3, round(pop[c] / 60000)))  # made up
    out = rows.rename(columns={"week": "weekendingdate", "value": "totalconfflunewadm"})
    out = out[["weekendingdate", "jurisdiction", "totalconfflunewadm", "totalconfflunewadmhosprep"]]
    extra = []
    for week, group in out.groupby("weekendingdate"):
        for name, count in EXTRA_ROWS.items():
            extra.append({"weekendingdate": week, "jurisdiction": name, "totalconfflunewadm": count,
                          "totalconfflunewadmhosprep": 2})
        extra.append({"weekendingdate": week, "jurisdiction": "USA",
                      "totalconfflunewadm": group["totalconfflunewadm"].sum() + EXTRA_ROWS["GU"],
                      "totalconfflunewadmhosprep": group["totalconfflunewadmhosprep"].sum() + 2})
    out = pd.concat([out, pd.DataFrame(extra)], ignore_index=True)
    return out.sort_values(["weekendingdate", "jurisdiction"]).reset_index(drop=True)


def main(hub: Path) -> None:
    locations = pd.read_csv(hub / "auxiliary-data/locations.csv", dtype={"location": str})
    ts = pd.read_csv(hub / "target-data/time-series.csv", dtype={"location": str, "as_of": str,
                                                                     "target_end_date": str})
    ts = ts[ts["target"] == "wk inc flu hosp"]

    subset = ts[ts["location"].isin(["US", "04", "72"]) & (ts["target_end_date"] >= "2025-01-04")]
    subset = subset[["as_of", "target", "target_end_date", "location", "location_name", "observation",
                     "weekly_rate"]]
    subset.to_csv(OUT / "hub_time_series.csv.gz", index=False)

    final = ts[ts["as_of"] == ts["as_of"].max()].rename(columns={"target_end_date": "week",
                                                                  "observation": "value"})
    socrata_csv(nhsn_pull(final, locations, "2026-10-31", noise_seed=1), OUT / "nhsn_prelim_20261104.csv")
    socrata_csv(nhsn_pull(final, locations, "2026-11-07", noise_seed=2), OUT / "nhsn_prelim_20261111.csv")
    socrata_csv(nhsn_pull(final, locations, "2026-12-05", noise_seed=None), OUT / "nhsn_official_20261212.csv")

    (OUT / "flusight").mkdir(exist_ok=True)
    for model in ("FluSight-ensemble", "FluSight-baseline"):
        f = pd.read_csv(hub / f"model-output/{model}/2026-11-14-{model}.csv",
                        dtype={"location": str, "output_type_id": str})
        f = f[(f["target"] == "wk inc flu hosp") & (f["output_type"] == "quantile")]
        f.to_csv(OUT / "flusight" / f"{model}_2026-11-14.csv.gz", index=False)
    print("fixtures written to", OUT)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
