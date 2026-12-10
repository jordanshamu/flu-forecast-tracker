"""Checks run on every pull. A failure stops the job and raises an alert; it never falls back silently.

Failures: wrong columns, a pull that may be cut off, dates that are not Saturdays or are in the
future, duplicate jurisdiction-week rows, an expected jurisdiction missing, a negative count, or
a missing count for a jurisdiction whose hospitals reported that week.
Warnings (recorded, not fatal): the national row differs from the sum of the 52 locations, or a
jurisdiction has no count and no reporting hospitals.
"""

from dataclasses import asdict, dataclass, field

import pandas as pd

from .locations import abbreviation_to_fips
from .snapshots import utc_timestamp


@dataclass
class ValidationReport:
    dataset: str
    file: str
    failures: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    national_vs_sum: list[dict] = field(default_factory=list)
    hospitals_reporting: dict = field(default_factory=dict)
    profile: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.failures

    def to_dict(self) -> dict:
        out = asdict(self)
        out["ok"] = self.ok
        return out


def validate_pull(raw: pd.DataFrame, record: dict, locations: pd.DataFrame, pipeline_cfg: dict,
                  now) -> ValidationReport:
    nhsn = pipeline_cfg["nhsn"]
    report = ValidationReport(dataset=record["dataset"], file=record["file"])

    report.profile = {"columns": list(raw.columns), "rows": int(len(raw))}
    if "jurisdiction" in raw:
        report.profile["jurisdictions"] = sorted(raw["jurisdiction"].dropna().unique().tolist())
    if "weekendingdate" in raw:
        dates = raw["weekendingdate"].str[:10]
        report.profile |= {"first_week": dates.min(), "latest_week": dates.max(), "n_weeks": int(dates.nunique()),
                           "rows_latest_week": int((dates == dates.max()).sum()),
                           "example_raw_row": raw.iloc[-1].to_dict()}

    expected = list(nhsn["columns"])
    if sorted(raw.columns) != sorted(expected):
        report.failures.append(f"columns {sorted(raw.columns)} != expected {sorted(expected)}")
        return report
    if len(raw) >= nhsn["limit"]:
        report.failures.append(f"{len(raw)} rows reached the {nhsn['limit']}-row limit; pull may be cut off")

    weeks = pd.to_datetime(raw["weekendingdate"].str[:10], errors="coerce")
    if weeks.isna().any():
        report.failures.append(f"{int(weeks.isna().sum())} rows have an unreadable weekendingdate")
        return report
    if (weeks.dt.weekday != 5).any():
        report.failures.append("some weekendingdate values are not Saturdays")
    if weeks.max() > utc_timestamp(now).tz_localize(None):
        report.failures.append(f"weekendingdate {weeks.max().date()} is in the future")

    value = pd.to_numeric(raw["totalconfflunewadm"], errors="coerce")
    hospitals = pd.to_numeric(raw["totalconfflunewadmhosprep"], errors="coerce")
    for name, series in (("totalconfflunewadm", value), ("totalconfflunewadmhosprep", hospitals)):
        negative = int((series < 0).sum())
        if negative:
            report.failures.append(f"{negative} negative values in {name}")

    frame = pd.DataFrame({"jurisdiction": raw["jurisdiction"], "week": weeks, "value": value,
                          "hospitals": hospitals})
    duplicates = int(frame.duplicated(["jurisdiction", "week"]).sum())
    if duplicates:  # a repeated state-week would be counted twice in the national total
        report.failures.append(f"{duplicates} duplicate jurisdiction-week rows")
    window_weeks = sorted(frame["week"].unique())[-pipeline_cfg["validation"]["window_weeks"]:]
    recent = frame[frame["week"].isin(window_weeks)]

    fips = abbreviation_to_fips(locations)
    expected_codes = sorted(fips) + [nhsn["national_jurisdiction"]]
    report.profile["not_flusight_locations"] = [j for j in report.profile.get("jurisdictions", [])
                                                if j not in expected_codes]
    for week in window_weeks:
        present = set(recent.loc[recent["week"] == week, "jurisdiction"])
        missing = [code for code in expected_codes if code not in present]
        if missing:
            report.failures.append(f"week {pd.Timestamp(week).date()}: jurisdictions missing: {missing}")

    states = recent[recent["jurisdiction"].isin(fips)]
    no_count = states[states["value"].isna()]
    for row in no_count.itertuples():
        where = f"{row.jurisdiction} week {row.week.date()}"
        if row.hospitals > 0:
            report.failures.append(f"{where}: count missing although {int(row.hospitals)} hospitals reported")
        else:
            report.warnings.append(f"{where}: no count and no reporting hospitals")

    national = recent[recent["jurisdiction"] == nhsn["national_jurisdiction"]].set_index("week")["value"]
    state_sum = states.groupby("week")["value"].sum(min_count=len(fips))
    for week in window_weeks:
        nat, total = national.get(week), state_sum.get(week)
        if pd.isna(nat) or pd.isna(total):
            continue
        diff = float(nat - total)
        report.national_vs_sum.append({"week": str(pd.Timestamp(week).date()), "national": float(nat),
                                       "sum_52": float(total), "difference": diff})
        if diff != 0:
            report.warnings.append(
                f"week {pd.Timestamp(week).date()}: {nhsn['national_jurisdiction']} row {nat:.0f} "
                f"differs from the sum of the 52 locations {total:.0f} by {diff:+.0f}")

    latest = frame[frame["week"] == frame["week"].max()]
    report.hospitals_reporting = {
        "week": str(frame["week"].max().date()),
        "by_jurisdiction": {r.jurisdiction: (None if pd.isna(r.hospitals) else int(r.hospitals))
                            for r in latest.itertuples() if r.jurisdiction in fips},
    }
    return report
