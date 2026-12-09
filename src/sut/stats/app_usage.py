from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone, tzinfo

from sut.storage.sqlite_store import SQLiteStore
from sut.time_utils import local_date_bounds, now_local, start_of_local_date
from sut.stats.intervals import activity_intervals


@dataclass(frozen=True)
class AppUsage:
    app: str
    process_name: str | None
    duration_seconds: int


def usage_for_date(
    store: SQLiteStore,
    date_value: date,
    max_segment_duration_minutes: int,
    *,
    now: datetime | None = None,
    tz: tzinfo | None = None,
) -> list[AppUsage]:
    """Aggregate observed sessions; use capped estimates for legacy events only."""
    if max_segment_duration_minutes <= 0:
        raise ValueError("max_segment_duration_minutes must be positive.")
    current = now if now is not None else now_local()
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("now must include a timezone.")
    start, end = local_date_bounds(date_value, tz)
    final_end = min(end, current.astimezone(timezone.utc))
    if final_end <= start:
        return []

    totals: dict[tuple[str, str | None], float] = defaultdict(float)
    for interval in activity_intervals(store, start, final_end, max_segment_duration_minutes):
        totals[(interval.app, interval.process_name)] += interval.duration_seconds

    usage = [
        AppUsage(app=app, process_name=process, duration_seconds=int(seconds))
        for (app, process), seconds in totals.items()
        if int(seconds) > 0
    ]
    return sorted(
        usage,
        key=lambda item: (-item.duration_seconds, item.app.casefold(), item.process_name or ""),
    )


def export_usage_json(
    store: SQLiteStore,
    date_value: date,
    max_segment_duration_minutes: int,
    *,
    now: datetime | None = None,
    tz: tzinfo | None = None,
) -> dict:
    current = now if now is not None else now_local()
    usage = usage_for_date(
        store, date_value, max_segment_duration_minutes, now=current, tz=tz
    )
    return {
        "date": date_value.isoformat(),
        "timezone": str(tz or start_of_local_date(date_value).tzinfo),
        "total_tracked_seconds": sum(item.duration_seconds for item in usage),
        "apps": [asdict(item) for item in usage],
    }
