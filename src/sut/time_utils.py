from __future__ import annotations

from datetime import date, datetime, time, timedelta, tzinfo, timezone


def now_local() -> datetime:
    return datetime.now().astimezone()


def parse_ts(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def utc_iso(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamps must include a timezone.")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def local_tz() -> tzinfo:
    return now_local().tzinfo or timezone.utc


def start_of_local_date(date_value: date, tz: tzinfo | None = None) -> datetime:
    midnight = datetime.combine(date_value, time.min)
    # Resolve the system offset at the requested date, not at today's date.
    return midnight.replace(tzinfo=tz) if tz is not None else midnight.astimezone()


def end_of_local_date(date_value: date, tz: tzinfo | None = None) -> datetime:
    return start_of_local_date(date_value + timedelta(days=1), tz) - timedelta(microseconds=1)


def local_date_bounds(date_value: date, tz: tzinfo | None = None) -> tuple[datetime, datetime]:
    """Return UTC bounds for a half-open local calendar day, including DST days."""
    start = start_of_local_date(date_value, tz).astimezone(timezone.utc)
    end = start_of_local_date(date_value + timedelta(days=1), tz).astimezone(timezone.utc)
    return start, end


def format_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes = remainder // 60
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"
