"""The Saturday scoring job.

1. Pull Friday's official release, snapshot it, validate it, log revisions.
2. Score every forecast whose target weeks now have data, against the newest official pull.
3. Get FluSight-ensemble and FluSight-baseline for the same reference dates and score them on
   the same targets.
4. Write results/<kind>/scores.csv and summary.json, where kind is "live" or "rehearsal".
   The two are computed from separate folders and never combined.

Provisional and frozen: a score is provisional until target_end_date + 28 days, because the
truth can still be revised. The first scoring run on or after that date scores it one last time
and marks it frozen; later runs keep the frozen row as it is.
"""

from datetime import timedelta

import pandas as pd

from . import flusight
from .compare import relative_wis, summary
from .config import load_config, read_json, sha256_file, write_json
from .fetch import download
from .hubformat import read_forecast, to_wide
from .locations import load_locations
from .paths import Paths
from .pulls import pull_and_validate
from .scoring import score_wide
from .snapshots import latest_record, snapshot_long, usable_records, utc_timestamp

SCORED_HORIZONS = (0, 1, 2, 3)
ENSEMBLE, BASELINE = flusight.MODELS


def collect(paths: Paths, kind: str) -> pd.DataFrame:
    """Our forecasts of one kind, wide, with columns entry (label), model, role, version."""
    folders = [(paths.live, "primary"), (paths.shadow, "shadow")] if kind == "live" else [
        (paths.rehearsals, "rehearsal")]
    frames = []
    for folder, role in folders:
        for meta_path in sorted(folder.glob("*/meta.json")):
            meta = read_json(meta_path)
            if meta.get("mode") != ("live" if kind == "live" else "rehearsal"):
                raise ValueError(f"{meta_path}: a {meta.get('mode')} forecast cannot be scored as {kind}")
            for f in meta["files"]:
                path = paths.root / f["file"]
                if path.parent != meta_path.parent:
                    continue  # meta.json lists live and shadow files; take the ones in this folder
                if sha256_file(path) != f["sha256"]:  # a forecast changed after it was made is never scored
                    raise ValueError(f"{f['file']} differs from the SHA-256 recorded in {meta_path}")
                wide = to_wide(read_forecast(path))
                wide["model"] = f["model"]
                wide["version"] = f["version"]
                wide["role"] = role
                wide["entry"] = "primary" if role == "primary" else f"{role}:{f['model']}"
                wide["fallback"] = bool(meta.get("fallback")) and f["role"] == "primary"
                frames.append(wide)
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    return out[out["horizon"].isin(SCORED_HORIZONS)]


def comparators(paths: Paths, reference_dates, downloader=download) -> pd.DataFrame:
    frames = []
    for model in flusight.MODELS:
        for ref in reference_dates:
            if not flusight.ensure(paths, model, ref, downloader):
                continue
            wide = flusight.load_wide(paths, model, ref)
            wide["model"], wide["version"], wide["role"], wide["entry"] = model, None, "comparator", model
            frames.append(wide)
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    return out[out["horizon"].isin(SCORED_HORIZONS)]


def score_all(forecasts: pd.DataFrame, truth: pd.DataFrame, truth_file: str, now, existing: pd.DataFrame | None,
              freeze_after_days: int) -> pd.DataFrame:
    scored = score_wide(forecasts.drop(columns=["steps", "last_week"], errors="ignore"), truth)
    end = pd.to_datetime(scored["target_end_date"])
    scored["freeze_date"] = (end + timedelta(days=freeze_after_days)).dt.strftime("%Y-%m-%d")
    today = utc_timestamp(now).strftime("%Y-%m-%d")
    scored["status"] = scored["freeze_date"].le(today).map({True: "frozen", False: "provisional"})
    scored["truth_file"] = truth_file
    scored["scored_at"] = utc_timestamp(now).strftime("%Y-%m-%dT%H:%M:%SZ")
    if existing is not None and len(existing):
        keys = ["entry", "reference_date", "location", "horizon"]
        frozen = existing[existing["status"] == "frozen"]
        keep_new = ~scored.set_index(keys).index.isin(frozen.set_index(keys).index)
        scored = pd.concat([frozen, scored[keep_new]], ignore_index=True)
    return scored.sort_values(["entry", "reference_date", "location", "horizon"]).reset_index(drop=True)


def summarize(scores: pd.DataFrame, monitoring_cfg: dict) -> dict:
    scores = scores.assign(model=scores["entry"])  # compare.py groups by the "model" column
    entries = sorted(scores["entry"].unique())
    out = {"entries": {e: summary(scores, e) for e in entries}, "relative": {}}
    ours = [e for e in entries if e not in flusight.MODELS]
    for entry in ours:
        for comp in flusight.MODELS:
            out["relative"][f"{entry} vs {comp}"] = relative_wis(scores, entry, comp)
        if entry != "primary" and "primary" in entries:
            out["relative"][f"{entry} vs primary"] = relative_wis(scores, entry, "primary")

    primary = scores[scores["entry"] == "primary"]
    if len(primary):
        out["status_counts"] = primary["status"].value_counts().to_dict()
        out["reference_dates"] = sorted(primary["reference_date"].unique())
        n_recent = monitoring_cfg["rolling_relative_wis"]["reference_dates"]
        recent_dates = out["reference_dates"][-n_recent:]
        recent = scores[scores["reference_date"].isin(recent_dates)]
        out["rolling_relative_wis"] = relative_wis(recent, "primary", BASELINE)
        n_weeks = monitoring_cfg["coverage95"]["target_weeks"]
        weeks = sorted(primary["target_end_date"].unique())[-n_weeks:]
        last = primary[primary["target_end_date"].isin(weeks)]
        out["coverage95_recent"] = {"weeks": weeks, "n_targets": int(len(last)),
                                    "value": float(last["cov95"].mean())}
    return out


def run_scoring(paths: Paths, clock, downloader=download, flusight_downloader=download, pull: bool = True) -> dict:
    pipeline_cfg = load_config(paths, "pipeline")
    monitoring_cfg = load_config(paths, "monitoring")
    locations = load_locations(paths)
    outcome = {"started_at": utc_timestamp(clock()).isoformat()}
    if pull:
        record, report, changes = pull_and_validate(paths, "official", pipeline_cfg, locations, clock, downloader)
        outcome |= {"snapshot": record["file"], "revised_weeks": 0 if changes is None else int(len(changes))}
        if not report.ok:
            return outcome | {"status": "validation_failed", "failures": report.failures}

    truth_record = latest_record(usable_records(paths, "official"))
    if truth_record is None:
        return outcome | {"status": "no_official_data"}
    truth = snapshot_long(paths, truth_record, locations)
    outcome["latest_truth_week"] = str(truth.loc[truth["value"].notna(), "week"].max().date())

    for kind in ("live", "rehearsal"):
        ours = collect(paths, kind)
        if ours.empty:
            continue
        theirs = comparators(paths, sorted(ours["reference_date"].unique()), flusight_downloader)
        forecasts = pd.concat([ours, theirs], ignore_index=True)
        out_dir = paths.results / kind
        existing_path = out_dir / "scores.csv"
        existing = pd.read_csv(existing_path, dtype={"location": str}) if existing_path.exists() else None
        scores = score_all(forecasts, truth, truth_record["file"], clock(), existing,
                           pipeline_cfg["scoring"]["freeze_after_days"])
        out_dir.mkdir(parents=True, exist_ok=True)
        tmp = existing_path.with_suffix(".csv.tmp")
        scores.to_csv(tmp, index=False, float_format="%.4f")
        tmp.replace(existing_path)  # all or nothing: frozen scores are never left half-written
        result = summarize(scores, monitoring_cfg) if len(scores) else {}
        result |= {"kind": kind, "truth_file": truth_record["file"], "latest_truth_week": outcome["latest_truth_week"],
                   "n_scored_rows": int(len(scores))}
        write_json(out_dir / "summary.json", result)
        outcome[f"{kind}_scored_rows"] = int(len(scores))
    return outcome | {"status": "scored"}

