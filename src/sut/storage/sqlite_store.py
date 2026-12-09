from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

from sut.models import ForegroundContext, RawEvent
from sut.storage.migrations import SCHEMA_VERSION, apply_migrations, schema_version
from sut.time_utils import utc_iso


class SQLiteStore:
    def __init__(self, path: Path | str, *, readonly: bool = False):
        self.path = path
        self._transaction_counter = 0
        if str(path) == ":memory:":
            if readonly:
                raise ValueError("An in-memory database cannot be opened read-only.")
            self.conn = sqlite3.connect(":memory:")
        else:
            self.path = Path(path).resolve()
            if readonly:
                self.conn = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)
            else:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        try:
            if readonly:
                version = schema_version(self.conn)
                if not 1 <= version <= SCHEMA_VERSION:
                    raise ValueError(f"Unsupported database schema: {version}")
                self.conn.execute("SELECT id FROM raw_events LIMIT 1")
            else:
                apply_migrations(self.conn)
        except Exception:
            self.conn.close()
            raise

    def __enter__(self) -> "SQLiteStore":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Commit a unit of work, including nested store calls, atomically."""
        self._transaction_counter += 1
        name = f"sut_{self._transaction_counter}"
        self.conn.execute(f"SAVEPOINT {name}")
        try:
            yield
        except BaseException:
            self.conn.execute(f"ROLLBACK TO {name}")
            self.conn.execute(f"RELEASE {name}")
            raise
        else:
            self.conn.execute(f"RELEASE {name}")

    def insert_event(self, event: RawEvent, session_id: int | None = None) -> None:
        with self.transaction():
            self.conn.execute(
                """
                INSERT INTO raw_events (
                    ts, source, event_type, app, process_name, executable_path,
                    window_title, hwnd, pid, confidence, payload_json, session_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    utc_iso(event.ts), event.source, event.event_type, event.app,
                    event.process_name, event.executable_path, event.window_title,
                    event.hwnd, event.pid, event.confidence, event.payload_json, session_id,
                ),
            )

    def insert_foreground_change(
        self, context: ForegroundContext, session_id: int | None = None
    ) -> None:
        payload = json.dumps(context.payload, ensure_ascii=False) if context.payload else None
        with self.transaction():
            self.insert_event(
                RawEvent(
                    ts=context.ts, source="foreground_watcher",
                    event_type="foreground_changed", app=context.app,
                    process_name=context.process_name, executable_path=context.executable_path,
                    window_title=context.window_title, hwnd=context.hwnd, pid=context.pid,
                    confidence=context.confidence, payload_json=payload,
                ),
                session_id=session_id,
            )
            if session_id is not None:
                self.heartbeat(session_id, context.ts)

    def insert_daemon_marker(self, event_type: str, ts: datetime) -> None:
        if event_type not in {"daemon_started", "daemon_stopped"}:
            raise ValueError(f"Unknown daemon marker: {event_type}")
        self.insert_event(
            RawEvent(
                ts=ts, source="foreground_watcher", event_type=event_type,
                app="Screen Usage Tracker", confidence=1.0,
            )
        )

    def start_session(self, started_at: datetime) -> int:
        stamp = utc_iso(started_at)
        with self.transaction():
            cursor = self.conn.execute(
                "INSERT INTO daemon_sessions(started_at, last_seen_at) VALUES (?, ?)",
                (stamp, stamp),
            )
            return int(cursor.lastrowid)

    def heartbeat(self, session_id: int, ts: datetime) -> None:
        stamp = utc_iso(ts)
        with self.transaction():
            cursor = self.conn.execute(
                """
                UPDATE daemon_sessions SET last_seen_at = MAX(last_seen_at, ?)
                WHERE id = ? AND stopped_at IS NULL
                """,
                (stamp, session_id),
            )
            if cursor.rowcount != 1:
                raise ValueError(f"Active daemon session not found: {session_id}")

    def finish_session(self, session_id: int, ts: datetime) -> None:
        stamp = utc_iso(ts)
        with self.transaction():
            cursor = self.conn.execute(
                """
                UPDATE daemon_sessions
                SET last_seen_at = MAX(last_seen_at, ?),
                    stopped_at = MAX(last_seen_at, ?)
                WHERE id = ? AND stopped_at IS NULL
                """,
                (stamp, stamp, session_id),
            )
            if cursor.rowcount != 1:
                raise ValueError(f"Active daemon session not found: {session_id}")

    def latest_event(self) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM raw_events ORDER BY julianday(ts) DESC, id DESC LIMIT 1"
        ).fetchone()

    def latest_foreground(self) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM raw_events WHERE event_type = 'foreground_changed' "
            "ORDER BY julianday(ts) DESC, id DESC LIMIT 1"
        ).fetchone()

    def latest_timeline_before(self, ts: datetime) -> sqlite3.Row | None:
        return self.conn.execute(
            """
            SELECT * FROM raw_events WHERE julianday(ts) < julianday(?)
              AND event_type IN ('foreground_changed', 'daemon_started', 'daemon_stopped')
            ORDER BY julianday(ts) DESC, id DESC LIMIT 1
            """,
            (utc_iso(ts),),
        ).fetchone()

    def latest_session_foreground_before(
        self, session_id: int, ts: datetime
    ) -> sqlite3.Row | None:
        return self.conn.execute(
            """
            SELECT * FROM raw_events WHERE session_id = ?
              AND event_type = 'foreground_changed' AND julianday(ts) < julianday(?)
            ORDER BY julianday(ts) DESC, id DESC LIMIT 1
            """,
            (session_id, utc_iso(ts)),
        ).fetchone()

    def events_between(self, start: datetime, end: datetime) -> list[sqlite3.Row]:
        return list(self.conn.execute(
            """
            SELECT * FROM raw_events
            WHERE julianday(ts) >= julianday(?) AND julianday(ts) <= julianday(?)
              AND event_type IN ('foreground_changed', 'daemon_started', 'daemon_stopped')
            ORDER BY julianday(ts), id
            """,
            (utc_iso(start), utc_iso(end)),
        ))

    def sessions_between(self, start: datetime, end: datetime) -> list[sqlite3.Row]:
        if not self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'daemon_sessions'"
        ).fetchone():
            return []
        return list(self.conn.execute(
            """
            SELECT * FROM daemon_sessions
            WHERE julianday(started_at) <= julianday(?)
              AND julianday(last_seen_at) >= julianday(?)
            ORDER BY julianday(started_at), id
            """,
            (utc_iso(end), utc_iso(start)),
        ))

    def foreground_events_between(self, start_iso: str, end_iso: str) -> list[sqlite3.Row]:
        return list(self.conn.execute(
            """
            SELECT * FROM raw_events WHERE event_type = 'foreground_changed'
              AND julianday(ts) >= julianday(?) AND julianday(ts) <= julianday(?)
            ORDER BY julianday(ts), id
            """,
            (start_iso, end_iso),
        ))

    def latest_foreground_before(self, ts_iso: str) -> sqlite3.Row | None:
        return self.conn.execute(
            """
            SELECT * FROM raw_events WHERE event_type = 'foreground_changed'
              AND julianday(ts) < julianday(?)
            ORDER BY julianday(ts) DESC, id DESC LIMIT 1
            """,
            (ts_iso,),
        ).fetchone()

    def can_open(self) -> bool:
        self.conn.execute("SELECT id FROM raw_events LIMIT 1").fetchone()
        return True


def initialize_database(path: Path) -> None:
    with SQLiteStore(path):
        pass
