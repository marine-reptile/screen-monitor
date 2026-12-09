"""Independent report storage. Every operation opens and closes its connection."""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterator

from .models import ReportRecord, ReportWindow

_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


class ReportRepository:
    def __init__(self, path: Path | str):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _LOCKS_GUARD:
            self.lock = _LOCKS.setdefault(str(self.path).casefold(), threading.RLock())
        # Existing repositories are commonly constructed on the GUI thread.
        # Read-only schema inspection must not wait for a generation/network lock.
        with self._connection() as conn:
            if self._schema_current(conn):
                return
        with self.lock, self._connection() as conn:
            # Explicit BEGIN includes all DDL in the rollback boundary. executescript
            # would implicitly commit first and can leave a half-migrated database.
            conn.execute("BEGIN IMMEDIATE")
            if self._schema_current(conn):
                return
            table = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='reports'"
            ).fetchone()
            if not self._reports_current(conn):
                conn.execute("""
                    CREATE TABLE reports_range_migration (
                        id INTEGER PRIMARY KEY,
                        kind TEXT NOT NULL CHECK(kind IN ('daily', 'night', 'custom')),
                        report_date TEXT NOT NULL,
                        markdown TEXT NOT NULL,
                        period_start TEXT NOT NULL,
                        period_end TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        source TEXT NOT NULL CHECK(source IN ('local','deepseek','local_fallback')),
                        error TEXT
                    )
                """)
                if table is not None:
                    conn.execute("""INSERT INTO reports_range_migration
                        (id,kind,report_date,markdown,period_start,period_end,created_at,source,error)
                        SELECT id,kind,report_date,markdown,period_start,period_end,created_at,source,error
                        FROM reports""")
                    conn.execute("DROP TABLE reports")
                conn.execute("ALTER TABLE reports_range_migration RENAME TO reports")
                conn.execute("""CREATE UNIQUE INDEX reports_automatic_date
                    ON reports(kind, report_date) WHERE kind IN ('daily', 'night')""")
                conn.execute("""CREATE UNIQUE INDEX reports_custom_period
                    ON reports(period_start, period_end) WHERE kind = 'custom'""")
            conn.execute("""CREATE TABLE IF NOT EXISTS report_skips (
                kind TEXT NOT NULL,
                report_date TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY(kind, report_date)
            )""")

    @staticmethod
    def _reports_current(conn: sqlite3.Connection) -> bool:
        rows = dict(conn.execute("""SELECT name, sql FROM sqlite_master
            WHERE name IN ('reports', 'reports_automatic_date', 'reports_custom_period')"""))
        return ("'custom'" in (rows.get("reports") or "")
                and rows.get("reports_automatic_date") is not None
                and rows.get("reports_custom_period") is not None)

    @classmethod
    def _schema_current(cls, conn: sqlite3.Connection) -> bool:
        return cls._reports_current(conn) and conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='report_skips'"
        ).fetchone() is not None

    @staticmethod
    def _period_key(window: ReportWindow) -> tuple[str, str]:
        # Canonical UTC strings retain microseconds and deduplicate equivalent
        # instants expressed with different offsets (including DST folds).
        return tuple(boundary.astimezone(timezone.utc).isoformat(timespec="microseconds")
                     for boundary in (window.start, window.end))

    @classmethod
    def _identity(cls, window: ReportWindow) -> tuple[str, tuple[str, ...]]:
        if window.kind == "custom":
            return "kind='custom' AND period_start=? AND period_end=?", cls._period_key(window)
        return "kind=? AND report_date=?", (window.kind, window.report_date.isoformat())

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _record(row: sqlite3.Row | None) -> ReportRecord | None:
        if row is None:
            return None
        return ReportRecord(
            id=row["id"], kind=row["kind"], report_date=date.fromisoformat(row["report_date"]),
            markdown=row["markdown"], period_start=datetime.fromisoformat(row["period_start"]),
            period_end=datetime.fromisoformat(row["period_end"]),
            created_at=datetime.fromisoformat(row["created_at"]), source=row["source"], error=row["error"],
        )

    def list(self) -> list[ReportRecord]:
        with self._connection() as conn:
            return [self._record(row) for row in conn.execute(
                "SELECT * FROM reports ORDER BY report_date DESC, period_end DESC, id DESC"
            )]

    def get(self, report_id: int) -> ReportRecord | None:
        with self._connection() as conn:
            return self._record(conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone())

    def find(self, kind: str, report_date: date) -> ReportRecord | None:
        with self._connection() as conn:
            return self._record(conn.execute(
                "SELECT * FROM reports WHERE kind = ? AND report_date = ?",
                (kind, report_date.isoformat()),
            ).fetchone())

    def find_window(self, window: ReportWindow) -> ReportRecord | None:
        predicate, parameters = self._identity(window)
        with self._connection() as conn:
            return self._record(conn.execute(
                "SELECT * FROM reports WHERE " + predicate, parameters,
            ).fetchone())

    def is_skipped(self, kind: str, report_date: date) -> bool:
        with self._connection() as conn:
            return conn.execute(
                "SELECT 1 FROM report_skips WHERE kind = ? AND report_date = ?",
                (kind, report_date.isoformat()),
            ).fetchone() is not None

    def skip(self, window: ReportWindow) -> None:
        with self.lock, self._connection() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO report_skips VALUES (?, ?, ?)",
                (window.kind, window.report_date.isoformat(), datetime.now(timezone.utc).isoformat()),
            )

    def save(
        self, window: ReportWindow, markdown: str, source: str,
        error: str | None = None, *, force: bool = False,
    ) -> ReportRecord:
        # Only a fixed generic error is persisted, never exception/request text.
        safe_error = "DeepSeek summary unavailable." if error else None
        with self.lock, self._connection() as conn:
            clause = """DO UPDATE SET markdown=excluded.markdown,
                period_start=excluded.period_start, period_end=excluded.period_end,
                created_at=excluded.created_at, source=excluded.source, error=excluded.error""" if force else "DO NOTHING"
            conflict = ("(period_start, period_end) WHERE kind='custom'" if window.kind == "custom"
                        else "(kind, report_date) WHERE kind IN ('daily', 'night')")
            start, end = (self._period_key(window) if window.kind == "custom"
                          else (window.start.isoformat(), window.end.isoformat()))
            conn.execute(
                """INSERT INTO reports(kind,report_date,markdown,period_start,period_end,created_at,source,error)
                VALUES (?,?,?,?,?,?,?,?) ON CONFLICT """ + conflict + " " + clause,
                (window.kind, window.report_date.isoformat(), markdown, start, end,
                 datetime.now(timezone.utc).isoformat(), source, safe_error),
            )
            if window.kind != "custom":
                conn.execute("DELETE FROM report_skips WHERE kind=? AND report_date=?",
                             (window.kind, window.report_date.isoformat()))
            predicate, parameters = self._identity(window)
            return self._record(conn.execute(
                "SELECT * FROM reports WHERE " + predicate, parameters,
            ).fetchone())
