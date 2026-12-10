"""The forecast and scoring jobs on fixtures, including the rules that keep the record honest."""

import json
from datetime import date

import pandas as pd
import pytest

from conftest import OFFICIAL, PRELIM_EARLY, PRELIM_FRESH, clock_at
from flutrack.fixture import flusight_server, nhsn_server
from flutrack.fixture import run as fixture_run
from flutrack.hubformat import QUANTILES
from flutrack.live import run_forecast
from flutrack.score_job import run_scoring, score_all

R = date(2026, 11, 14)
PRELIM_DEC = nhsn_server({"mpgq-jmmr": "nhsn_official_20261212.csv"})  # a later pull, through 2026-12-05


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
    assert [p.name for p in (workspace.live / "2026-11-14").glob("*.csv")] == ["2026-11-14-JShamukiga-baseline.csv"]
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
