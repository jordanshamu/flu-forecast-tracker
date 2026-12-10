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
   Files are written to a staging folder first and each folder is moved into place with one
   rename, so a round folder is complete or absent; a folder without meta.json stops the run.
   Files are opened in "x" mode and renames fail on an existing folder, so nothing existing can
   be overwritten. No live forecast is written within write_margin_minutes of the deadline.

Fallbacks (configs/pipeline.yaml and docs/DESIGN.md):
- If the primary model crashes or fails the format check, the baseline's forecast is committed
  as the week's primary with fallback: true in meta.json, and an alert is opened.
- If the data fails validation (or cannot be downloaded), the run stops and alerts, except the
  last scheduled run, which forecasts from the newest pull that passed validation and sets
  stale_data. Nothing is ever written after the deadline: a missed week stays missed.

Rehearsal mode writes everything to rehearsals/<date>/ instead and skips step 1. A rehearsal
uses data pulled now, cut off at reference_date - 7, so it is not a true real-time forecast and
is never scored with the live record.
"""

import json
import os
from datetime import date

import pandas as pd

from .config import canonical_hash, load_config, sha256_file
from .dates import deadline, et_time_on_due_date, final_run_time, newest_week_expected, reference_date_for
from .fetch import download
from .hubformat import check_forecast, file_name, to_hub_frame, write_forecast
from .locations import NATIONAL, load_locations, population
from .models import quantile_average, run_models
from .models.common import weekly_matrix
from .paths import Paths
from .pulls import pull_and_validate
from .snapshots import as_of, latest_record, usable_records, utc_timestamp

FALLBACK_MODEL = "baseline"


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
    current = reference_date_for(started)
    R = reference_date or current
    outcome = {"reference_date": R.isoformat(), "mode": mode, "started_at": utc_timestamp(started).isoformat()}
    if R.weekday() != 5:
        return outcome | {"status": "refused", "reason": f"reference_date {R} is not a Saturday"}
    if mode == "live" and R != current:  # a live forecast is only ever for the round that is open now
        return outcome | {"status": "refused", "reason": f"the open round is {current}; other dates are rehearsals"}

    schedule = pipeline_cfg["schedule"]
    if mode == "live":
        first = date.fromisoformat(str(schedule["first_live_reference_date"]))
        last = date.fromisoformat(str(schedule["last_live_reference_date"]))
        if not first <= R <= last:
            return outcome | {"status": "off_season"}
    home = paths.live if mode == "live" else paths.rehearsals
    round_dir = home / R.isoformat()
    if (round_dir / "meta.json").exists():
        return outcome | {"status": "already_done"}
    if round_dir.exists():  # files without meta.json: an earlier run stopped part way; never write into it
        return outcome | {"status": "incomplete_round"}
    # Files must be written early enough that the push, GitHub's record of them, lands before 11 PM ET.
    last_write = deadline(R) - pd.Timedelta(minutes=schedule["write_margin_minutes"])
    if mode == "live" and started >= last_write:
        return outcome | {"status": "missed_deadline"}

    # The last scheduled run (Thursday 01:43 UTC) is the last chance before the deadline.
    final_run = mode == "live" and started >= final_run_time(R, schedule["final_run_utc"])
    record, data_problem = None, None
    try:
        record, report, changes = pull_and_validate(paths, "prelim", pipeline_cfg, locations, clock, downloader)
        outcome |= {"snapshot": record["file"], "revised_weeks": 0 if changes is None else int(len(changes))}
        if not report.ok:
            data_problem = {"kind": "validation_failed", "snapshot": record["file"], "failures": report.failures}
    except (RuntimeError, OSError) as error:  # the download failed after its retries, or the URL is gone (404)
        data_problem = {"kind": "download_failed", "failures": [f"{type(error).__name__}: {error}"]}
    if data_problem:
        outcome["data_problem"] = data_problem
        if not final_run:  # stop and alert; a later run tries again
            return outcome | {"status": data_problem["kind"], "failures": data_problem["failures"]}

    # Data as known now, from pulls that passed validation only (a failed pull is never used).
    data_time = utc_timestamp(record["pulled_at"]) if record else utc_timestamp(clock())
    usable = usable_records(paths)
    used = [r for r in (latest_record(usable, data_time, ds) for ds in ("prelim", "official")) if r]
    if not used:
        return outcome | {"status": "no_valid_data"}
    history = as_of(paths, data_time, locations)
    newest = pd.Timestamp(newest_week_expected(R))
    us_weeks = history.loc[(history["location"] == NATIONAL) & history["value"].notna(), "week"]
    fresh = data_problem is None and bool(len(us_weeks)) and us_weeks.max() >= newest
    if mode == "rehearsal":
        history = history[history["week"] <= newest]
        us_weeks = us_weeks[us_weeks <= newest]
    elif not fresh and data_problem is None and started < et_time_on_due_date(R, schedule["stale_cutoff_et"]):
        return outcome | {"status": "waiting", "latest_week": str(us_weeks.max().date())}

    matrix = weekly_matrix(history, models_cfg["training"])
    primary = models_cfg["primary"]
    configured = list(dict.fromkeys([primary, *models_cfg["shadow"]]))
    pop = population(locations)
    # The baseline always runs: it is the fallback if the primary model fails.
    outputs, model_errors = run_each(list(dict.fromkeys([*configured, FALLBACK_MODEL])), models_cfg, matrix, R,
                                     pipeline_cfg["horizons"], pop)

    if mode == "live" and clock() >= last_write:  # the models took us too close to the deadline
        return outcome | {"status": "missed_deadline"}

    # Build and check every file before writing any, so a format problem cannot leave half a round.
    frames = {}
    for name, wide in outputs.items():
        frame = to_hub_frame(R, wide)
        errors = check_forecast(frame, R, pop, pipeline_cfg["popn_frac_max"],
                                name=file_name(R, pipeline_cfg["team"], name))
        if errors:
            model_errors[name] = errors[:5]
        else:
            frames[name] = (wide, frame)
    fallback = primary not in frames
    forecast_model = FALLBACK_MODEL if fallback else primary
    outcome |= {"model_errors": model_errors, "fallback": fallback}
    if forecast_model not in frames:
        return outcome | {"status": "primary_failed"}

    # Everything is first written to a staging folder (build/ is not committed), then each folder
    # is moved into place with a single rename, so a round folder is either complete or absent.
    staging = paths.root / "build" / "staging" / f"{mode}-{R.isoformat()}-{utc_timestamp(started):%H%M%S}"
    targets = {"primary": round_dir, "shadow": paths.shadow / R.isoformat()} if mode == "live" else {
        "primary": round_dir, "shadow": round_dir}
    files = []
    for name, (wide, frame) in frames.items():
        if name == forecast_model:
            role = "primary"
        elif name in configured and name != primary:
            role = "shadow"
        else:
            continue  # the baseline when it only ran as the fallback
        final = targets[role] / file_name(R, pipeline_cfg["team"], name)
        staged = staging / ("primary" if final.parent == round_dir else "shadow") / final.name
        write_forecast(frame, staged, R, pop, pipeline_cfg["popn_frac_max"])
        files.append({"model": name, "version": models_cfg["models"][name]["version"], "role": role,
                      "file": str(final.relative_to(paths.root)), "sha256": sha256_file(staged),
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
        "data_snapshots": [{"file": r["file"], "sha256": r["sha256"], "pulled_at": r["pulled_at"]} for r in used],
        "data_problem": data_problem,
        "primary_model": primary,
        "forecast_model": forecast_model,
        "fallback": fallback,
        "fallback_reason": model_errors.get(primary) if fallback else None,
        "models_config_hash": canonical_hash(models_cfg),
        "files": files,
        "model_errors": model_errors,
        "github_run": run_info or {},
    }
    if mode == "rehearsal":
        meta["note"] = ("Rehearsal: data pulled at the time of the run, cut off at reference_date - 7. "
                        "Not a real-time forecast; never counted in any live metric.")
    _write_meta(staging / "primary" / "meta.json", meta)
    has_shadow = (staging / "shadow").exists()
    if has_shadow:
        _write_meta(staging / "shadow" / "meta.json", meta)
    if mode == "live" and clock() >= last_write:
        return outcome | {"status": "missed_deadline"}
    # The round counts as done once forecasts/<date>/ (with meta.json) appears; shadow files follow.
    round_dir.parent.mkdir(parents=True, exist_ok=True)
    os.rename(staging / "primary", round_dir)  # atomic; fails if the folder already exists
    if has_shadow:
        targets["shadow"].parent.mkdir(parents=True, exist_ok=True)
        os.rename(staging / "shadow", targets["shadow"])
    return outcome | {"status": "forecast", "stale_data": not fresh, "files": [f["file"] for f in files]}


def run_each(names: list[str], models_cfg: dict, matrix, R: date, horizons: list[int], pop: dict):
    """Run models one at a time, so one crashing does not stop the others. Returns (outputs, errors)."""
    outputs, errors = {}, {}
    members = models_cfg["models"]["qavg"]["members"]
    singles = [n for n in names if n != "qavg"]
    if "qavg" in names:
        singles += [m for m in members if m not in singles]
    for name in singles:
        try:
            outputs[name] = run_models([name], models_cfg, matrix, R, horizons, pop)[name]
        except Exception as error:  # noqa: BLE001 - any crash is recorded and alerted, never hidden
            errors[name] = [f"crashed: {type(error).__name__}: {error}"]
    if "qavg" in names:
        missing = [m for m in members if m not in outputs]
        if missing:
            errors["qavg"] = [f"member models failed: {missing}"]
        else:
            outputs["qavg"] = quantile_average([outputs[m] for m in members])
    return {n: outputs[n] for n in names if n in outputs}, errors


def _write_meta(path, meta: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x") as fh:  # never overwritten
        fh.write(json.dumps(meta, indent=2, sort_keys=True) + "\n")
