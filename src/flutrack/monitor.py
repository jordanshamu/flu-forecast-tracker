"""Alert conditions, and syncing them to GitHub issues labelled "alert".

Each alert has a stable key (for example "stale-data-2026-12-26"). If an open issue already
carries that key in its title, the run adds a comment to it; otherwise it opens a new issue.
Issues are closed by hand once the cause is understood.
"""

import json
import subprocess
from dataclasses import asdict, dataclass

import pandas as pd

from .config import append_jsonl
from .dates import utc_now
from .locations import NATIONAL
from .paths import Paths

LABEL = "alert"


@dataclass
class Alert:
    key: str
    title: str
    body: str

    @property
    def issue_title(self) -> str:
        return f"[{self.key}] {self.title}"


def forecast_alerts(outcome: dict) -> list[Alert]:
    R, status = outcome["reference_date"], outcome["status"]
    alerts = []
    problem = outcome.get("data_problem")
    if status in ("validation_failed", "download_failed"):
        return [Alert("validation", "Data validation or download failed; no forecast made yet",
                      f"Snapshot `{outcome.get('snapshot')}`:\n\n" + "\n".join(f"- {f}" for f in outcome["failures"])
                      + "\n\nLater runs will retry; the last run before the deadline uses the newest valid pull.")]
    if status == "missed_deadline":
        return [Alert(f"missed-{R}", f"No forecast for {R} before the deadline",
                      "The run reached the 11 PM ET deadline without a committed forecast. It cannot be made up.")]
    if status == "incomplete_round":
        return [Alert(f"incomplete-{R}", f"Round {R} has files but no meta.json",
                      "An earlier run stopped part way. Runs will not write into that folder; look at it by hand "
                      "before the deadline.")]
    if status == "no_valid_data":
        return [Alert(f"missed-{R}", f"No valid data to forecast {R}", "No pull has ever passed validation.")]
    if problem and status == "forecast":
        alerts.append(Alert("validation", f"Final run for {R} used the newest valid pull",
                            f"This week's pull had a problem ({problem['kind']}):\n\n"
                            + "\n".join(f"- {f}" for f in problem["failures"])
                            + "\n\nThe forecast used the newest pull that passed validation (stale_data: true)."))
    errors = outcome.get("model_errors") or {}
    if outcome.get("fallback") and status == "forecast":
        alerts.append(Alert(f"fallback-{R}", f"Primary model failed for {R}; baseline committed as primary",
                            "meta.json has fallback: true.\n\n"
                            + "\n".join(f"- {m}: {'; '.join(e)}" for m, e in errors.items())))
    elif errors:
        alerts.append(Alert(f"model-errors-{R}", f"Some models failed for {R}",
                            "\n".join(f"- {m}: {'; '.join(e)}" for m, e in errors.items())))
    if status == "primary_failed":
        alerts.append(Alert(f"missed-{R}", f"Primary and baseline both failed for {R}; no forecast",
                            "\n".join(f"- {m}: {'; '.join(e)}" for m, e in errors.items())))
    if status == "forecast" and outcome.get("stale_data"):
        alerts.append(Alert(f"stale-data-{R}", f"Forecast for {R} made without the newest week",
                            "The forecast used older data than the newest week expected; meta.json has "
                            "stale_data: true."))
    return alerts


def scoring_alerts(outcome: dict) -> list[Alert]:
    if outcome["status"] == "validation_failed":
        return [Alert("validation", "Data validation failed; scoring skipped",
                      f"Snapshot `{outcome.get('snapshot')}` failed:\n\n" +
                      "\n".join(f"- {f}" for f in outcome["failures"]))]
    return []


def stale_official_alert(latest_truth_week: str, now) -> list[Alert]:
    """Saturday check: Friday's official release should include the week that ended 7 days ago."""
    expected = (pd.Timestamp(now).tz_convert(None).normalize() - pd.Timedelta(days=7))
    expected = expected - pd.Timedelta(days=(expected.weekday() - 5) % 7)  # back to a Saturday
    if pd.Timestamp(latest_truth_week) < expected:
        return [Alert(f"stale-official-{expected.date()}", "Official data is behind",
                      f"Newest week in the official pull is {latest_truth_week}; expected {expected.date()}.")]
    return []


def revision_alerts(changes: pd.DataFrame | None, cfg: dict) -> list[Alert]:
    if changes is None or changes.empty:
        return []
    c = cfg["revision"]
    big = changes[(changes["change"].abs() >= c["min_change"])
                  & ((changes["pct_change"].abs() >= c["min_fraction"]) | changes["old_value"].isna())]
    if big.empty:
        return []
    lines = [f"- {r.location} week {r.week}: {r.old_value:.0f} -> {r.new_value:.0f}" for r in big.itertuples()]
    return [Alert("large-revision", f"{len(big)} past weeks revised beyond the threshold",
                  f"Dataset `{big['dataset'].iloc[0]}`, new pull `{big['new_file'].iloc[0]}`:\n\n" +
                  "\n".join(lines[:60]))]


def hospital_drop_alerts(snapshot: pd.DataFrame, cfg: dict) -> list[Alert]:
    """snapshot: tidy data from one pull (with the hospitals column).

    The newest week of every pull is incomplete (hospitals report late), so the drop is judged
    on the second-newest week, against the median of the baseline_weeks before it, and must
    also hold in the newest week.
    """
    c = cfg["hospital_drop"]
    states = snapshot[snapshot["location"] != NATIONAL].pivot(index="week", columns="location", values="hospitals")
    if len(states) < c["baseline_weeks"] + 2:
        return []
    newest, judged = states.iloc[-1], states.iloc[-2]
    before = states.iloc[-2 - c["baseline_weeks"]:-2].median()
    drop_judged, drop_newest = 1 - judged / before, 1 - newest / before
    flagged = drop_judged[(before >= c["min_hospitals"]) & (drop_judged >= c["fraction"])
                          & (drop_newest >= c["fraction"])]
    if flagged.empty:
        return []
    week = states.index[-2].date()
    lines = [f"- {loc}: {before[loc]:.0f} -> {judged[loc]:.0f} hospitals ({drop_judged[loc]:.0%} fewer), "
             f"{newest[loc]:.0f} in the newest week" for loc in flagged.index]
    return [Alert(f"hospital-drop-{week}", f"Reporting hospitals dropped sharply in week {week}", "\n".join(lines))]


def performance_alerts(summary: dict, cfg: dict) -> list[Alert]:
    alerts = []
    rolling = summary.get("rolling_relative_wis")
    if rolling and rolling["ratio"] > cfg["rolling_relative_wis"]["threshold"]:
        alerts.append(Alert("relative-wis", "Rolling relative WIS above 1",
                            f"Primary vs FluSight-baseline over the last {rolling['n_dates']} reference dates: "
                            f"{rolling['ratio']:.2f} on {rolling['n_targets']} targets."))
    cov = summary.get("coverage95_recent")
    if cov and cov["n_targets"] and cov["value"] < cfg["coverage95"]["threshold"]:
        alerts.append(Alert("coverage95", "95% interval coverage below 80%",
                            f"{cov['value']:.0%} of {cov['n_targets']} targets in weeks {cov['weeks'][0]} to "
                            f"{cov['weeks'][-1]} fell inside the 95% interval."))
    return alerts


def missing_forecast_alert(paths: Paths, reference_date: str) -> list[Alert]:
    if (paths.live / reference_date / "meta.json").exists():
        return []
    return [Alert(f"missing-{reference_date}", f"No forecast committed for {reference_date}",
                  "The Thursday check found no forecasts/<reference_date>/meta.json after the deadline.")]


def record(paths: Paths, alerts: list[Alert], source: str) -> None:
    for alert in alerts:
        append_jsonl(paths.results / "alerts" / "log.jsonl",
                     {"at": utc_now().strftime("%Y-%m-%dT%H:%M:%SZ"), "source": source} | asdict(alert))


def sync_issues(alerts: list[Alert], run_url: str | None, runner=subprocess.run) -> None:
    """Open or comment on GitHub issues with the gh CLI (needs GH_TOKEN with issues: write)."""
    if not alerts:
        return
    runner(["gh", "label", "create", LABEL, "--color", "B60205", "--description", "Automated monitoring alert",
            "--force"], check=True, capture_output=True)
    listing = runner(["gh", "issue", "list", "--label", LABEL, "--state", "open", "--json", "number,title",
                      "--limit", "200"], check=True, capture_output=True, text=True)
    open_issues = json.loads(listing.stdout or "[]")
    footer = f"\n\nRun: {run_url}" if run_url else ""
    for alert in alerts:
        match = next((i for i in open_issues if i["title"].startswith(f"[{alert.key}]")), None)
        if match:
            runner(["gh", "issue", "comment", str(match["number"]), "--body", alert.body + footer], check=True,
                   capture_output=True)
        else:
            runner(["gh", "issue", "create", "--title", alert.issue_title, "--label", LABEL,
                    "--body", alert.body + footer], check=True, capture_output=True)
