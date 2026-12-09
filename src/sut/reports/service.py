"""Synchronous report generation; callers should schedule this off the GUI thread."""
from __future__ import annotations

import math
import os
import tempfile
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from sut.models import ForegroundContext
from sut.storage.sqlite_store import SQLiteStore

from .deepseek import DeepSeekClient
from .models import ReportRecord, ReportWindow
from .repository import ReportRepository
from .scheduler import _reference_timezone, due_report_windows, report_window

CATEGORY_LABELS = {
    "productive": "工作标记（辅助）", "distraction": "分心", "blocked": "禁止", "neutral": "未分类",
}
MAX_APPS = 20
MAX_TITLES = 25
MAX_SAMPLES = 30


def _text(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _app(value) -> str:
    # The app identity sometimes comes from a path. Only send its basename.
    return _text(str(value or "Unknown").replace("\\", "/").rsplit("/", 1)[-1], 100)


def _markdown_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;").replace("[", "\\[").replace("]", "\\]").replace("`", "\\`").replace("*", "\\*").replace("_", "\\_")


def summarize_intervals(intervals, window: ReportWindow, rules, include_titles: bool) -> dict:
    """Aggregate every valid interval, retaining only bounded display/LLM samples."""
    from sut.rules import classify

    categories = dict.fromkeys(CATEGORY_LABELS, 0.0)
    apps = defaultdict(float)
    titles = defaultdict(float)
    samples = []
    spans = []
    count = 0
    start_utc, end_utc = window.start.astimezone(timezone.utc), window.end.astimezone(timezone.utc)
    for interval in intervals:
        start = max(interval.start.astimezone(timezone.utc), start_utc)
        end = min(interval.end.astimezone(timezone.utc), end_utc)
        seconds = (end - start).total_seconds()
        if not math.isfinite(seconds) or seconds <= 0:
            continue
        context = ForegroundContext(ts=start, app=interval.app,
                                    process_name=interval.process_name, window_title=interval.window_title)
        category = classify(context, rules)
        if category not in categories:
            category = "neutral"
        app = _app(interval.app)
        categories[category] += seconds
        apps[(app, category)] += seconds
        title = _text(interval.window_title, 160) if include_titles else ""
        if title:
            titles[(app, title, category)] += seconds
        count += 1
        spans.append((start, end))
        if len(samples) < MAX_SAMPLES:
            sample = {"app": app, "category": category, "start": start.isoformat(),
                      "end": end.isoformat(), "duration_seconds": round(seconds, 2)}
            if title:
                sample["title"] = title
            samples.append(sample)
    # Coverage is the union, so overlapping sessions cannot exceed 100%.
    covered = 0.0
    previous_end = None
    for start, end in sorted(spans):
        effective_start = max(start, previous_end) if previous_end else start
        covered += max(0.0, (end - effective_start).total_seconds())
        previous_end = max(previous_end, end) if previous_end else end
    period_seconds = (end_utc - start_utc).total_seconds()
    app_rows = sorted(apps.items(), key=lambda row: (-row[1], row[0]))[:MAX_APPS]
    title_rows = sorted(titles.items(), key=lambda row: (-row[1], row[0]))[:MAX_TITLES]
    result = {
        "kind": window.kind, "report_date": window.report_date.isoformat(),
        "period_start": window.start.isoformat(), "period_end": window.end.isoformat(),
        "measurement": "前台驻留记录，不等于实际工作、操作或成果；工作标记仅供辅助分析。",
        "category_seconds": {key: round(value, 2) for key, value in categories.items()},
        "apps": [{"app": app, "category": category, "duration_seconds": round(seconds, 2)}
                 for (app, category), seconds in app_rows],
        "samples": samples,
        "coverage": {
            "period_seconds": period_seconds, "observed_seconds": round(covered, 2),
            "unobserved_seconds": round(max(0.0, period_seconds - covered), 2),
            "interval_count": count, "sample_count": len(samples),
            "omitted_app_groups": max(0, len(apps) - MAX_APPS),
            "omitted_title_groups": max(0, len(titles) - MAX_TITLES),
            "titles_included": include_titles,
            "limits": "应用最多20组，标题最多25组，时段最多30条；应用100字、标题160字。",
            "caveat": "未覆盖时间原因未知；旧数据可能为有上限估算。类别时长含重叠，覆盖时长已去重。",
        },
    }
    if include_titles:
        result["titles"] = [
            {"app": app, "title": title, "category": category, "duration_seconds": round(seconds, 2)}
            for (app, title, category), seconds in title_rows
        ]
    return result


def _duration(seconds: float) -> str:
    return f"{seconds / 60:.1f} 分钟"


def _local_markdown(payload: dict) -> str:
    coverage = payload["coverage"]
    name = {"daily": "日报", "night": "夜间报告", "custom": "自定义区间报告"}[payload["kind"]]
    lines = [f"# {payload['report_date']} {name}", "",
             f"统计区间：{payload['period_start']} 至 {payload['period_end']}（左闭右开）。", "",
             "> 以下是前台驻留记录，不等于实际工作、操作、专注或成果；工作标记只用于辅助分析。", "",
             "## 数据覆盖", "",
             f"记录覆盖 {_duration(coverage['observed_seconds'])} / 区间 {_duration(coverage['period_seconds'])}；"
             f"未覆盖 {_duration(coverage['unobserved_seconds'])}，原因未知。", "",
             coverage["caveat"], "",
             f"有效时段 {coverage['interval_count']} 条；展示时段样本 {coverage['sample_count']} 条。"
             + coverage["limits"], "",
             f"省略应用分组 {coverage['omitted_app_groups']}，省略标题分组 {coverage['omitted_title_groups']}。", "",
             "## 分类驻留时长", "", "| 分类 | 时长 |", "| --- | ---: |"]
    for category, label in CATEGORY_LABELS.items():
        lines.append(f"| {label} | {_duration(payload['category_seconds'][category])} |")
    if payload["kind"] == "night" and not payload["category_seconds"]["productive"]:
        lines.extend(["", "本夜间没有匹配工作标记的记录，不能确认实际工作；其他前台驻留不代表工作成果。"])
    if not coverage["titles_included"]:
        lines.extend(["", "窗口标题已关闭，不纳入报告样本或发送给 DeepSeek。"])
    if not coverage["interval_count"]:
        lines.extend(["", "本时段没有可用的前台驻留记录，无法据此判断实际活动。"])
    else:
        lines.extend(["", "## 应用汇总", "", "| 应用 | 分类 | 时长 |", "| --- | --- | ---: |"])
        for row in payload["apps"]:
            lines.append(f"| {_markdown_text(row['app'])} | {CATEGORY_LABELS[row['category']]} | {_duration(row['duration_seconds'])} |")
        if payload.get("titles"):
            lines.extend(["", "## 标题汇总（截断样本）", "", "| 应用 | 标题 | 分类 | 时长 |", "| --- | --- | --- | ---: |"])
            for row in payload["titles"]:
                lines.append(f"| {_markdown_text(row['app'])} | {_markdown_text(row['title'])} | {CATEGORY_LABELS[row['category']]} | {_duration(row['duration_seconds'])} |")
    return "\n".join(lines) + "\n"


class ReportService:
    def __init__(
        self, config, key_provider, activity_db_path=None, reports_db_path=None, *,
        interval_provider=None, deepseek_client=None,
    ):
        self.config = config
        self.key_provider = key_provider
        self.activity_db_path = Path(activity_db_path or config.storage.sqlite_path).resolve()
        repository_path = Path(reports_db_path or self.activity_db_path.parent / "reports.sqlite").resolve()
        if repository_path == self.activity_db_path:
            raise ValueError("Reports require a separate database file.")
        self.repository = ReportRepository(repository_path)
        self.interval_provider = interval_provider
        self.deepseek_client = deepseek_client or DeepSeekClient()

    @property
    def settings(self):
        return self.config.reports

    def _intervals(self, window: ReportWindow):
        if self.interval_provider is not None:
            return self.interval_provider(window.start, window.end)
        if not self.activity_db_path.exists():
            return []
        from sut.stats.intervals import activity_intervals
        with SQLiteStore(self.activity_db_path, readonly=True) as store:
            return activity_intervals(store, window.start, window.end,
                                      self.config.stats.max_segment_duration_minutes)

    @staticmethod
    def _range_window(start: datetime, end: datetime) -> ReportWindow:
        for boundary in (start, end):
            if not isinstance(boundary, datetime) or boundary.utcoffset() is None:
                raise ValueError("Interval boundaries must be timezone-aware datetimes.")
        if end.astimezone(timezone.utc) <= start.astimezone(timezone.utc):
            raise ValueError("Interval end must be after start.")
        return ReportWindow("custom", start.date(), start, end)

    def summarize_activity(self, start: datetime, end: datetime) -> dict:
        window = self._range_window(start, end)
        return summarize_intervals(self._intervals(window), window, self.config.rules, include_titles=False)

    def timeline(self, start: datetime, end: datetime) -> list[dict]:
        """Return all observed intervals in [start, end), leaving gaps to callers.

        This local view retains full titles and process names; report/LLM samples
        remain independently bounded and respect include_window_titles.
        """
        from sut.rules import classify

        window = self._range_window(start, end)
        start_utc, end_utc = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
        rows = []
        for interval in self._intervals(window):
            left = max(interval.start.astimezone(timezone.utc), start_utc)
            right = min(interval.end.astimezone(timezone.utc), end_utc)
            seconds = (right - left).total_seconds()
            if not math.isfinite(seconds) or seconds <= 0:
                continue
            context = ForegroundContext(ts=left, app=interval.app,
                                        process_name=interval.process_name, window_title=interval.window_title)
            category = classify(context, getattr(self.config, "rules", []))
            rows.append({"start": left, "end": right, "app": interval.app,
                         "process_name": interval.process_name, "window_title": interval.window_title,
                         "category": category if category in CATEGORY_LABELS else "neutral",
                         "duration_seconds": seconds})
        return sorted(rows, key=lambda row: (row["start"], row["end"], row["app"]))

    def _export(self, record: ReportRecord) -> None:
        directory = Path(self.settings.output_dir)
        directory.mkdir(parents=True, exist_ok=True)
        if record.kind == "custom":
            boundaries = [boundary.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
                          for boundary in (record.period_start, record.period_end)]
            filename = f"custom-{boundaries[0]}-{boundaries[1]}.md"
        else:
            filename = f"{record.kind}-{record.report_date.isoformat()}.md"
        target = directory / filename
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                             dir=directory, prefix=".report-", suffix=".tmp", delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(record.markdown)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()

    def generate(self, kind, report_date, force=False, now=None) -> ReportRecord | None:
        # enabled controls automatic scheduling; explicit/manual generation works
        # even when the user has disabled automatic reports.
        day = date.fromisoformat(report_date) if isinstance(report_date, str) else report_date
        current = now if now is not None else datetime.now().astimezone()
        window = report_window(kind, day, self.settings.daily_time, self.settings.night_end_time,
                               tz=_reference_timezone(current))
        if window.end.astimezone(timezone.utc) > current.astimezone(timezone.utc):
            if force:
                raise ValueError(f"该报告时段尚未结束，请在 {window.end.isoformat()} 后生成。")
            return None
        return self._generate_window(window, force)

    def generate_range(
        self, start: datetime, end: datetime, force: bool = True, now: datetime | None = None,
    ) -> ReportRecord:
        """Generate a completed arbitrary interval, identified by its exact instants."""
        window = self._range_window(start, end)
        current = now if now is not None else datetime.now(timezone.utc)
        if not isinstance(current, datetime) or current.utcoffset() is None:
            raise ValueError("now must be a timezone-aware datetime.")
        if end.astimezone(timezone.utc) > current.astimezone(timezone.utc):
            raise ValueError("Interval end must not be after now.")
        record = self._generate_window(window, force)
        assert record is not None  # Only an empty automatic night report is skipped.
        return record

    def _generate_window(self, window: ReportWindow, force: bool) -> ReportRecord | None:
        with self.repository.lock:
            existing = self.repository.find_window(window)
            if not force:
                if existing is not None:
                    self._export(existing)
                    return existing
                if window.kind != "custom" and self.repository.is_skipped(window.kind, window.report_date):
                    return None
            intervals = self._intervals(window)
            llm = getattr(self.config, "llm", SimpleNamespace(enabled=False))
            payload = summarize_intervals(intervals, window, getattr(self.config, "rules", []),
                                          getattr(llm, "include_window_titles", False))
            if window.kind == "night" and not payload["coverage"]["interval_count"]:
                if existing is not None:
                    return existing
                self.repository.skip(window)
                return None
            local = _local_markdown(payload)
            # Commit the complete local report before attempting any networking.
            record = self.repository.save(window, local, "local", force=force)
            self._export(record)
            if not getattr(llm, "enabled", False) or not payload["coverage"]["interval_count"]:
                return record
            key = ""
            try:
                key = self.key_provider() or ""
                if not key.strip():
                    return record
                analysis = self.deepseek_client.summarize(payload, key, llm)
                # Defense in depth for injected clients or a credential echoed by a model.
                analysis = analysis.replace(key.strip(), "[redacted]")
                markdown = local + "\n## DeepSeek 辅助分析\n\n" + analysis + "\n"
                record = self.repository.save(window, markdown, "deepseek", force=True)
            except Exception:
                record = self.repository.save(window, local, "local_fallback",
                                              "DeepSeek summary unavailable.", force=True)
            finally:
                key = ""
            self._export(record)
            return record

    def generate_due(self, now=None) -> list[ReportRecord]:
        if not self.settings.enabled:
            return []
        current = now if now is not None else datetime.now().astimezone()
        generated = []
        for window in due_report_windows(current, daily_time=self.settings.daily_time,
                                         night_end_time=self.settings.night_end_time):
            with self.repository.lock:
                if self.repository.find(window.kind, window.report_date) or self.repository.is_skipped(window.kind, window.report_date):
                    continue
                record = self.generate(window.kind, window.report_date, now=current)
                if record is not None:
                    generated.append(record)
        return generated

    def list_reports(self) -> list[ReportRecord]:
        return self.repository.list()

    def get_report(self, report_id: int) -> ReportRecord | None:
        return self.repository.get(report_id)
