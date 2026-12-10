"""Calendar rules for FluSight rounds.

A round is named by its reference_date, a Saturday. Forecasts are due the Wednesday before it
at 11 PM US Eastern time. Eastern time is handled with zoneinfo, so daylight saving time
(UTC-5 in winter, UTC-4 from Mar 14, 2027) is applied without hard-coded offsets.
"""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
SATURDAY = 5


def reference_date_for(now: datetime) -> date:
    """The round that is open (or just closed) at `now`: the next Saturday on or after today in ET."""
    today = now.astimezone(ET).date()
    return today + timedelta(days=(SATURDAY - today.weekday()) % 7)


def due_date(reference_date: date) -> date:
    """The Wednesday a round is due."""
    return reference_date - timedelta(days=3)


def deadline(reference_date: date) -> datetime:
    """11 PM ET on the due Wednesday, as an aware datetime."""
    return datetime.combine(due_date(reference_date), time(23, 0), tzinfo=ET)


def et_time_on_due_date(reference_date: date, hhmm: str) -> datetime:
    hour, minute = (int(x) for x in hhmm.split(":"))
    return datetime.combine(due_date(reference_date), time(hour, minute), tzinfo=ET)


def final_run_time(reference_date: date, hhmm_utc: str) -> datetime:
    """The last scheduled forecast run: hh:mm UTC on the Thursday after the due Wednesday."""
    hour, minute = (int(x) for x in hhmm_utc.split(":"))
    thursday = due_date(reference_date) + timedelta(days=1)
    return datetime.combine(thursday, time(hour, minute), tzinfo=UTC)


def target_end_date(reference_date: date, horizon: int) -> date:
    return reference_date + timedelta(days=7 * horizon)


def newest_week_expected(reference_date: date) -> date:
    """The week (ending Saturday) that Wednesday's preliminary release should add: reference_date - 7."""
    return reference_date - timedelta(days=7)


def season_of(day: date) -> str:
    """Flu seasons run August to July: 2025-11-01 is in "2025-26"."""
    start = day.year if day.month >= 8 else day.year - 1
    return f"{start}-{str(start + 1)[2:]}"


def week_of_season(day: date) -> int:
    """Weeks since August 1 of the season's first year (0-based)."""
    start_year = day.year if day.month >= 8 else day.year - 1
    return (day - date(start_year, 8, 1)).days // 7


def utc_now() -> datetime:
    return datetime.now(UTC)


def to_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])
