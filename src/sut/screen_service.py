from __future__ import annotations

import copy
import logging
import queue
import threading
import time
from dataclasses import asdict
from datetime import date, datetime, timezone
from pathlib import Path

from sut.screen_config import ScreenConfig, load_config, save_config, write_default_config
from sut.credentials import CredentialStore
from sut.daemon.runner import DaemonRunner
from sut.models import ForegroundContext
from sut.reports import ReportService
from sut.reports.worker import ReportWorker
from sut.rules import ReminderEngine, QQDensityEngine
from sut.stats.app_usage import usage_for_date
from sut.storage.sqlite_store import SQLiteStore, initialize_database
from sut.time_utils import start_of_local_date

logger = logging.getLogger(__name__)


class ScreenService:
    """Collect activity and serve monitor UI requests without blocking Qt."""

    _initialize_config = staticmethod(write_default_config)
    _load_config = staticmethod(load_config)

    def _set_desktop_startup(self, enabled: bool) -> None:
        from sut.startup import set_desktop_startup
        set_desktop_startup(self.config_path, enabled, module="sut.screen_desktop")

    def _credential_status(self) -> dict:
        return {"llm_configured": self._credentials.configured()}

    def _stop_extra_workers(self) -> None:
        pass

    def _pending_events(self) -> list[dict]:
        return []

    def __init__(self, config_path: Path):
        self.config_path = Path(config_path).resolve()
        self._initialize_config(self.config_path)
        self.config = self._load_config(self.config_path)
        initialize_database(self.config.storage.sqlite_path)
        self._credentials = CredentialStore(self.config.storage.sqlite_path.parent / "deepseek.key")
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._collector_stop = threading.Event()
        self._wake_reports = threading.Event()
        self._wake_statistics = threading.Event()
        self._timeline_requests = queue.Queue(maxsize=1)
        self._events: queue.SimpleQueue = queue.SimpleQueue()
        self._requests: queue.Queue = queue.Queue(maxsize=8)
        self._threads: list[threading.Thread] = []
        self._runner = None
        self._revision = 0
        self._paused = False
        self._engine = self._new_engine()
        self._qq_engine = QQDensityEngine(self.config.rules, self.config.alerts, max(60, self.config.watcher.foreground_poll_interval_sec * 3))
        self._state = {
            "running": False, "paused": False, "current_app": "", "current_title": "",
            "current_process": "", "category": "neutral", "episode_seconds": 0.0,
            "today_total": 0, "apps": [], "llm_configured": False, "last_error": "",
            "report_busy": False,
        }
        try:
            self._state.update(self._credential_status())
        except RuntimeError as exc:
            self._state["last_error"] = str(exc)

    def _new_engine(self) -> ReminderEngine:
        return ReminderEngine(self.config.rules, self.config.alerts,
                              max(60, self.config.watcher.foreground_poll_interval_sec * 3))

    def _report_service(self) -> ReportService:
        with self._lock:
            config = self.config.model_copy(deep=True)
        return ReportService(config, self._credentials.get,
                             reports_db_path=config.storage.sqlite_path.parent / "reports.sqlite")

    def start(self) -> None:
        if any(thread.is_alive() for thread in self._threads):
            return
        self._stop.clear()
        self._threads = self._worker_threads()
        for thread in self._threads:
            thread.start()

    def _worker_threads(self) -> list[threading.Thread]:
        return [
            threading.Thread(target=self._collect, name="sut-collector", daemon=True),
            threading.Thread(target=self._reports, name="sut-reports", daemon=True),
            threading.Thread(target=self._refresh_statistics, name="sut-statistics", daemon=True),
        ]

    def stop(self) -> None:
        self._stop.set()
        self._collector_stop.set()
        self._wake_reports.set()
        self._wake_statistics.set()
        self._stop_extra_workers()
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(timeout=2)

    def pause(self) -> None:
        with self._lock:
            self._paused = True
            self._state["paused"] = True
            self._state["running"] = False
            self._reset_episode()
            self._collector_stop.set()

    def resume(self) -> None:
        with self._lock:
            self._paused = False
            self._state["paused"] = False
            self._state["last_error"] = ""

    def _reset_episode(self) -> None:
        with self._lock:
            self._engine.reset()
            self._qq_engine.reset()
            self._state.update(category="neutral", episode_seconds=0.0,
                               current_app="", current_title="", current_process="")

    def _on_discontinuity(self) -> None:
        with self._lock:
            self._reset_episode()
            self._state["waiting_for_activity"] = True

    def _sample(self, context: ForegroundContext) -> None:
        with self._lock:
            if self._paused or self._stop.is_set():
                return
            tick = time.monotonic()
            reminder = self._engine.observe(context, tick)
            qq_reminder = self._qq_engine.observe(context, tick)
            self._state.update(
                running=True, waiting_for_activity=False, current_app=context.app or "Unknown",
                current_title=context.window_title or "", current_process=context.process_name or "",
                category=self._engine.category, episode_seconds=self._engine.elapsed_seconds,
                last_error="",
            )
        for alert in (reminder, qq_reminder):
            if alert is not None:
                self._events.put({"type": "alert", **asdict(alert)})

    def _error(self, message: str, *, always_notify: bool = False) -> None:
        with self._lock:
            changed = self._state["last_error"] != message
            self._state["last_error"] = message
        if changed or always_notify:
            self._events.put({"type": "error", "message": message})

    def _collect(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                paused = self._paused
                if not paused:
                    config = self.config.model_copy(deep=True)
                    revision = self._revision
                    self._collector_stop.clear()
            if paused:
                self._stop.wait(0.25)
                continue
            try:
                self._runner = DaemonRunner(config, on_sample=self._sample,
                                            on_discontinuity=self._on_discontinuity,
                                            stop_event=self._collector_stop)
                self._runner.run()
            except Exception as exc:
                self._error(f"采集暂不可用：{exc}")
                logger.exception("desktop collector stopped")
            finally:
                self._runner = None
                with self._lock:
                    self._state.update(running=False, waiting_for_activity=False)
                    self._reset_episode()
            with self._lock:
                changed = revision != self._revision
            if not changed:
                self._stop.wait(1)

    def snapshot(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._state)

    def drain_events(self) -> list[dict]:
        with self._lock:
            events = self._pending_events()
            while len(events) < 100:
                try:
                    events.append(self._events.get_nowait())
                except queue.Empty:
                    break
        return events

    def save_settings(self, config: ScreenConfig, api_key: str | None = None) -> None:
        self._save_settings(config, api_key)

    def _save_settings(self, config: ScreenConfig, api_key: str | None, *, save_extra=None) -> None:
        validated = type(self.config).model_validate(config.model_dump())
        with self._lock:
            if validated.storage.sqlite_path != self.config.storage.sqlite_path:
                raise ValueError("请关闭工具后在配置文件中修改数据库路径")
            if api_key is not None:
                self._credentials.set(api_key)
            if save_extra is not None:
                save_extra(validated)
            if validated.desktop.launch_at_login != self.config.desktop.launch_at_login:
                self._set_desktop_startup(validated.desktop.launch_at_login)
            save_config(validated, self.config_path)
            self.config = self._load_config(self.config_path)
            self._engine = self._new_engine()
            self._qq_engine = QQDensityEngine(self.config.rules, self.config.alerts, max(60, self.config.watcher.foreground_poll_interval_sec * 3))
            self._revision += 1
            self._state.update(self._credential_status())
            self._state["episode_seconds"] = 0.0
            self._state["category"] = "neutral"
            self._collector_stop.set()
        self._wake_reports.set()

    def request_report(self, kind: str, report_date: date, force: bool = True) -> None:
        if kind not in {"daily", "night"}:
            raise ValueError("未知报告类型")
        try:
            self._requests.put_nowait((kind, report_date, force))
        except queue.Full:
            raise RuntimeError("报告队列已满，请等待当前报告完成") from None
        self._wake_reports.set()

    def request_range_report(self, start: datetime, end: datetime) -> None:
        if (start.utcoffset() is None or end.utcoffset() is None
                or end.astimezone(timezone.utc) <= start.astimezone(timezone.utc)):
            raise ValueError("请选择有效的起止时间，结束须晚于开始")
        if end.astimezone(timezone.utc) > datetime.now(timezone.utc):
            raise ValueError("结束时间不能晚于当前时间")
        try:
            self._requests.put_nowait(("custom", (start, end), True))
        except queue.Full:
            raise RuntimeError("报告队列已满，请稍后重试") from None
        self._wake_reports.set()

    def request_timeline(self, start: datetime, end: datetime, request_id: int) -> None:
        try:
            self._timeline_requests.get_nowait()
        except queue.Empty:
            pass
        self._timeline_requests.put_nowait((start, end, request_id))
        self._wake_statistics.set()

    def list_reports(self):
        return self._report_service().list_reports()

    def get_report(self, report_id: int):
        return self._report_service().get_report(report_id)

    def today_activity(self):
        now = datetime.now().astimezone()
        start = start_of_local_date(now.date())
        if start >= now:
            return {}
        data = self._report_service().summarize_activity(start, now)
        apps = {}
        for row in data["apps"]:
            apps[row["app"]] = apps.get(row["app"], 0) + row["duration_seconds"]
        return {"today_total": data["coverage"]["observed_seconds"],
                "category_seconds": data["category_seconds"],
                "apps": [{"app": app, "duration_seconds": seconds} for app, seconds in apps.items()]}

    def _reports(self) -> None:
        ReportWorker(
            service_factory=self._report_service,
            requests=self._requests, stop=self._stop, wake=self._wake_reports,
            set_busy=self._set_report_busy, automatic_enabled=self._automatic_reports_enabled,
            on_report=self._report_event, on_info=self._report_info,
            on_error=self._error, logger=logger,
        ).run()

    def _set_report_busy(self, busy: bool) -> None:
        with self._lock:
            self._state["report_busy"] = busy

    def _automatic_reports_enabled(self) -> bool:
        with self._lock:
            return self.config.reports.enabled

    def _report_info(self, message: str) -> None:
        self._events.put({"type": "info", "message": message})

    def _report_event(self, record) -> None:
        self._events.put({"type": "report", "id": record.id, "kind": record.kind,
                          "report_date": record.report_date.isoformat(),
                          "period_start": record.period_start.isoformat(), "period_end": record.period_end.isoformat()})

    def _refresh_statistics(self) -> None:
        while not self._stop.is_set():
            try:
                with self._lock:
                    config = self.config.model_copy(deep=True)
                with SQLiteStore(config.storage.sqlite_path, readonly=True) as store:
                    usage = usage_for_date(store, date.today(), config.stats.max_segment_duration_minutes)
                with self._lock:
                    self._state["today_total"] = sum(item.duration_seconds for item in usage)
                    self._state["apps"] = [asdict(item) for item in usage]
            except Exception:
                self._error("暂时无法读取今日统计。")
            while not self._stop.is_set():
                try:
                    start, end, request_id = self._timeline_requests.get_nowait()
                except queue.Empty:
                    break
                try:
                    rows = self._report_service().timeline(start, end)
                    self._events.put({"type": "timeline", "request_id": request_id,
                                      "start": start, "end": end, "rows": rows})
                except Exception:
                    self._events.put({"type": "timeline", "request_id": request_id,
                                      "error": "无法读取活动时间轴，请检查数据库。"})
            self._wake_statistics.wait(10)
            self._wake_statistics.clear()
