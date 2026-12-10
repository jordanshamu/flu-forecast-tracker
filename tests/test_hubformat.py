import gzip
from datetime import date

import numpy as np
import pandas as pd
import pytest

from conftest import FIXTURES
from flutrack.hubformat import QUANTILES, check_forecast, file_name, to_hub_frame, to_wide, write_forecast
from flutrack.locations import population

R = date(2026, 12, 19)


@pytest.fixture
def pop(locations):
    return population(locations)


def good_frame():
    wide = pd.DataFrame([{"location": loc, "horizon": h, **{q: 100 * q + 10 * h for q in QUANTILES}}
                         for loc in ("US", "04") for h in (0, 1, 2, 3)])
    return to_hub_frame(R, wide)


def test_good_frame_passes(pop):
    frame = good_frame()
    assert check_forecast(frame, R, pop, 0.005, name="2026-12-19-JShamukiga-lgbm_pool.csv") == []
    assert len(frame) == 2 * 4 * 23 and frame["value"].dtype == np.int64


def test_real_flusight_file_passes_our_checker(pop):
    hub = pd.read_csv(gzip.open(FIXTURES / "flusight" / "FluSight-ensemble_2026-11-14.csv.gz"),
                      dtype={"location": str, "output_type_id": str, "reference_date": str, "target_end_date": str})
    hub = hub[["reference_date", "target", "horizon", "target_end_date", "location", "output_type",
               "output_type_id", "value"]]
    assert check_forecast(hub, date(2026, 11, 14), pop, 0.005) == []


@pytest.mark.parametrize("edit, message", [
    (lambda f: f.assign(value=f["value"].where(f.index != 5, -1)), "negative"),
    (lambda f: f.assign(value=f["value"] + 0.5), "integers"),
    (lambda f: f.iloc[1:], "needs all 23"),
    (lambda f: f.assign(value=f["value"][::-1].to_numpy()), "decrease"),
    (lambda f: f.assign(target_end_date="2026-12-19"), "target_end_date"),
    (lambda f: f.assign(location="99"), "unknown locations"),
    (lambda f: f.assign(value=f["value"].where(f["location"] != "04", 10**6)), "population"),
    (lambda f: f.assign(extra=1), "columns"),
])
def test_rule_violations_are_caught(pop, edit, message):
    errors = check_forecast(edit(good_frame()), R, pop, 0.005)
    assert any(message in e for e in errors), errors


def test_file_name_rules():
    assert file_name(R, "JShamukiga", "qavg") == "2026-12-19-JShamukiga-qavg.csv"
    with pytest.raises(ValueError):
        file_name(R, "JShamukiga", "a-model")
    with pytest.raises(ValueError):
        file_name(R, "JShamukiga", "fifteen_chars__")


def test_write_refuses_to_overwrite(tmp_path, pop):
    path = tmp_path / "2026-12-19-JShamukiga-qavg.csv"
    write_forecast(good_frame(), path, R, pop, 0.005)
    with pytest.raises(FileExistsError):
        write_forecast(good_frame(), path, R, pop, 0.005)


def test_round_trip_to_wide():
    wide = to_wide(good_frame())
    assert len(wide) == 8 and list(wide.columns[-23:]) == list(QUANTILES)


def test_reference_date_must_be_a_saturday(pop):
    friday = date(2026, 12, 18)
    frame = good_frame().assign(reference_date=friday.isoformat())
    assert any("not a Saturday" in e for e in check_forecast(frame, friday, pop, 0.005))
