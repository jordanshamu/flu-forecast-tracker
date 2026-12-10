"""The forecast and scoring jobs on fixtures, including the rules that keep the record honest."""

import json
from datetime import date

import pandas as pd
import pytest

from conftest import OFFICIAL, PRELIM_EARLY, PRELIM_FRESH, clock_at
from flutrack.config import load_config
from flutrack.fixture import flusight_server, nhsn_server
from flutrack.fixture import run as fixture_run
from flutrack.hubformat import QUANTILES
from flutrack.live import run_forecast
from flutrack.score_job import run_scoring, score_all

R = date(2026, 11, 14)
PRELIM_DEC = nhsn_server({"mpgq-jmmr": "nhsn_official_sim_through_2026-12-05.csv"})  # a later pull, through 2026-12-05


def test_full_offline_cycle(tmp_path):
    result = fixture_run(tmp_path, log=lambda *_: None)
    assert result["ok"], result
    assert result["live_scored_rows"] == 6 * 53 * 4  # primary, 3 shadows, 2 FluSight models


def test_waits_before_cutoff_then_forecasts_stale_after(workspace):
    # 13:13 ET with only last week's data: wait
    assert run_forecast(workspace, clock_at("2026-11-11T18:13:00"), downloader=PRELIM_EARLY)["status"] == "waiting"
    # 19:43 ET (00:43 UTC Thursday), still no new week: forecast anyway, flagged stale
    out = run_forecast(workspace, clock_at("2026-11-12T00:43:00"), downloader=PRELIM_EARLY)
    assert out["status"] == "forecast" and out["stale_data"] is True
    meta = json.loads((workspace.live / "2026-11-14" / "meta.json").read_text())
    assert meta["stale_data"] is True and meta["newest_week_in_data"] == "2026-10-31"


def test_exactly_one_primary_and_files_in_separate_folders(workspace):
    out = run_forecast(workspace, clock_at("2026-11-11T21:13:00"), downloader=PRELIM_FRESH,
                       run_info={"run_id": "123", "run_url": "https://example/run/123"})
    assert out["status"] == "forecast"
    primary = load_config(workspace, "models")["primary"]
    assert [p.name for p in (workspace.live / "2026-11-14").glob("*.csv")] == [f"2026-11-14-JShamukiga-{primary}.csv"]
    assert len(list((workspace.shadow / "2026-11-14").glob("*.csv"))) == 3
    meta = json.loads((workspace.live / "2026-11-14" / "meta.json").read_text())
    assert meta["github_run"]["run_id"] == "123" and meta["stale_data"] is False
    assert run_forecast(workspace, clock_at("2026-11-11T22:43:00"), downloader=PRELIM_FRESH)["status"] == "already_done"


def test_no_live_forecast_after_deadline(workspace):
    # 23:01 ET on the due date is 04:01 UTC Thursday in November
    assert run_forecast(workspace, clock_at("2026-11-12T04:01:00"), downloader=PRELIM_FRESH)["status"] == \
        "missed_deadline"
    assert not (workspace.live / "2026-11-14").exists()


def test_off_season_does_nothing(workspace):
    assert run_forecast(workspace, clock_at("2027-07-07T20:00:00"), downloader=PRELIM_FRESH)["status"] == "off_season"


def test_rehearsal_goes_to_its_own_folder(workspace):
    out = run_forecast(workspace, clock_at("2026-12-12T15:00:00"), mode="rehearsal", reference_date=R,
                       downloader=PRELIM_DEC)
    assert out["status"] == "forecast"
    assert not workspace.live.exists() and not workspace.shadow.exists()
    meta = json.loads((workspace.rehearsals / "2026-11-14" / "meta.json").read_text())
    assert meta["newest_week_in_data"] == "2026-11-07"  # cut off at reference_date - 7
    assert "never counted" in meta["note"]


def test_rehearsals_never_enter_live_scores(workspace):
    run_forecast(workspace, clock_at("2026-12-12T15:00:00"), mode="rehearsal", reference_date=R, downloader=PRELIM_DEC)
    run_scoring(workspace, clock_at("2026-12-12T16:00:00"), downloader=OFFICIAL, flusight_downloader=flusight_server)
    assert not (workspace.results / "live" / "scores.csv").exists()
    rehearsal = pd.read_csv(workspace.results / "rehearsal" / "scores.csv")
    assert set(rehearsal["role"]) == {"rehearsal", "comparator"}


def test_frozen_scores_are_kept():
    forecasts = pd.DataFrame([{"entry": "primary", "model": "m", "version": 1, "role": "primary",
                               "reference_date": "2026-11-14", "location": "01", "horizon": 0,
                               "target_end_date": "2026-11-14", **{q: 10.0 for q in QUANTILES}}])
    truth_a = pd.DataFrame({"location": ["01"], "week": pd.to_datetime(["2026-11-14"]), "value": [12.0]})
    truth_b = truth_a.assign(value=[50.0])  # a later revision
    first = score_all(forecasts, truth_a, "a", pd.Timestamp("2026-12-13", tz="UTC"), None, 28)
    assert first["status"].item() == "frozen" and first["wis"].item() == pytest.approx(2.0)
    later = score_all(forecasts, truth_b, "b", pd.Timestamp("2027-01-09", tz="UTC"), first, 28)
    assert later["wis"].item() == pytest.approx(2.0) and later["truth_file"].item() == "a"
    provisional = score_all(forecasts, truth_a, "a", pd.Timestamp("2026-12-01", tz="UTC"), None, 28)
    assert provisional["status"].item() == "provisional"


# ---------------------------------------------------------------- fallback rules


def set_primary(workspace, name):
    import yaml

    path = workspace.configs / "models.yaml"
    cfg = yaml.safe_load(path.read_text())
    cfg["primary"] = name
    cfg["shadow"] = [m for m in ("baseline", "damped_trend", "lgbm_pool", "qavg") if m != name]
    path.write_text(yaml.safe_dump(cfg, sort_keys=False))


def read_meta(workspace):
    return json.loads((workspace.live / "2026-11-14" / "meta.json").read_text())


def test_primary_crash_commits_the_baseline_as_fallback(workspace, monkeypatch):
    import flutrack.models.lgbm_pool as lgbm_pool
    from flutrack.monitor import forecast_alerts

    def crash(*args, **kwargs):
        raise RuntimeError("boom")

    set_primary(workspace, "lgbm_pool")
    monkeypatch.setattr(lgbm_pool, "forecast", crash)
    out = run_forecast(workspace, clock_at("2026-11-11T21:13:00"), downloader=PRELIM_FRESH)
    assert out["status"] == "forecast" and out["fallback"] is True
    assert [p.name for p in (workspace.live / "2026-11-14").glob("*.csv")] == ["2026-11-14-JShamukiga-baseline.csv"]
    meta = read_meta(workspace)
    assert meta["fallback"] is True and meta["primary_model"] == "lgbm_pool" and meta["forecast_model"] == "baseline"
    assert "crashed: RuntimeError: boom" in meta["fallback_reason"][0]
    shadow = sorted(p.name for p in (workspace.shadow / "2026-11-14").glob("*.csv"))
    assert shadow == ["2026-11-14-JShamukiga-damped_trend.csv"]  # qavg needs lgbm_pool; baseline is primary
    assert "fallback-2026-11-14" in {a.key for a in forecast_alerts(out)}


def test_primary_format_failure_commits_the_baseline_as_fallback(workspace, monkeypatch):
    import flutrack.models.damped_trend as damped_trend

    real = damped_trend.forecast

    def too_big(*args, **kwargs):
        wide = real(*args, **kwargs)
        wide[0.99] = 1e9
        return wide

    set_primary(workspace, "damped_trend")
    monkeypatch.setattr(damped_trend, "forecast", too_big)
    out = run_forecast(workspace, clock_at("2026-11-11T21:13:00"), downloader=PRELIM_FRESH)
    assert out["status"] == "forecast" and out["fallback"] is True
    assert any("population" in e for e in read_meta(workspace)["fallback_reason"])


def broken_pull(url):
    return PRELIM_FRESH(url).replace(b"totalconfflunewadmhosprep", b"hospitals")  # a renamed column


def test_bad_data_stops_runs_until_the_final_one(workspace):
    assert run_forecast(workspace, clock_at("2026-11-11T18:13:00"), downloader=PRELIM_EARLY)["status"] == "waiting"
    assert run_forecast(workspace, clock_at("2026-11-12T00:43:00"), downloader=broken_pull)["status"] == \
        "validation_failed"
    assert not (workspace.live / "2026-11-14").exists()
    out = run_forecast(workspace, clock_at("2026-11-12T01:43:00"), downloader=broken_pull)  # the last scheduled run
    assert out["status"] == "forecast" and out["stale_data"] is True
    meta = read_meta(workspace)
    assert meta["data_problem"]["kind"] == "validation_failed"
    assert [s["file"] for s in meta["data_snapshots"]] == ["data/snapshots/prelim/20261111T181300Z.csv.gz"]
    assert meta["newest_week_in_data"] == "2026-10-31"


def test_download_failure_on_the_final_run_uses_the_newest_valid_pull(workspace):
    def unreachable(url):
        raise RuntimeError("download failed after 3 attempts")

    run_forecast(workspace, clock_at("2026-11-11T18:13:00"), downloader=PRELIM_EARLY)
    assert run_forecast(workspace, clock_at("2026-11-11T22:43:00"), downloader=unreachable)["status"] == \
        "download_failed"
    out = run_forecast(workspace, clock_at("2026-11-12T01:43:00"), downloader=unreachable)
    assert out["status"] == "forecast" and out["stale_data"] is True
    assert read_meta(workspace)["data_problem"]["kind"] == "download_failed"


def test_dashboard_builds_from_fixture_run(tmp_path):
    from flutrack.dashboard import build
    from flutrack.paths import Paths

    fixture_run(tmp_path, log=lambda *_: None)
    page = build(Paths(tmp_path)).read_text()
    for text in ("Latest live forecast", "Scorecard (live)", "Primary (live)", "Live record", "Data freshness",
                 "Open alerts", "Backtest (retrospective)", "Table view", 'data-loc="US"'):
        assert text in page, text
    assert page.index('data-loc="US"') < page.index('data-loc="01"')  # US first


# ---------------------------------------------------------------- review findings (Phase 8)


def test_live_runs_only_for_the_open_round_and_saturdays(workspace):
    out = run_forecast(workspace, clock_at("2026-11-11T21:13:00"), reference_date=date(2026, 11, 21),
                       downloader=PRELIM_FRESH)
    assert out["status"] == "refused" and not workspace.live.exists()
    out = run_forecast(workspace, clock_at("2026-12-12T15:00:00"), mode="rehearsal",
                       reference_date=date(2026, 11, 13), downloader=PRELIM_DEC)
    assert out["status"] == "refused"


def test_no_live_forecast_within_the_margin_before_the_deadline(workspace):
    # 22:55 ET on the due date (03:55 UTC Thursday): inside the 10-minute margin
    assert run_forecast(workspace, clock_at("2026-11-12T03:55:00"), downloader=PRELIM_FRESH)["status"] == \
        "missed_deadline"


def test_a_folder_without_meta_json_is_never_written_into(workspace):
    stray = workspace.live / "2026-11-14" / "2026-11-14-JShamukiga-qavg.csv"
    stray.parent.mkdir(parents=True)
    stray.write_text("left by a run that stopped\n")
    assert run_forecast(workspace, clock_at("2026-11-11T21:13:00"), downloader=PRELIM_FRESH)["status"] == \
        "incomplete_round"
    assert stray.read_text() == "left by a run that stopped\n"


def test_a_crash_while_writing_leaves_no_round_folder(workspace, monkeypatch):
    import flutrack.live as live

    calls = {"n": 0}
    real = live.write_forecast

    def fail_second(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("disk full")
        return real(*args, **kwargs)

    monkeypatch.setattr(live, "write_forecast", fail_second)
    with pytest.raises(OSError):
        run_forecast(workspace, clock_at("2026-11-11T21:13:00"), downloader=PRELIM_FRESH)
    assert not (workspace.live / "2026-11-14").exists() and not (workspace.shadow / "2026-11-14").exists()


def test_a_404_on_the_final_run_uses_the_newest_valid_pull(workspace):
    def gone(url):
        raise FileNotFoundError(url)

    run_forecast(workspace, clock_at("2026-11-11T18:13:00"), downloader=PRELIM_EARLY)
    out = run_forecast(workspace, clock_at("2026-11-12T01:43:00"), downloader=gone)
    assert out["status"] == "forecast" and out["stale_data"] is True


def test_a_changed_forecast_file_is_never_scored(workspace):
    run_forecast(workspace, clock_at("2026-11-11T21:13:00"), downloader=PRELIM_FRESH)
    path = next((workspace.live / "2026-11-14").glob("*.csv"))
    path.write_text(path.read_text().replace(",quantile,0.5,", ",quantile,0.5,1", 1))
    with pytest.raises(ValueError, match="SHA-256"):
        run_scoring(workspace, clock_at("2026-12-12T15:07:00"), downloader=OFFICIAL,
                    flusight_downloader=flusight_server)


def test_dashboard_numbers_match_the_results_files(tmp_path):
    """Every backtest ratio in results/ appears in the dashboard, formatted as shown there."""
    from flutrack.config import read_json
    from flutrack.dashboard import build
    from flutrack.paths import Paths

    paths = Paths()
    summaries = [paths.results / "backtest" / s / "summary.json" for s in ("dev", "holdout")]
    summaries = [s for s in summaries if s.exists()]
    if not summaries:
        pytest.skip("no backtest results committed yet")
    page = build(paths, tmp_path).read_text()
    for path in summaries:
        block = read_json(path)["summary"]["all"]
        for rel in block["relative"].values():
            assert f"{rel['ratio']:.2f} <span class='muted'>({rel['lo']:.2f} to {rel['hi']:.2f})" in page
        for entry in block["entries"].values():
            assert f"{entry['wis']['mean']:.1f}" in page
