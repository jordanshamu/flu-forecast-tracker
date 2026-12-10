"""Build the small test fixtures from a local copy of the FluSight hub.

    python tests/fixtures/build_fixtures.py /path/to/FluSight-forecast-hub

These are simulated NHSN pulls, not real ones: none was downloaded from data.cdc.gov. The
real format (checked against the first real pulls on 2026-12-10) is copied: field names as the
header, every value quoted, dates as 2026-12-05T00:00:00.000, admissions as "38.0", hospital
counts as "22", and the same 67 jurisdictions (52 FluSight locations, USA, AS, GU, MP, VI and
Regions 1-10).

Real: the state counts, taken from the hub's newest time-series.csv vintage.
Made up: reporting-hospital counts, territory and region counts, and the small changes that
make an earlier pull differ from a later one (so revisions can be tested).

Outputs (all in tests/fixtures/):
  hub_time_series.csv.gz                    hub vintages for US, AZ (04), PR (72), weeks from 2025-01-04
  nhsn_prelim_sim_through_2026-10-31.csv    simulated preliminary pull ending 2026-10-31
  nhsn_prelim_sim_through_2026-11-07.csv    simulated preliminary pull ending 2026-11-07
  nhsn_official_sim_through_2026-12-05.csv  simulated official pull ending 2026-12-05 (unchanged counts)
  flusight/<model>_2026-11-14.csv.gz        FluSight-ensemble and FluSight-baseline rows (CC-BY-4.0)
"""

import csv
import sys
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path(__file__).resolve().parent
FIRST_WEEK = "2025-08-02"
TERRITORIES = {"AS": 0, "GU": 3, "MP": 1, "VI": 2}  # made up; in USA but not in the FluSight national sum
REGIONS = {f"Region {i}": 500 for i in range(1, 11)}  # made up; ignored by the pipeline
NATIONAL_EXTRA = sum(TERRITORIES.values())


def socrata_csv(frame: pd.DataFrame, path: Path) -> None:
    """Write the way data.cdc.gov's CSV endpoint does: header of field names, every value quoted."""
    out = frame.copy()
    out["weekendingdate"] = pd.to_datetime(out["weekendingdate"]).dt.strftime("%Y-%m-%dT00:00:00.000")
    out["totalconfflunewadm"] = out["totalconfflunewadm"].map(lambda v: "" if pd.isna(v) else f"{float(v):.1f}")
    out["totalconfflunewadmhosprep"] = out["totalconfflunewadmhosprep"].map(lambda v: "" if pd.isna(v) else str(int(v)))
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
        for name, count in (TERRITORIES | REGIONS).items():
            extra.append({"weekendingdate": week, "jurisdiction": name, "totalconfflunewadm": count,
                          "totalconfflunewadmhosprep": 2})
        extra.append({"weekendingdate": week, "jurisdiction": "USA",
                      "totalconfflunewadm": group["totalconfflunewadm"].sum() + NATIONAL_EXTRA,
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
    for last_week, kind, seed in (("2026-10-31", "prelim", 1), ("2026-11-07", "prelim", 2),
                                  ("2026-12-05", "official", None)):
        socrata_csv(nhsn_pull(final, locations, last_week, noise_seed=seed),
                    OUT / f"nhsn_{kind}_sim_through_{last_week}.csv")

    (OUT / "flusight").mkdir(exist_ok=True)
    for model in ("FluSight-ensemble", "FluSight-baseline"):
        f = pd.read_csv(hub / f"model-output/{model}/2026-11-14-{model}.csv",
                        dtype={"location": str, "output_type_id": str})
        f = f[(f["target"] == "wk inc flu hosp") & (f["output_type"] == "quantile")]
        f.to_csv(OUT / "flusight" / f"{model}_2026-11-14.csv.gz", index=False)
    print("fixtures written to", OUT)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
