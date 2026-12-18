from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

from sut.models import ForegroundContext
from sut.platform.windows_foreground import desktop_idle_milliseconds, get_foreground_context
from sut.time_utils import now_local
from sut.stats.behavior import PLAYERS, READERS, process_name


class ForegroundWatcher:
    def __init__(
        self,
        include_executable_path: bool = False,
        reader: Callable[[bool, bool], ForegroundContext] = get_foreground_context,
        *,
        include_window_titles: bool = False,
        idle_timeout_seconds: int = 60,
        activity_check: Callable[[int], bool] | None = None,
        observer=None,
        reading_idle_seconds: int = 0,
    ):
        self.include_executable_path = include_executable_path
        self.include_window_titles = include_window_titles
        self.idle_timeout_seconds = idle_timeout_seconds
        self.reader = reader
        self.activity_check = activity_check
        self.idle_boundary: datetime | None = None
        self.observer = observer
        self.reading_idle_seconds = reading_idle_seconds
        self.reading_window = None

    def _inactive(self):
        self.reading_window = None
        if self.observer:
            self.observer.reset()
        return None

    def read(self) -> ForegroundContext | None:
        self.idle_boundary = None
        if self.activity_check is not None:
            if not self.activity_check(self.idle_timeout_seconds):
                return self._inactive()
        else:
            threshold_ms = self.idle_timeout_seconds * 1000
            idle_ms = desktop_idle_milliseconds(measure_input=bool(threshold_ms))
            if idle_ms is None:
                return self._inactive()
            if threshold_ms and self.reading_window and self.reading_idle_seconds and idle_ms >= threshold_ms:
                import win32gui
                if str(win32gui.GetForegroundWindow()) == self.reading_window:
                    threshold_ms = max(threshold_ms, 1000 * self.reading_idle_seconds)
            if threshold_ms and idle_ms >= threshold_ms:
                self.idle_boundary = now_local() - timedelta(milliseconds=idle_ms - threshold_ms)
                return self._inactive()
        extra = self.observer and (self.observer.pages or self.observer.ocr)
        context = self.reader(self.include_executable_path, bool(self.include_window_titles or extra))
        if self.observer and not (context.payload or {}).get("error"):
            def still_current():
                import win32gui
                return (str(win32gui.GetForegroundWindow()) == context.hwnd
                        and win32gui.GetWindowText(int(context.hwnd)) == raw_title)
            raw_title = context.window_title or ""
            context = self.observer.enrich(context, still_current)
        if context is None:
            return self._inactive()
        proc = process_name(context.process_name)
        self.reading_window = context.hwnd if proc in READERS | PLAYERS else None
        return context
