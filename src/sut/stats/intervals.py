from __future__ import annotations

from dataclasses import dataclass
import json
from datetime import datetime, timedelta, timezone

from sut.storage.sqlite_store import SQLiteStore
from sut.time_utils import parse_ts


@dataclass(frozen=True)
class ActivityInterval:
    start: datetime
    end: datetime
    app: str
    process_name: str | None
    window_title: str | None
    page: str = ""
    keywords: tuple[str, ...] = ()

    @property
    def duration_seconds(self) -> float:
        return (self.end - self.start).total_seconds()


def activity_intervals(
    store: SQLiteStore, start: datetime, end: datetime,
    max_segment_duration_minutes: int = 180,
) -> list[ActivityInterval]:
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("Interval boundaries must include a timezone")
    if max_segment_duration_minutes <= 0:
        raise ValueError("max_segment_duration_minutes must be positive")
    start, end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    if end <= start:
        return []
    cap = timedelta(minutes=max_segment_duration_minutes)
    previous = store.latest_timeline_before(start)
    rows = [previous] if previous is not None else []
    rows.extend(store.events_between(start, end))
    sessions = {row["id"]: row for row in store.sessions_between(start, end)}
    seen_ids = {row["id"] for row in rows}
    for session_id in sessions:
        previous = store.latest_session_foreground_before(session_id, start)
        if previous is not None and previous["id"] not in seen_ids:
            rows.append(previous)
            seen_ids.add(previous["id"])
    rows.sort(key=lambda row: (parse_ts(row["ts"]), row["id"]))
    result = []
    next_in_session: dict[int, datetime] = {}
    for index in range(len(rows) - 1, -1, -1):
        row = rows[index]
        if row["event_type"] != "foreground_changed":
            continue
        event_start = parse_ts(row["ts"]).astimezone(timezone.utc)
        segment_start = max(event_start, start)
        session_id = row["session_id"] if "session_id" in row.keys() else None
        if session_id is not None:
            session = sessions.get(session_id)
            if session is None:
                continue
            segment_end = min(end, parse_ts(session["last_seen_at"]),
                              next_in_session.get(session_id, end))
            next_in_session[session_id] = event_start
            segment_start = max(segment_start, parse_ts(session["started_at"]))
        else:
            segment_end = min(end, event_start + cap)
            if index + 1 < len(rows):
                segment_end = min(segment_end, parse_ts(rows[index + 1]["ts"]))
        if segment_end > segment_start:
            try:
                extra = json.loads(row["payload_json"] or "{}") if "payload_json" in row.keys() else {}
            except (TypeError, ValueError):
                extra = {}
            if not isinstance(extra, dict):
                extra = {}
            page = extra.get("page")
            words = extra.get("keywords")
            result.append(ActivityInterval(
                segment_start, segment_end, row["app"] or "Unknown", row["process_name"], row["window_title"],
                page[:180] if isinstance(page, str) else "",
                tuple(w[:32] for w in words[:12] if isinstance(w, str)) if isinstance(words, list) else (),
            ))
    return sorted(result, key=lambda interval: (interval.start, interval.end, interval.app))
