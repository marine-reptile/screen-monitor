"""Pure local-calendar scheduling, with no persistence or network access."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone, tzinfo

from .models import ReportKind, ReportWindow


def _parse_clock(value: str) -> time:
    if len(value) != 5 or value[2] != ":" or not (value[:2] + value[3:]).isdigit():
        raise ValueError("Report times must use HH:MM.")
    return time(int(value[:2]), int(value[3:]))


def _local_boundary(day: date, clock: time, tz: tzinfo | None) -> datetime:
    value = datetime.combine(day, clock)
    # Resolving each boundary separately preserves the system's historical DST.
    if tz is None:
        return value.astimezone()
    value = value.replace(tzinfo=tz, fold=0)
    # Normalize nonexistent wall times forward through the UTC round trip.
    return value.astimezone(timezone.utc).astimezone(tz)


def _reference_timezone(now: datetime) -> tzinfo | None:
    if now.tzinfo is None:
        return None
    # datetime.now().astimezone() exposes a fixed-offset snapshot. Use the OS
    # timezone at each boundary when the snapshot is the system local zone.
    if isinstance(now.tzinfo, timezone) and now.tzinfo == now.astimezone().tzinfo:
        return None
    return now.tzinfo


def report_window(
    kind: ReportKind, report_date: date, daily_time: str = "23:00",
    night_end_time: str = "06:00", *, tz: tzinfo | None = None,
) -> ReportWindow:
    daily = _parse_clock(daily_time)
    night = _parse_clock(night_end_time)
    if night >= daily:
        raise ValueError("night_end_time must precede daily_time on the clock.")
    if kind == "daily":
        start = _local_boundary(report_date - timedelta(days=1), daily, tz)
        end = _local_boundary(report_date, daily, tz)
    elif kind == "night":
        start = _local_boundary(report_date, daily, tz)
        end = _local_boundary(report_date + timedelta(days=1), night, tz)
    else:
        raise ValueError("Unknown report kind.")
    return ReportWindow(kind, report_date, start, end)


def due_report_windows(
    now: datetime, lookback_days: int = 2, daily_time: str = "23:00",
    night_end_time: str = "06:00",
) -> list[ReportWindow]:
    """Return finished windows from the last N local report dates, including today.

    Naive timestamps mean system local time. An explicit timezone (e.g.
    ZoneInfo) permits deterministic scheduling in that zone, including DST.
    """
    if not isinstance(lookback_days, int) or isinstance(lookback_days, bool) or lookback_days < 1:
        raise ValueError("lookback_days must be a positive integer.")
    tz = _reference_timezone(now)
    current = now.astimezone() if now.tzinfo is None else now
    result = []
    for offset in range(lookback_days - 1, -1, -1):
        day = current.date() - timedelta(days=offset)
        for kind in ("daily", "night"):
            window = report_window(kind, day, daily_time, night_end_time, tz=tz)
            if window.end.astimezone(timezone.utc) <= current.astimezone(timezone.utc):
                result.append(window)
    return sorted(result, key=lambda item: item.end.astimezone(timezone.utc))
