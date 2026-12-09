from __future__ import annotations

import sqlite3

SCHEMA_VERSION = 2


def schema_version(conn: sqlite3.Connection) -> int:
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_meta'"
    ).fetchone()
    if not exists:
        return 0
    row = conn.execute(
        "SELECT value FROM schema_meta WHERE key = 'schema_version'"
    ).fetchone()
    return int(row[0]) if row else 0


def apply_migrations(conn: sqlite3.Connection) -> None:
    version = schema_version(conn)
    if version > SCHEMA_VERSION:
        raise ValueError(
            f"Database schema {version} is newer than supported schema {SCHEMA_VERSION}."
        )
    if version == SCHEMA_VERSION:
        return

    with conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS raw_events (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              ts TEXT NOT NULL,
              source TEXT NOT NULL,
              event_type TEXT NOT NULL,
              app TEXT,
              process_name TEXT,
              executable_path TEXT,
              window_title TEXT,
              hwnd TEXT,
              pid INTEGER,
              confidence REAL NOT NULL DEFAULT 1.0,
              payload_json TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_meta (
              key TEXT PRIMARY KEY,
              value TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_raw_events_ts ON raw_events(ts)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_raw_events_type_ts "
            "ON raw_events(event_type, ts)"
        )
        # Legacy databases contain local ISO timestamps with different UTC offsets.
        # An expression index lets old and new UTC records sort by actual instant.
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_raw_events_instant "
            "ON raw_events(julianday(ts), id)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS daemon_sessions (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              started_at TEXT NOT NULL,
              last_seen_at TEXT NOT NULL,
              stopped_at TEXT
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_daemon_sessions_start "
            "ON daemon_sessions(started_at)"
        )
        columns = {row[1] for row in conn.execute("PRAGMA table_info(raw_events)")}
        if "session_id" not in columns:
            conn.execute("ALTER TABLE raw_events ADD COLUMN session_id INTEGER")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_raw_events_session_instant "
            "ON raw_events(session_id, julianday(ts), id)"
        )
        conn.execute(
            """
            INSERT INTO schema_meta(key, value) VALUES('schema_version', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (str(SCHEMA_VERSION),),
        )
