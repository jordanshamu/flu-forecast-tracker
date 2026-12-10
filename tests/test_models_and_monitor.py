import json
from datetime import date

import numpy as np
import pandas as pd

from conftest import OFFICIAL, clock_at
from flutrack.config import load_config
from flutrack.fetch import pull
from flutrack.hubformat import QUANTILES
from flutrack.locations import population
from flutrack.models import run_models
from flutrack.models.common import weekly_matrix
from flutrack.monitor import Alert, hospital_drop_alerts, performance_alerts, revision_alerts, sync_issues
from flutrack.paths import Paths
from flutrack.snapshots import snapshot_long

R = date(2026, 11, 14)


def history(workspace, pipeline_cfg, locations):
    rec = pull(workspace, "official", pipeline_cfg, downloader=OFFICIAL, clock=clock_at("2026-12-12T15:00:00"))
    long = snapshot_long(workspace, rec, locations)
    return long[long["week"] <= "2026-11-07"]


def test_every_model_gives_monotone_quantiles_for_all_locations(workspace, pipeline_cfg, locations):
    cfg = load_config(Paths(), "models")
    matrix = weekly_matrix(history(workspace, pipeline_cfg, locations), cfg["training"])
    out = run_models(["baseline", "damped_trend", "lgbm_pool", "qavg"], cfg, matrix, R, [0, 1, 2, 3],
                     population(locations))
    for name, wide in out.items():
        q = wide[list(QUANTILES)].to_numpy()
        assert len(wide) == 53 * 4, name
        assert (np.diff(q, axis=1) >= -1e-9).all() and (q >= 0).all(), name
        assert set(wide["steps"]) == {1, 2, 3, 4}, name  # data through R - 7


def test_baseline_median_is_last_value(workspace, pipeline_cfg, locations):
    cfg = load_config(Paths(), "models")
    h = history(workspace, pipeline_cfg, locations)
    matrix = weekly_matrix(h, cfg["training"])
    wide = run_models(["baseline"], cfg, matrix, R, [0, 3], population(locations))["baseline"]
    last = h[h["week"] == "2026-11-07"].set_index("location")["value"]
    for horizon in (0, 3):
        medians = wide[wide["horizon"] == horizon].set_index("location")[0.5]
        assert np.allclose(medians.sort_index(), last.sort_index())


def test_excluded_weeks_are_missing():
    hist = pd.DataFrame({"location": "01", "week": pd.date_range("2024-04-27", "2024-11-09", freq="7D"),
                         "value": 5.0})
    m = weekly_matrix(hist, {"first_week": "2024-04-27", "exclude": [["2024-05-04", "2024-11-02"]]})
    assert m["01"].notna().sum() == 2  # 2024-04-27 and 2024-11-09


def test_alert_conditions():
    cfg = load_config(Paths(), "monitoring")
    changes = pd.DataFrame({"dataset": "official", "new_file": "x", "location": ["01", "06"],
                            "week": ["2026-11-28"] * 2, "old_value": [10.0, 400.0], "new_value": [40.0, 500.0],
                            "change": [30.0, 100.0], "pct_change": [3.0, 0.25]})
    alerts = revision_alerts(changes, cfg)
    assert len(alerts) == 1 and "06 week" in alerts[0].body and "01 week" not in alerts[0].body

    weeks = pd.date_range("2026-10-31", periods=6, freq="7D")
    snap = pd.DataFrame({"location": ["01"] * 6 + ["02"] * 6 + ["04"] * 6, "week": list(weeks) * 3,
                         "hospitals": [100, 100, 100, 100, 70, 72,  # dropped and stayed down: alert
                                       4, 4, 4, 4, 1, 1,             # too few hospitals to judge
                                       50, 50, 50, 50, 49, 30],      # only the incomplete newest week
                         "value": 1.0})
    drop = hospital_drop_alerts(snap, cfg)
    assert len(drop) == 1 and "01: 100 -> 70" in drop[0].body
    assert "02:" not in drop[0].body and "04:" not in drop[0].body

    summary = {"rolling_relative_wis": {"ratio": 1.2, "n_dates": 4, "n_targets": 800},
               "coverage95_recent": {"value": 0.7, "n_targets": 400, "weeks": ["2027-01-02", "2027-02-20"]}}
    assert {a.key for a in performance_alerts(summary, cfg)} == {"relative-wis", "coverage95"}


def test_issue_sync_comments_on_open_issue_and_opens_new_ones():
    calls = []

    class Result:
        def __init__(self, stdout=""):
            self.stdout = stdout

    def runner(cmd, **_):
        calls.append(cmd)
        if cmd[:3] == ["gh", "issue", "list"]:
            return Result(json.dumps([{"number": 7, "title": "[validation] Data validation failed"}]))
        return Result()

    sync_issues([Alert("validation", "again", "body"), Alert("coverage95", "low", "body")], "https://run", runner)
    assert ["gh", "issue", "comment", "7"] == calls[2][:4]
    assert calls[3][:3] == ["gh", "issue", "create"] and "[coverage95] low" in calls[3]
