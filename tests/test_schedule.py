"""The forecast workflow's cron times land before the deadline in winter and summer time."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import yaml

from flutrack.dates import deadline, et_time_on_due_date, reference_date_for

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "forecast.yml"


def cron_times(wednesday: date) -> list[datetime]:
    """UTC run times for one forecast week from the workflow's cron lines (day 3 = Wed, 4 = Thu)."""
    spec = yaml.safe_load(WORKFLOW.read_text())
    schedules = spec[True]["schedule"] if True in spec else spec["on"]["schedule"]  # YAML reads `on` as True
    times = []
    for entry in schedules:
        minute, hour, _, _, weekday = entry["cron"].split()
        day = wednesday + timedelta(days=int(weekday) - 3)
        times.append(datetime(day.year, day.month, day.day, int(hour), int(minute), tzinfo=UTC))
    return sorted(times)


def test_deadline_in_utc():
    assert deadline(date(2026, 12, 19)).astimezone(UTC) == datetime(2026, 12, 17, 4, 0, tzinfo=UTC)
    assert deadline(date(2027, 3, 20)).astimezone(UTC) == datetime(2027, 3, 18, 3, 0, tzinfo=UTC)


def test_reference_date_for_wednesday_runs():
    assert reference_date_for(datetime(2026, 12, 16, 17, 13, tzinfo=UTC)) == date(2026, 12, 19)
    assert reference_date_for(datetime(2026, 12, 17, 1, 43, tzinfo=UTC)) == date(2026, 12, 19)  # 20:43 ET Wed


def test_runs_fit_the_window_in_winter_and_summer():
    for R in (date(2026, 12, 19), date(2027, 4, 17)):
        wed = R - timedelta(days=3)
        times = cron_times(wed)
        cutoff = et_time_on_due_date(R, "19:30")
        assert all(t.minute % 2 == 1 for t in times), "odd minutes avoid the top-of-hour rush"
        assert all(reference_date_for(t) == R for t in times)
        # every run, even one delayed by an hour, starts before the deadline
        assert all(t + timedelta(hours=1) < deadline(R) for t in times)
        # at least two runs come after the stale cutoff, so a forecast is made even without new data
        assert sum(t >= cutoff for t in times) >= 2
        assert times[-1] <= datetime(wed.year, wed.month, wed.day, tzinfo=UTC) + timedelta(hours=25, minutes=45)


def test_final_run_setting_is_the_last_cron_line():
    from flutrack.config import load_config
    from flutrack.paths import Paths

    last = cron_times(date(2026, 12, 16))[-1]
    setting = load_config(Paths(), "pipeline")["schedule"]["final_run_utc"]
    assert last.weekday() == 3 and last.strftime("%H:%M") == setting
