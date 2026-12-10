"""Vintage-correct backtest against the FluSight hub's archive.

For each round (reference_date R) in the chosen seasons:
  1. history = the newest hub vintage released by R's deadline (Wednesday 11 PM ET)
  2. every model is fitted on that history only and forecasts horizons 0-3
  3. forecasts are scored against one fixed final vintage (configs/backtest.yaml: truth_vintage)
  4. FluSight-ensemble's and FluSight-baseline's real-time forecasts for R are scored on the
     same targets

Stages:
  dev      development seasons; applies the selection rule and freezes the choice with hashes
  holdout  held-out season; runs once, only if the frozen files are unchanged

Our forecasts are retrospective (made now, from archived data); FluSight's were made in real
time. Using only data available at the time removes the most obvious advantage of hindsight,
but model design choices were still made later.
"""

import json
import os
import subprocess
from datetime import date
from pathlib import Path

import pandas as pd

from .compare import relative_wis, summary
from .config import append_jsonl, canonical_hash, files_hash, load_config, read_jsonl, write_json
from .dates import deadline, season_of, utc_now
from .hubformat import read_forecast, to_wide
from .locations import load_locations, population
from .models import run_models
from .models.common import weekly_matrix
from .paths import Paths
from .scoring import score_wide
from .snapshots import as_of_hub, load_hub_vintages, utc_timestamp

COMPARATORS = ("FluSight-ensemble", "FluSight-baseline")


def round_dates(hub: Path, seasons: list[str], folder: str) -> list[date]:
    dates = sorted({date.fromisoformat(p.name[:10]) for p in (hub / folder).glob("*.csv")})
    return [d for d in dates if season_of(d) in seasons]


def freeze_record(paths: Paths, cfg: dict, models_cfg: dict) -> dict:
    """Hashes of everything that decides the backtest's numbers: code, model settings, and the
    rule for when each hub vintage counts as released."""
    hub_vintages = load_config(paths, "pipeline")["hub_vintages"]
    return {
        "files_sha256": files_hash(paths.root, cfg["frozen_files"]),
        "models_sha256": canonical_hash({"models": models_cfg["models"], "training": models_cfg["training"]}),
        "hub_vintages_sha256": canonical_hash(hub_vintages),
    }


def git_commit(paths: Paths) -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=paths.root, capture_output=True, text=True, check=True)
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def run_rounds(paths: Paths, hub: Path, cfg: dict, seasons: list[str], log=print) -> pd.DataFrame:
    pipeline_cfg = load_config(paths, "pipeline")
    models_cfg = load_config(paths, "models")
    locations = load_locations(paths)
    pop = population(locations)
    vintages = load_hub_vintages(hub / "target-data" / "time-series.csv", pipeline_cfg["hub_vintages"])
    truth = vintages[vintages["label"] == cfg["truth_vintage"]]
    if truth.empty:
        raise ValueError(f"truth vintage {cfg['truth_vintage']} not found in the hub")

    frames = []
    for R in round_dates(hub, seasons, cfg["reference_dates_from"]):
        when = deadline(R)
        history = as_of_hub(vintages, when)
        assert (history["released"] <= utc_timestamp(when)).all()
        matrix = weekly_matrix(history, models_cfg["training"])
        outputs = run_models(cfg["models"], models_cfg, matrix, R, cfg["horizons"], pop)
        for name, wide in outputs.items():
            wide = wide.assign(reference_date=R.isoformat(), entry=name,
                               target_end_date=[(pd.Timestamp(R) + pd.Timedelta(days=7 * h)).strftime("%Y-%m-%d")
                                                for h in wide["horizon"]])
            frames.append(wide.drop(columns=["steps", "last_week"]))
        for model in COMPARATORS:
            path = hub / "model-output" / model / f"{R.isoformat()}-{model}.csv"
            if path.exists():
                theirs = to_wide(read_forecast(path))
                theirs = theirs[theirs["horizon"].isin(cfg["horizons"])].assign(entry=model)
                frames.append(theirs)
        newest = history.loc[history["value"].notna(), "week"].max().date()
        log(f"{R} season {season_of(R)}: vintage {history['released'].iloc[0]:%Y-%m-%d}, data through {newest}")

    forecasts = pd.concat(frames, ignore_index=True)
    forecasts["horizon"] = forecasts["horizon"].astype(int)
    scores = score_wide(forecasts, truth)
    scores["season"] = [season_of(date.fromisoformat(r)) for r in scores["reference_date"]]
    return scores


def summarize(scores: pd.DataFrame, cfg: dict) -> dict:
    out = {}
    s = scores.assign(model=scores["entry"])
    for season in sorted(s["season"].unique()) + ["all"]:
        part = s if season == "all" else s[s["season"] == season]
        entries = sorted(part["entry"].unique())
        out[season] = {
            "entries": {e: summary(part, e) for e in entries},
            "relative": {f"{e} vs {c}": relative_wis(part, e, c) for e in entries if e not in COMPARATORS
                         for c in COMPARATORS},
        }
    return out


def select(summary_by_season: dict, cfg: dict) -> dict:
    sel = cfg["selection"]
    seasons = cfg["seasons"]["development"]
    table = {}
    for model in sel["eligible"]:
        ratios = [summary_by_season[s]["relative"][f"{model} vs {sel['comparator']}"]["ratio"] for s in seasons]
        table[model] = {"per_season": dict(zip(seasons, ratios, strict=True)), "mean": sum(ratios) / len(ratios)}
    best = min(sel["eligible"], key=lambda m: (round(table[m]["mean"], 6), sel["eligible"].index(m)))
    return {"rule": sel["statistic"], "comparator": sel["comparator"], "table": table, "selected": best}


def run_stage(paths: Paths, hub: Path, stage: str, rerun_reason: str | None = None, log=print) -> dict:
    cfg = load_config(paths, "backtest")
    models_cfg = load_config(paths, "models")
    out_dir = paths.results / "backtest"
    rerun_log = out_dir / "RERUN_LOG.jsonl"
    previous = [r for r in read_jsonl(rerun_log) if r["stage"] == stage]
    if previous and not rerun_reason:
        raise SystemExit(f"stage {stage} already ran ({len(previous)} time(s)); a rerun needs --rerun-reason")
    if stage == "dev" and any(r["stage"] == "holdout" for r in read_jsonl(rerun_log)):
        raise SystemExit("the held-out season has been scored; re-selecting on the development seasons is not allowed")

    frozen_path = out_dir / "frozen.json"
    current = freeze_record(paths, cfg, models_cfg)
    if stage == "holdout":
        if not frozen_path.exists():
            raise SystemExit("run the dev stage first: there is no frozen choice")
        frozen = json.loads(frozen_path.read_text())
        if {k: frozen[k] for k in current} != current:
            raise SystemExit("frozen files changed since the choice was frozen; the held-out run would not be clean")

    seasons = cfg["seasons"]["development" if stage == "dev" else "holdout"]
    scores = run_rounds(paths, hub, cfg, seasons, log=log)
    stage_dir = out_dir / stage
    stage_dir.mkdir(parents=True, exist_ok=True)
    scores.to_csv(stage_dir / "scores.csv", index=False, float_format="%.4f")
    result = {"stage": stage, "seasons": seasons, "truth_vintage": cfg["truth_vintage"],
              "hub_commit": os.environ.get("HUB_COMMIT"),
              "summary": summarize(scores, cfg)}
    if stage == "dev":
        result["selection"] = select(result["summary"], cfg)
        write_json(frozen_path, current | {"selected": result["selection"]["selected"],
                                           "frozen_at": utc_now().isoformat(), "git_commit": git_commit(paths)})
    write_json(stage_dir / "summary.json", result)
    append_jsonl(rerun_log, {"stage": stage, "at": utc_now().isoformat(), "git_commit": git_commit(paths),
                             "reason": rerun_reason or "first run", **current})
    return result
