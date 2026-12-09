"""Queue scheduling for desktop reports, without GUI or persistence construction.

The desktop coordinator owns threads and configuration; this worker receives
explicit callbacks so scheduling can be tested without opening user storage.
"""
from __future__ import annotations

import logging
import queue
import time
from typing import Callable


class ReportWorker:
    def __init__(self, *, service_factory, requests, stop, wake,
                 set_busy: Callable[[bool], None], automatic_enabled: Callable[[], bool],
                 on_report, on_info, on_error, logger=None, clock=None):
        self.service_factory = service_factory
        self.requests = requests
        self.stop = stop
        self.wake = wake
        self.set_busy = set_busy
        self.automatic_enabled = automatic_enabled
        self.on_report = on_report
        self.on_info = on_info
        self.on_error = on_error
        self.logger = logger if logger is not None else logging.getLogger(__name__)
        self.clock = clock if clock is not None else time.monotonic
        self.last_auto = float("-inf")

    def run(self) -> None:
        while not self.stop.is_set():
            self.run_cycle()
            self.wake.wait(2)
            self.wake.clear()

    def run_cycle(self) -> None:
        """Drain requests then check due reports; always release busy state."""
        try:
            service = self.service_factory()
            self.set_busy(True)
            while not self.stop.is_set():
                try:
                    kind, report_date, force = self.requests.get_nowait()
                except queue.Empty:
                    break
                try:
                    record = (service.generate_range(*report_date, force=force) if kind == "custom"
                              else service.generate(kind, report_date, force=force))
                    if record is not None:
                        self.on_report(record)
                    else:
                        self.on_info("该时段没有记录到活动，未生成熬夜报告。")
                except Exception as exc:
                    self.on_error(f"报告生成失败：{exc}", always_notify=True)
                finally:
                    self.requests.task_done()
            if self.clock() - self.last_auto >= 30 and not self.stop.is_set():
                self.last_auto = self.clock()
                if self.automatic_enabled():
                    for record in service.generate_due():
                        self.on_report(record)
        except Exception:
            self.on_error("报告服务暂不可用，请检查本地数据库或报告目录。")
            self.logger.exception("report worker failed")
        finally:
            self.set_busy(False)
