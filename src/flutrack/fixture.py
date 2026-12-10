"""Run the whole weekly cycle offline on the test fixtures, in a temporary copy of the repo.

The scenario (all times UTC; the round is reference_date 2026-11-14, due Wed 2026-11-11):
  Wed 18:13  preliminary pull still ends at 2026-10-31   -> waiting
  Wed 21:13  preliminary pull now ends at 2026-11-07     -> forecast written
  Wed 22:43  run again                                   -> already_done (nothing overwritten)
  Sat Dec 12 official pull through 2026-12-05            -> all four horizons scored, with
             FluSight-ensemble and FluSight-baseline on the same targets
Downloads are replaced by functions that return the fixture files' bytes.
"""

import gzip
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import yaml

from .hubformat import check_forecast, read_forecast
from .live import run_forecast
from .locations import load_locations, population
from .paths import REPO_ROOT, Paths
from .report import render
from .score_job import run_scoring

FIXTURES = REPO_ROOT / "tests" / "fixtures"
ROUND = "2026-11-14"


def make_workspace(target: Path) -> Paths:
    for rel in ("configs", "data/reference"):
        shutil.copytree(REPO_ROOT / rel, target / rel)
    (target / "README.md").write_text("# test\n\n<!-- results:start -->\n<!-- results:end -->\n")
    cfg_path = target / "configs" / "pipeline.yaml"
    cfg = yaml.safe_load(cfg_path.read_text())
    cfg["schedule"]["first_live_reference_date"] = "2026-10-10"  # let the November round count as live
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False))
    return Paths(target)


def nhsn_server(files: dict[str, str]):
    """A stand-in for download(): dataset id in the URL -> fixture file bytes."""
    def serve(url: str) -> bytes:
        for dataset_id, name in files.items():
            if f"/{dataset_id}.csv" in url:
                return (FIXTURES / name).read_bytes()
        raise FileNotFoundError(url)
    return serve


def flusight_server(url: str) -> bytes:
    for model in ("FluSight-ensemble", "FluSight-baseline"):
        if f"/{ROUND}-{model}.csv" in url:
            return gzip.decompress((FIXTURES / "flusight" / f"{model}_{ROUND}.csv.gz").read_bytes())
    raise FileNotFoundError(url)


def at(text: str):
    return lambda: datetime.fromisoformat(text).replace(tzinfo=UTC)


def run(workdir: Path | None = None, log=print) -> dict:
    tmp = Path(workdir or tempfile.mkdtemp(prefix="flutrack-fixture-"))
    paths = make_workspace(tmp)
    steps = {}
    early = nhsn_server({"mpgq-jmmr": "nhsn_prelim_sim_through_2026-10-31.csv"})
    fresh = nhsn_server({"mpgq-jmmr": "nhsn_prelim_sim_through_2026-11-07.csv"})
    official = nhsn_server({"ua7e-t2fy": "nhsn_official_sim_through_2026-12-05.csv"})

    steps["wed_1813"] = run_forecast(paths, at("2026-11-11T18:13:00"), downloader=early)["status"]
    steps["wed_2113"] = run_forecast(paths, at("2026-11-11T21:13:00"), downloader=fresh)["status"]
    steps["wed_2243"] = run_forecast(paths, at("2026-11-11T22:43:00"), downloader=fresh)["status"]
    score = run_scoring(paths, at("2026-12-12T15:07:00"), downloader=official, flusight_downloader=flusight_server)
    steps["sat_score"] = score["status"]

    pop = population(load_locations(paths))
    problems = []
    for path in sorted(paths.live.glob("*/*.csv")) + sorted(paths.shadow.glob("*/*.csv")):
        errors = check_forecast(read_forecast(path), datetime.fromisoformat(ROUND).date(), pop, 0.005, name=path.name)
        problems += [f"{path.name}: {e}" for e in errors]
    expected = {"wed_1813": "waiting", "wed_2113": "forecast", "wed_2243": "already_done", "sat_score": "scored"}
    block = render(paths)
    result = {"workdir": str(tmp), "steps": steps, "format_problems": problems,
              "live_scored_rows": score.get("live_scored_rows", 0),
              "ok": steps == expected and not problems and "Primary (live)" in block}
    log(result)
    return result
