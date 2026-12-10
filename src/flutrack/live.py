"""The Wednesday forecast job.

One call = one scheduled run. It decides, in order:
1. Live mode only: is this round in our season, and is it still before the 11 PM ET deadline?
2. Does a forecast for this reference_date already exist? Then stop: there is exactly one.
3. Pull the preliminary data and validate it. A failure stops here (the workflow raises an alert).
4. Is the new week (reference_date - 7) in? If not, and it is before the stale cutoff
   (19:30 ET), stop and let a later run try again. After the cutoff, forecast anyway and set
   stale_data in meta.json.
5. Fit every model on the data as known now, check each file against the hub rules, and write:
   the primary model to forecasts/<date>/, the others to shadow/<date>/, plus meta.json.
   Files are opened in "x" mode, so nothing existing can be overwritten.

Rehearsal mode writes everything to rehearsals/<date>/ instead and skips step 1. A rehearsal
uses data pulled now, cut off at reference_date - 7, so it is not a true real-time forecast and
is never scored with the live record.
"""

import json
import os
from datetime import date

import pandas as pd

from .config import canonical_hash, load_config, sha256_file
from .dates import deadline, et_time_on_due_date, newest_week_expected, reference_date_for
from .fetch import download
from .hubformat import check_forecast, file_name, to_hub_frame, write_forecast
from .locations import NATIONAL, load_locations, population
from .models import run_models
from .models.common import weekly_matrix
from .paths import Paths
from .pulls import pull_and_validate
from .snapshots import as_of, utc_timestamp


def run_info_from_env() -> dict:
    """Identify the GitHub Actions run, so the forecast can be tied to GitHub's own record of it."""
    run_id = os.environ.get("GITHUB_RUN_ID")
    server, repo = os.environ.get("GITHUB_SERVER_URL"), os.environ.get("GITHUB_REPOSITORY")
    return {
        "run_id": run_id,
        "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
        "run_url": f"{server}/{repo}/actions/runs/{run_id}" if run_id and server and repo else None,
        "run_started_at": os.environ.get("RUN_STARTED_AT"),
        "workflow": os.environ.get("GITHUB_WORKFLOW"),
        "event": os.environ.get("GITHUB_EVENT_NAME"),
        "commit_before_run": os.environ.get("GITHUB_SHA"),
    }


def run_forecast(paths: Paths, clock, mode: str = "live", reference_date: date | None = None,
                 downloader=download, run_info: dict | None = None) -> dict:
    if mode not in ("live", "rehearsal"):
        raise ValueError("mode must be live or rehearsal")
    pipeline_cfg = load_config(paths, "pipeline")
    models_cfg = load_config(paths, "models")
    locations = load_locations(paths)
    started = clock()
    R = reference_date or reference_date_for(started)
    outcome = {"reference_date": R.isoformat(), "mode": mode, "started_at": utc_timestamp(started).isoformat()}

    schedule = pipeline_cfg["schedule"]
    if mode == "live":
        first = date.fromisoformat(str(schedule["first_live_reference_date"]))
        last = date.fromisoformat(str(schedule["last_live_reference_date"]))
        if not first <= R <= last:
            return outcome | {"status": "off_season"}
    home = paths.live if mode == "live" else paths.rehearsals
    if (home / R.isoformat() / "meta.json").exists():
        return outcome | {"status": "already_done"}
    if mode == "live" and started >= deadline(R):
        return outcome | {"status": "missed_deadline"}

    record, report, changes = pull_and_validate(paths, "prelim", pipeline_cfg, locations, clock, downloader)
    outcome |= {"snapshot": record["file"], "revised_weeks": 0 if changes is None else int(len(changes))}
    if not report.ok:
        return outcome | {"status": "validation_failed", "failures": report.failures}

    data_time = utc_timestamp(record["pulled_at"])
    history = as_of(paths, data_time, locations)
    newest = pd.Timestamp(newest_week_expected(R))
    us_weeks = history.loc[(history["location"] == NATIONAL) & history["value"].notna(), "week"]
    fresh = bool(len(us_weeks)) and us_weeks.max() >= newest
    if mode == "rehearsal":
        history = history[history["week"] <= newest]
        us_weeks = us_weeks[us_weeks <= newest]
    elif not fresh and started < et_time_on_due_date(R, schedule["stale_cutoff_et"]):
        return outcome | {"status": "waiting", "latest_week": str(us_weeks.max().date())}

    matrix = weekly_matrix(history, models_cfg["training"])
    primary = models_cfg["primary"]
    names = [primary] + list(models_cfg["shadow"])
    pop = population(locations)
    outputs = run_models(names, models_cfg, matrix, R, pipeline_cfg["horizons"], pop)

    if mode == "live" and clock() >= deadline(R):  # the models took us past the deadline
        return outcome | {"status": "missed_deadline"}

    # Build and check every file before writing any, so a format problem cannot leave half a round.
    # A shadow model that fails the check is skipped (and reported); a failing primary stops the run.
    planned, model_errors = [], {}
    for name, wide in outputs.items():
        role = "primary" if name == primary else "shadow"
        folder = (paths.live if role == "primary" else paths.shadow) if mode == "live" else paths.rehearsals
        path = folder / R.isoformat() / file_name(R, pipeline_cfg["team"], name)
        frame = to_hub_frame(R, wide)
        errors = check_forecast(frame, R, pop, pipeline_cfg["popn_frac_max"], name=path.name)
        if errors:
            model_errors[name] = errors[:5]
            continue
        planned.append((name, wide, role, path, frame))
    outcome["model_errors"] = model_errors
    if primary in model_errors:
        return outcome | {"status": "primary_failed_check"}

    files = []
    for name, wide, role, path, frame in planned:
        write_forecast(frame, path, R, pop, pipeline_cfg["popn_frac_max"])
        files.append({"model": name, "version": models_cfg["models"][name]["version"], "role": role,
                      "file": str(path.relative_to(paths.root)), "sha256": sha256_file(path),
                      "locations": int(wide["location"].nunique()),
                      "missing_locations": sorted(set(pop) - set(wide["location"]))})

    meta = {
        "reference_date": R.isoformat(),
        "mode": mode,
        "deadline_utc": utc_timestamp(deadline(R)).isoformat(),
        "written_at_utc": utc_timestamp(clock()).isoformat(),
        "stale_data": not fresh,
        "newest_week_expected": str(newest.date()),
        "newest_week_in_data": str(us_weeks.max().date()) if len(us_weeks) else None,
        "data_snapshot": {"file": record["file"], "sha256": record["sha256"], "pulled_at": record["pulled_at"]},
        "primary_model": primary,
        "models_config_hash": canonical_hash(models_cfg),
        "files": files,
        "models_failing_format_check": model_errors,
        "github_run": run_info or {},
    }
    if mode == "rehearsal":
        meta["note"] = ("Rehearsal: data pulled at the time of the run, cut off at reference_date - 7. "
                        "Not a real-time forecast; never counted in any live metric.")
    _write_meta(home / R.isoformat() / "meta.json", meta)
    if mode == "live" and any(f["role"] == "shadow" for f in files):
        _write_meta(paths.shadow / R.isoformat() / "meta.json", meta)
    return outcome | {"status": "forecast", "stale_data": not fresh, "files": [f["file"] for f in files]}


def _write_meta(path, meta: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x") as fh:  # never overwritten
        fh.write(json.dumps(meta, indent=2, sort_keys=True) + "\n")
