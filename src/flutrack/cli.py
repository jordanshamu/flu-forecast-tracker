"""Command line: `flutrack <command>`. Each command is one step of the weekly cycle."""

import argparse
import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from .config import load_config, read_json, write_json
from .dates import reference_date_for, utc_now
from .paths import Paths


def _clock(args):
    if getattr(args, "now", None):
        fixed = datetime.fromisoformat(args.now).astimezone(UTC)
        return lambda: fixed
    return utc_now


def _revision_alerts(paths: Paths, dataset: str, cfg: dict) -> list:
    """Large revisions found by this run's pull (written to build/ by pulls.py)."""
    import pandas as pd

    from . import monitor

    path = paths.root / "build" / f"new_revisions_{dataset}.csv"
    if not path.exists():
        return []
    return monitor.revision_alerts(pd.read_csv(path, dtype={"location": str}), cfg)


def _clear_build(paths: Paths) -> None:
    for old in (paths.root / "build").glob("new_revisions_*.csv"):
        old.unlink()


def _finish(paths: Paths, outcome: dict, alerts: list, source: str, sync: bool, fail_statuses: set) -> int:
    from . import monitor
    from .live import run_info_from_env

    outcome["alerts"] = [a.key for a in alerts]
    write_json(paths.root / "build" / f"{source}_outcome.json", outcome)
    print(json.dumps(outcome, default=str))
    monitor.record(paths, alerts, source)
    if sync and alerts:
        monitor.sync_issues(alerts, run_info_from_env().get("run_url"))
    return 1 if outcome["status"] in fail_statuses else 0


def cmd_forecast(args) -> int:
    from . import monitor
    from .live import run_forecast, run_info_from_env

    paths = Paths()
    _clear_build(paths)
    ref = date.fromisoformat(args.reference_date) if args.reference_date else None
    if args.mode == "rehearsal" and ref is None:
        raise SystemExit("a rehearsal needs --reference-date")
    outcome = run_forecast(paths, _clock(args), mode=args.mode, reference_date=ref, run_info=run_info_from_env())
    alerts = []
    if args.mode == "live":
        alerts = monitor.forecast_alerts(outcome) + _revision_alerts(paths, "prelim", load_config(paths, "monitoring"))
    failed = {"validation_failed", "download_failed", "missed_deadline", "primary_failed", "no_valid_data",
              "incomplete_round", "refused"}
    return _finish(paths, outcome, alerts, "forecast", args.sync_issues, failed)


def cmd_fetch(args) -> int:
    """Pull and validate datasets without forecasting; prints what came back."""
    import os

    from .locations import load_locations
    from .pulls import pull_and_validate

    paths = Paths()
    _clear_build(paths)
    cfg = load_config(paths, "pipeline")
    locations = load_locations(paths)
    out = {"status": "fetched", "datasets": {}}
    for dataset in args.dataset:
        record, report, changes = pull_and_validate(paths, dataset, cfg, locations, utc_now)
        out["datasets"][dataset] = {
            "file": record["file"], "sha256": record["sha256"], "ok": report.ok, "failures": report.failures,
            "n_warnings": len(report.warnings), "warnings_first_5": report.warnings[:5],
            "profile": report.profile, "national_vs_sum_newest_4": report.national_vs_sum[-4:],
            "revised_location_weeks": None if changes is None else int(len(changes)),
        }
        if not report.ok:
            out["status"] = "validation_failed"
    write_json(paths.root / "build" / "fetch_outcome.json", out)
    print(json.dumps(out, indent=2, default=str))
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a") as fh:
            fh.write("```json\n" + json.dumps(out, indent=2, default=str) + "\n```\n")
    return 1 if out["status"] != "fetched" else 0


def cmd_score(args) -> int:
    from . import monitor
    from .locations import load_locations
    from .score_job import run_scoring
    from .snapshots import latest_record, snapshot_long, usable_records

    paths = Paths()
    _clear_build(paths)
    clock = _clock(args)
    outcome = run_scoring(paths, clock, pull=not args.no_pull)
    cfg = load_config(paths, "monitoring")
    alerts = monitor.scoring_alerts(outcome)
    if outcome["status"] == "scored":
        alerts += monitor.stale_official_alert(outcome["latest_truth_week"], clock())
        record = latest_record(usable_records(paths, "official"))
        alerts += monitor.hospital_drop_alerts(snapshot_long(paths, record, load_locations(paths)), cfg)
        summary_path = paths.results / "live" / "summary.json"
        if summary_path.exists():
            alerts += monitor.performance_alerts(read_json(summary_path), cfg)
    alerts += _revision_alerts(paths, "official", cfg)
    return _finish(paths, outcome, alerts, "score", args.sync_issues, {"validation_failed", "no_official_data"})


def cmd_check_forecast(args) -> int:
    """Thursday: did this week's forecast get committed?"""
    from . import monitor

    paths = Paths()
    cfg = load_config(paths, "pipeline")["schedule"]
    ref = reference_date_for(_clock(args)())
    first, last = (date.fromisoformat(str(cfg[k])) for k in ("first_live_reference_date", "last_live_reference_date"))
    if not first <= ref <= last:
        outcome = {"reference_date": ref.isoformat(), "status": "off_season"}
        alerts = []
    else:
        alerts = monitor.missing_forecast_alert(paths, ref.isoformat())
        outcome = {"reference_date": ref.isoformat(), "status": "missing" if alerts else "present"}
    return _finish(paths, outcome, alerts, "check", args.sync_issues, {"missing"})


def cmd_backtest(args) -> int:
    from .backtest import run_stage

    result = run_stage(Paths(), Path(args.hub), args.stage, rerun_reason=args.rerun_reason)
    if "selection" in result:
        print(json.dumps(result["selection"], indent=2))
    return 0


def cmd_hub_checks(args) -> int:
    from .hub_checks import run

    out = run(Paths(), Path(args.hub))
    print(json.dumps({k: v for k, v in out.items() if k != "ensemble_h_minus_1_2023_24"}, default=str))
    return 0


def cmd_dashboard(args) -> int:
    from .dashboard import build

    print(build(Paths(), Path(args.out) if args.out else None))
    return 0


def cmd_timing_sensitivity(args) -> int:
    from .sensitivity import run

    out = run(Paths())
    print(json.dumps({k: out[k] for k in ("excluded_rounds",)} | {
        "selection_without_them": out.get("dev", {}).get("selection", {}).get("selected")}, indent=2))
    return 0


def cmd_report(args) -> int:
    from .report import update_readme

    ok = update_readme(Paths(), check=args.check)
    if args.check and not ok:
        print("README results block is out of date: run `flutrack report`", file=sys.stderr)
        return 1
    return 0


def cmd_check_file(args) -> int:
    from .hubformat import check_forecast, read_forecast
    from .locations import load_locations, population

    paths = Paths()
    path = Path(args.path)
    ref = date.fromisoformat(path.name[:10])
    errors = check_forecast(read_forecast(path), ref, population(load_locations(paths)),
                            load_config(paths, "pipeline")["popn_frac_max"], name=path.name)
    print("\n".join(errors) if errors else f"{path.name}: valid")
    return 1 if errors else 0


def cmd_fixture_run(args) -> int:
    from .fixture import run

    return 0 if run(args.workdir)["ok"] else 1


def cmd_alert(args) -> int:
    """Raise one alert by hand or from a workflow step (used when a job fails unexpectedly)."""
    from . import monitor
    from .live import run_info_from_env

    alert = monitor.Alert(args.key, args.title, args.body)
    monitor.record(Paths(), [alert], "workflow")
    monitor.sync_issues([alert], run_info_from_env().get("run_url"))
    return 0


def cmd_promotion_check(args) -> int:
    from .promotion import check

    print(json.dumps(check(Paths()), indent=2))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="flutrack")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("forecast", help="Wednesday: pull, validate, forecast if the new week is in")
    p.add_argument("--mode", choices=["live", "rehearsal"], default="live")
    p.add_argument("--reference-date")
    p.add_argument("--now", help="pretend the current time is this ISO time (testing only)")
    p.add_argument("--sync-issues", action="store_true", help="open or update GitHub alert issues")
    p.set_defaults(func=cmd_forecast)

    p = sub.add_parser("fetch", help="pull and validate NHSN data without forecasting")
    p.add_argument("--dataset", nargs="+", choices=["prelim", "official"], default=["prelim", "official"])
    p.set_defaults(func=cmd_fetch)

    p = sub.add_parser("score", help="Saturday: pull official data, score, summarize")
    p.add_argument("--no-pull", action="store_true", help="score against the newest saved official pull")
    p.add_argument("--now")
    p.add_argument("--sync-issues", action="store_true")
    p.set_defaults(func=cmd_score)

    p = sub.add_parser("check-forecast", help="Thursday: alert if this week's forecast is missing")
    p.add_argument("--now")
    p.add_argument("--sync-issues", action="store_true")
    p.set_defaults(func=cmd_check_forecast)

    p = sub.add_parser("backtest", help="vintage-correct backtest against the FluSight hub archive")
    p.add_argument("--stage", choices=["dev", "holdout"], required=True)
    p.add_argument("--hub", required=True, help="path to a checkout of cdcepi/FluSight-forecast-hub")
    p.add_argument("--rerun-reason")
    p.set_defaults(func=cmd_backtest)

    p = sub.add_parser("hub-checks", help="checks on the hub archive behind the as_of release rule")
    p.add_argument("--hub", required=True)
    p.set_defaults(func=cmd_hub_checks)

    p = sub.add_parser("dashboard", help="build the static dashboard (site/index.html)")
    p.add_argument("--out")
    p.set_defaults(func=cmd_dashboard)

    p = sub.add_parser("timing-sensitivity", help="backtest results without rounds whose data timing differs")
    p.set_defaults(func=cmd_timing_sensitivity)

    p = sub.add_parser("report", help="render the README results block from results/")
    p.add_argument("--check", action="store_true", help="fail if README.md is out of date")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("check-file", help="check one forecast file against the hub format rules")
    p.add_argument("path")
    p.set_defaults(func=cmd_check_file)

    p = sub.add_parser("fixture-run", help="run the weekly cycle offline on the test fixtures")
    p.add_argument("--workdir")
    p.set_defaults(func=cmd_fixture_run)

    p = sub.add_parser("alert", help="open or comment on an alert issue")
    p.add_argument("--key", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--body", required=True)
    p.set_defaults(func=cmd_alert)

    p = sub.add_parser("promotion-check", help="which shadow models meet the promotion rule")
    p.set_defaults(func=cmd_promotion_check)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
