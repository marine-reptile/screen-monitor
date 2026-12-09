from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

from sut.models import ForegroundContext
from sut.platform.windows_foreground import desktop_idle_milliseconds, get_foreground_context
from sut.time_utils import now_local


class ForegroundWatcher:
    def __init__(
        self,
        include_executable_path: bool = False,
        reader: Callable[[bool, bool], ForegroundContext] = get_foreground_context,
        *,
        include_window_titles: bool = False,
        idle_timeout_seconds: int = 60,
        activity_check: Callable[[int], bool] | None = None,
    ):
        self.include_executable_path = include_executable_path
        self.include_window_titles = include_window_titles
        self.idle_timeout_seconds = idle_timeout_seconds
        self.reader = reader
        self.activity_check = activity_check
        self.idle_boundary: datetime | None = None

    def read(self) -> ForegroundContext | None:
        self.idle_boundary = None
        if self.activity_check is not None:
            if not self.activity_check(self.idle_timeout_seconds):
                return None
        else:
            threshold_ms = self.idle_timeout_seconds * 1000
            idle_ms = desktop_idle_milliseconds(measure_input=bool(threshold_ms))
            if idle_ms is None:
                return None
            if threshold_ms and idle_ms >= threshold_ms:
                self.idle_boundary = now_local() - timedelta(milliseconds=idle_ms - threshold_ms)
                return None
        return self.reader(self.include_executable_path, self.include_window_titles)
