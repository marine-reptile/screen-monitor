from __future__ import annotations

import importlib
import logging
import platform
import signal
import threading
import time
from datetime import datetime, timedelta
from collections.abc import Callable

from sut.screen_config import ScreenConfig
from sut.daemon.foreground_watcher import ForegroundWatcher
from sut.daemon.pidfile import PidFile
from sut.logging_config import configure_logging
from sut.models import ForegroundContext, foreground_context_changed
from sut.platform.content import ContentObserver
from sut.storage.sqlite_store import SQLiteStore
from sut.time_utils import now_local

logger = logging.getLogger(__name__)
HEARTBEAT_INTERVAL_SECONDS = 30.0


def check_runtime_support() -> None:
    if platform.system() != "Windows":
        raise RuntimeError("Foreground tracking requires Windows")
    try:
        importlib.import_module("win32gui")
        importlib.import_module("win32process")
    except ImportError as exc:
        raise RuntimeError("Foreground tracking requires pywin32; install the Windows dependencies") from exc


class DaemonRunner:
    def __init__(
        self, config: ScreenConfig,
        on_sample: Callable[[ForegroundContext], None] | None = None,
        on_discontinuity: Callable[[], None] | None = None,
        stop_event: threading.Event | None = None,
    ):
        self.config = config
        self.on_sample = on_sample
        self.on_discontinuity = on_discontinuity
        self.stop_event = stop_event
        self.should_stop = False
        self.previous_context: ForegroundContext | None = None
        self.pidfile = PidFile(config.storage.sqlite_path.parent / "sut.pid")
        self.watcher = ForegroundWatcher(
            include_executable_path=config.watcher.include_executable_path,
            include_window_titles=config.watcher.include_window_titles,
            idle_timeout_seconds=config.watcher.idle_timeout_seconds,
            observer=ContentObserver(config),
            reading_idle_seconds=config.watcher.reading_idle_seconds,
        )
        self._previous_signal_handlers: dict[int, object] = {}

    def install_signal_handlers(self) -> None:
        if threading.current_thread() is not threading.main_thread():
            return

        def request_stop(signum, frame):
            logger.info("Stop requested by signal %s", signum)
            self.should_stop = True

        for signum in (signal.SIGINT, signal.SIGTERM):
            self._previous_signal_handlers[signum] = signal.getsignal(signum)
            signal.signal(signum, request_stop)

    def restore_signal_handlers(self) -> None:
        for signum, handler in self._previous_signal_handlers.items():
            signal.signal(signum, handler)
        self._previous_signal_handlers.clear()

    def run(self) -> None:
        check_runtime_support()
        with self.pidfile:
            configure_logging(self.config.logging.log_dir, self.config.logging.log_level)
            try:
                self.install_signal_handlers()
                with SQLiteStore(self.config.storage.sqlite_path) as store:
                    self._poll(store)
            finally:
                self.restore_signal_handlers()
                observer = getattr(self.watcher, "observer", None)
                if observer:
                    observer.close()

    def _poll(self, store: SQLiteStore) -> None:
        poll_interval = self.config.watcher.foreground_poll_interval_sec
        session_id: int | None = None
        last_success: datetime | None = None
        last_heartbeat: float | None = None
        started = False
        try:
            started_at = now_local()
            with store.transaction():
                store.insert_daemon_marker("daemon_started", started_at)
                session_id = store.start_session(started_at)
            started = True
            logger.info("daemon start; database=%s; poll interval=%s", self.config.storage.sqlite_path,
                        self.config.watcher.foreground_poll_interval_sec)
            while not self.should_stop and not (self.stop_event and self.stop_event.is_set()):
                try:
                    current = self.watcher.read()
                    if self.stop_event and self.stop_event.is_set():
                        break
                    if current is not None and current.payload and current.payload.get("error"):
                        raise RuntimeError(str(current.payload["error"]))
                except Exception:
                    logger.exception("recoverable foreground polling error")
                    current = None
                if current is None:
                    if session_id is not None:
                        # Credit the grace period when Windows reports when it ended.
                        # Other interruptions still end at the last good observation.
                        boundary = last_success or started_at
                        idle_boundary = getattr(self.watcher, "idle_boundary", None)
                        if (last_success is not None and idle_boundary is not None
                                and boundary <= idle_boundary <= boundary + timedelta(seconds=poll_interval * 3)):
                            boundary = idle_boundary
                        with store.transaction():
                            store.finish_session(session_id, boundary)
                            store.insert_daemon_marker("daemon_stopped", boundary)
                        session_id = None
                        if self.on_discontinuity:
                            self.on_discontinuity()
                    self.previous_context = None
                    last_heartbeat = None
                else:
                    if session_id is not None and last_success is not None:
                        elapsed = (current.ts - last_success).total_seconds()
                        gap_limit = max(60.0, poll_interval * 3)
                        if elapsed < 0 or elapsed > gap_limit:
                            with store.transaction():
                                store.finish_session(session_id, last_success)
                                store.insert_daemon_marker("daemon_stopped", last_success)
                            session_id = None
                            self.previous_context = None
                            last_heartbeat = None
                            if self.on_discontinuity:
                                self.on_discontinuity()
                            logger.info("new session after interrupted polling (gap=%s seconds)", elapsed)
                    if session_id is None:
                        started_at = current.ts
                        last_success = None
                        with store.transaction():
                            store.insert_daemon_marker("daemon_started", current.ts)
                            session_id = store.start_session(current.ts)
                    tick = time.monotonic()
                    if foreground_context_changed(self.previous_context, current):
                        store.insert_foreground_change(current, session_id=session_id)
                        self.previous_context = current
                        last_heartbeat = tick
                        logger.info("foreground changed: app=%s process=%s pid=%s",
                                    current.app, current.process_name, current.pid)
                    elif last_heartbeat is None or tick - last_heartbeat >= HEARTBEAT_INTERVAL_SECONDS:
                        store.heartbeat(session_id, current.ts)
                        last_heartbeat = tick
                    last_success = current.ts
                    if self.on_sample:
                        self.on_sample(current)
                if not self.should_stop:
                    if self.stop_event is not None:
                        self.stop_event.wait(poll_interval)
                    else:
                        time.sleep(poll_interval)
        finally:
            if started:
                stopped_at = now_local()
                # The last successful observation bounds usage, including when
                # interruption happens while sleeping or reading the foreground.
                with store.transaction():
                    if session_id is not None:
                        store.finish_session(session_id, last_success or started_at)
                    store.insert_daemon_marker("daemon_stopped", stopped_at)
                logger.info("daemon stop")
