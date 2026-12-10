"""Snapshots, as_of, validation and revisions."""

from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from conftest import FIXTURES, OFFICIAL, PRELIM_EARLY, PRELIM_FRESH, clock_at
from flutrack.config import load_config, read_jsonl, sha256_bytes
from flutrack.fetch import parse_nhsn_csv, pull
from flutrack.paths import Paths
from flutrack.pulls import pull_and_validate
from flutrack.revisions import compare
from flutrack.snapshots import (
    as_of,
    hub_release_time,
    load_hub_vintages,
    read_raw_snapshot,
    snapshot_long,
    snapshot_records,
)
from flutrack.validate import validate_pull

HUB_CFG = load_config(Paths(), "pipeline")["hub_vintages"]
VINTAGES = load_hub_vintages(FIXTURES / "hub_time_series.csv.gz", HUB_CFG)


def test_pull_is_saved_unchanged_and_indexed(workspace, pipeline_cfg):
    rec = pull(workspace, "prelim", pipeline_cfg, downloader=PRELIM_FRESH, clock=clock_at("2026-11-11T21:13:00"))
    raw = (FIXTURES / "nhsn_prelim_sim_through_2026-11-07.csv").read_bytes()
    assert rec["sha256"] == sha256_bytes(raw)
    assert rec["file"] == "data/snapshots/prelim/20261111T211300Z.csv.gz"
    assert rec["max_weekendingdate"] == "2026-11-07"
    assert rec["rows"] == len(parse_nhsn_csv(raw))
    assert read_jsonl(workspace.snapshot_index) == [rec]


def test_snapshot_is_never_overwritten(workspace, pipeline_cfg):
    clock = clock_at("2026-11-11T21:13:00")
    pull(workspace, "prelim", pipeline_cfg, downloader=PRELIM_FRESH, clock=clock)
    with pytest.raises(FileExistsError):
        pull(workspace, "prelim", pipeline_cfg, downloader=PRELIM_EARLY, clock=clock)


def test_national_is_sum_of_52(workspace, pipeline_cfg, locations):
    rec = pull(workspace, "official", pipeline_cfg, downloader=OFFICIAL, clock=clock_at("2026-12-12T15:00:00"))
    long = snapshot_long(workspace, rec, locations)
    week = long[long["week"] == "2026-11-28"]
    assert week.loc[week["location"] == "US", "value"].item() == week.loc[week["location"] != "US", "value"].sum()
    assert set(long["location"]) == set(locations["location"])  # GU and Region 1 dropped


def test_hub_release_rule():
    # Saturday label up to 2025-07-05: released the Wednesday after, at noon ET (16:00 UTC in summer).
    assert hub_release_time(date(2025, 6, 28), HUB_CFG) == pd.Timestamp("2025-07-02 16:00", tz="UTC")
    # After that the label is the release date itself (Wednesday), at noon ET (17:00 UTC in winter).
    assert hub_release_time(date(2025, 12, 3), HUB_CFG) == pd.Timestamp("2025-12-03 17:00", tz="UTC")


def test_every_hub_vintage_was_released_after_its_newest_week():
    newest = VINTAGES.groupby("label").agg(week=("week", "max"), released=("released", "first"))
    assert (newest["released"].dt.tz_convert(None) > newest["week"] + timedelta(days=3)).all()


@pytest.fixture(scope="module")
def mixed_workspace(tmp_path_factory, pipeline_cfg_module):
    from flutrack.fixture import make_workspace
    from flutrack.locations import load_locations

    paths = make_workspace(tmp_path_factory.mktemp("asof"))
    for when, server, dataset in [("2026-11-04T18:00:00", PRELIM_EARLY, "prelim"),
                                  ("2026-11-11T18:00:00", PRELIM_FRESH, "prelim"),
                                  ("2026-12-12T15:00:00", OFFICIAL, "official")]:
        pull_and_validate(paths, dataset, pipeline_cfg_module, load_locations(paths), clock_at(when), server)
    return paths


@pytest.fixture(scope="module")
def pipeline_cfg_module():
    from flutrack.config import load_config

    return load_config(Paths(), "pipeline")


@settings(max_examples=60, deadline=None)
@given(st.datetimes(min_value=datetime(2025, 3, 1), max_value=datetime(2027, 1, 31)))
def test_as_of_never_returns_a_value_released_later(mixed_workspace, d):
    from flutrack.locations import load_locations

    when = d.replace(tzinfo=UTC)
    out = as_of(mixed_workspace, when, load_locations(mixed_workspace), VINTAGES)
    if out is None:
        assert VINTAGES["released"].min() > pd.Timestamp(when)
        return
    assert (out["released"] <= pd.Timestamp(when)).all()
    # and it is the newest information available at that time
    pulls = [pd.Timestamp(r["pulled_at"]) for r in snapshot_records(mixed_workspace)]
    known = [p for p in pulls if p <= pd.Timestamp(when)]
    if known:
        assert out["released"].max() == max(known)
    else:
        assert out["released"].max() == VINTAGES.loc[VINTAGES["released"] <= pd.Timestamp(when), "released"].max()


def test_validation_passes_on_real_format(workspace, pipeline_cfg, locations):
    rec, report, _ = pull_and_validate(workspace, "official", pipeline_cfg, locations, clock_at("2026-12-12T15:00:00"),
                                       OFFICIAL)
    assert report.ok, report.failures
    assert all(r["difference"] == 6 for r in report.national_vs_sum)  # the fixture's made-up territory counts
    assert len(report.profile["jurisdictions"]) == 67
    assert report.hospitals_reporting["week"] == "2026-12-05"


def broken(workspace, locations, pipeline_cfg, edit):
    rec = pull(workspace, "official", pipeline_cfg, downloader=OFFICIAL, clock=clock_at("2026-12-12T15:00:00"))
    raw = read_raw_snapshot(workspace, rec)
    return validate_pull(edit(raw.copy()), rec, locations, pipeline_cfg, datetime(2026, 12, 12, tzinfo=UTC))


def test_validation_failures(workspace, pipeline_cfg, locations):
    last = "2026-12-05T00:00:00.000"

    def negative(raw):
        raw.loc[raw.index[-1], "totalconfflunewadm"] = "-4"
        return raw

    def missing_state(raw):
        return raw[~((raw["weekendingdate"] == last) & (raw["jurisdiction"] == "AZ"))]

    def missing_count(raw):
        raw.loc[(raw["weekendingdate"] == last) & (raw["jurisdiction"] == "TX"), "totalconfflunewadm"] = None
        return raw

    def extra_column(raw):
        return raw.assign(other="1")

    for edit, text in [(negative, "negative"), (missing_state, "['AZ']"), (missing_count, "TX week 2026-12-05"),
                       (extra_column, "columns")]:
        report = broken(Paths(workspace.root / edit.__name__), locations, pipeline_cfg, edit)
        assert not report.ok and any(text in f for f in report.failures), (edit.__name__, report.failures)


def test_revisions_logged(workspace, pipeline_cfg, locations):
    pull_and_validate(workspace, "prelim", pipeline_cfg, locations, clock_at("2026-11-04T18:00:00"), PRELIM_EARLY)
    _, _, changes = pull_and_validate(workspace, "prelim", pipeline_cfg, locations, clock_at("2026-11-11T18:00:00"),
                                      PRELIM_FRESH)
    assert len(changes) > 0
    assert (changes["new_value"] - changes["old_value"] == changes["change"]).all()
    assert workspace.revisions.exists()


def test_compare_reports_only_changed_weeks():
    old = pd.DataFrame({"location": ["01", "01"], "week": pd.to_datetime(["2026-11-07", "2026-11-14"]),
                        "value": [10.0, 20.0]})
    new = old.assign(value=[10.0, 25.0])
    out = compare(old, new, "official", "a", "b")
    assert out[["week", "old_value", "new_value", "change"]].values.tolist() == [["2026-11-14", 20.0, 25.0, 5.0]]


def test_hub_checks_runs_on_a_small_hub(tmp_path, workspace):
    import gzip
    import shutil

    from flutrack.hub_checks import run

    hub = tmp_path / "hub"
    (hub / "target-data").mkdir(parents=True)
    (hub / "model-output" / "FluSight-ensemble").mkdir(parents=True)
    copies = [(FIXTURES / "hub_time_series.csv.gz", hub / "target-data" / "time-series.csv"),
              (FIXTURES / "flusight" / "FluSight-ensemble_2026-11-14.csv.gz",
               hub / "model-output" / "FluSight-ensemble" / "2026-11-14-FluSight-ensemble.csv")]
    for source, target in copies:
        with gzip.open(source) as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst)
    out = run(workspace, hub)
    lags = {(r["weekday"], r["lag_days"]) for r in out["vintage_lags"]}
    assert lags == {("Saturday", 0), ("Wednesday", 4)}
    assert (workspace.results / "hub_checks.json").exists()


def test_backtest_path_on_a_mini_hub(tmp_path, workspace):
    """Runs one backtest round end to end on fixture data (US, AZ, PR; round 2026-11-14)."""
    import gzip
    import shutil

    from flutrack.backtest import run_rounds, select, summarize

    hub = tmp_path / "hub"
    for model in ("FluSight-ensemble", "FluSight-baseline"):
        (hub / "model-output" / model).mkdir(parents=True)
        with gzip.open(FIXTURES / "flusight" / f"{model}_2026-11-14.csv.gz") as src, \
                open(hub / "model-output" / model / f"2026-11-14-{model}.csv", "wb") as dst:
            shutil.copyfileobj(src, dst)
    (hub / "target-data").mkdir()
    with gzip.open(FIXTURES / "hub_time_series.csv.gz") as src, \
            open(hub / "target-data" / "time-series.csv", "wb") as dst:
        shutil.copyfileobj(src, dst)
    cfg = {"truth_vintage": "2026-12-09", "reference_dates_from": "model-output/FluSight-ensemble",
           "horizons": [0, 1, 2, 3], "models": ["baseline", "damped_trend", "lgbm_pool", "qavg"],
           "seasons": {"development": ["2026-27"]},
           "selection": {"comparator": "FluSight-baseline", "statistic": "mean of per-season relative WIS",
                         "eligible": ["baseline", "damped_trend", "lgbm_pool", "qavg"]}}
    scores = run_rounds(workspace, hub, cfg, ["2026-27"], log=lambda *_: None)
    assert set(scores["entry"]) == {"baseline", "damped_trend", "lgbm_pool", "qavg", "FluSight-ensemble",
                                    "FluSight-baseline"}
    ours = scores[scores["entry"] == "lgbm_pool"]
    assert set(ours["location"]) == {"US", "04", "72"} and set(ours["horizon"]) == {0, 1, 2, 3}
    choice = select(summarize(scores, cfg), cfg)
    assert choice["selected"] in cfg["selection"]["eligible"]


def test_a_pull_that_was_never_validated_is_not_used(workspace, pipeline_cfg, locations):
    pull(workspace, "prelim", pipeline_cfg, downloader=PRELIM_FRESH, clock=clock_at("2026-11-11T21:13:00"))
    assert as_of(workspace, datetime(2026, 11, 12, tzinfo=UTC), locations) is None


def test_revisions_are_measured_against_the_last_valid_pull(workspace, pipeline_cfg, locations):
    def broken(url):
        return PRELIM_FRESH(url).replace(b"totalconfflunewadmhosprep", b"hospitals")

    pull_and_validate(workspace, "prelim", pipeline_cfg, locations, clock_at("2026-11-04T18:00:00"), PRELIM_EARLY)
    _, bad, _ = pull_and_validate(workspace, "prelim", pipeline_cfg, locations, clock_at("2026-11-11T18:00:00"),
                                  broken)
    assert not bad.ok
    _, good, changes = pull_and_validate(workspace, "prelim", pipeline_cfg, locations,
                                         clock_at("2026-11-11T19:00:00"), PRELIM_FRESH)
    assert good.ok and set(changes["old_file"]) == {"data/snapshots/prelim/20261104T180000Z.csv.gz"}


def test_an_unreadable_pull_is_logged_as_failed(workspace, pipeline_cfg, locations):
    _, report, _ = pull_and_validate(workspace, "prelim", pipeline_cfg, locations, clock_at("2026-11-11T18:00:00"),
                                     lambda url: b"")
    assert not report.ok and "could not read" in report.failures[0]


def test_duplicate_rows_fail_validation(workspace, pipeline_cfg, locations):
    report = broken(workspace, locations, pipeline_cfg, lambda raw: pd.concat([raw, raw.tail(1)]))
    assert any("duplicate" in f for f in report.failures)


def test_backtest_data_timing_and_sensitivity(tmp_path, workspace):
    import gzip
    import shutil

    import yaml

    from flutrack.backtest import run_rounds
    from flutrack.config import write_json
    from flutrack.hub_checks import backtest_data_timing
    from flutrack.sensitivity import run as sensitivity

    hub = tmp_path / "hub"
    for model in ("FluSight-ensemble", "FluSight-baseline"):
        (hub / "model-output" / model).mkdir(parents=True)
        with gzip.open(FIXTURES / "flusight" / f"{model}_2026-11-14.csv.gz") as src, \
                open(hub / "model-output" / model / f"2026-11-14-{model}.csv", "wb") as dst:
            shutil.copyfileobj(src, dst)
    (hub / "target-data").mkdir()
    with gzip.open(FIXTURES / "hub_time_series.csv.gz") as src, \
            open(hub / "target-data" / "time-series.csv", "wb") as dst:
        shutil.copyfileobj(src, dst)
    cfg_path = workspace.configs / "backtest.yaml"
    cfg = yaml.safe_load(cfg_path.read_text())
    cfg["seasons"] = {"development": ["2026-27"], "holdout": []}
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False))

    timing = backtest_data_timing(workspace, hub)
    assert [(r["reference_date"], r["newest_week"], r["timing"]) for r in timing] == \
        [("2026-11-14", "2026-11-07", "same")]
    scores = run_rounds(workspace, hub, cfg, ["2026-27"], log=lambda *_: None)
    (workspace.results / "backtest" / "dev").mkdir(parents=True)
    scores.to_csv(workspace.results / "backtest" / "dev" / "scores.csv", index=False)
    write_json(workspace.results / "hub_checks.json", {"backtest_data_timing": timing})
    out = sensitivity(workspace)
    assert out["excluded_rounds"] == {} and out["dev"]["rounds_kept"] == 1
