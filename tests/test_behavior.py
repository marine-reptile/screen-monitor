"""Synthetic windows only. Never touch the workstation's records or foreground."""
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import Mock

import pytest

from sut.daemon.foreground_watcher import ForegroundWatcher
from sut.models import ForegroundContext, foreground_context_changed
from sut.platform.content import ContentObserver, clean_page
from sut.reports.models import ReportWindow
from sut.reports.scheduler import report_window
from sut.reports.service import ReportService
from sut.screen_config import ScreenConfig, ContentRule
from sut.stats.behavior import analyze, DEV, GAME, STUDY, UNKNOWN
from sut.stats.intervals import ActivityInterval
from sut.storage.sqlite_store import SQLiteStore

START = datetime(2026, 1, 1, 23, 30, tzinfo=timezone(timedelta(hours=8)))
END = START + timedelta(hours=2)
WINDOW = ReportWindow("custom", START.date(), START, END)


def span(minute, title, proc="chrome", duration=10, **kwargs):
    start = START + timedelta(minutes=minute)
    return ActivityInterval(start, start + timedelta(minutes=duration), proc, proc+".exe", title, **kwargs)


def fake(title="Demo - Google Chrome", proc="chrome.exe"):
    return ForegroundContext(ts=START, hwnd="100", pid=250, process_name=proc, app="App", window_title=title)


def test_three_browser_activities_and_cross_midnight():
    rows = [span(0, "Python Docs - Google Chrome"), span(10, "游戏攻略"), span(20, "课程视频", duration=20)]
    result = analyze(rows, WINDOW, [])
    assert result["totals"] == {DEV: 600, GAME: 600, STUDY: 1200}
    assert result["switches"] == 2
    assert result["topics"][DEV, "Python Docs"] == 600
    assert result["days"]["2026-01-02"][STUDY] == 600
    assert sum(map(sum, [v.values() for v in result["days"].values()])) == 2400


def test_project_grouping_preserves_gaps_and_deduplicates_overlaps():
    rows = [span(0, "editor.py - Alpha - Visual Studio Code", "code"), span(10, "Python docs"),
            span(20, "", "pwsh", 5), span(25, "test.py - Alpha - Visual Studio Code", "code"),
            span(35, "demo.py - Beta - Visual Studio Code", "code"),
            span(50, "demo.py - Beta - Visual Studio Code", "code"), span(55, None)]
    result = analyze(reversed(rows), WINDOW, [])
    assert [b["topic"] for b in result["blocks"]] == ["Alpha", "Beta", "Beta", "浏览器页面未知"]
    assert result["topics"][DEV, "Alpha"] == 2100
    assert result["totals"] == {DEV: 3300, UNKNOWN: 300}
    assert result["blocks"][0]["apps"] == ["code", "chrome", "pwsh"]


def test_custom_classification_takes_priority():
    rule = ContentRule(name="lesson", field="title", pattern="Python", category="productive",
                       behavior=STUDY, topic="课程")
    assert analyze([span(0, "Python")], WINDOW, [rule])["topics"] == {(STUDY, "课程"): 600}


@pytest.mark.parametrize("address", ["file:///foo", "https://user:pw@site.com/path",
                                     "https://accounts.example.org", "edge://settings",
                                     "https://demo.org/login?token=123", "search query"])
def test_private_or_invalid_pages(address):
    assert not clean_page(address)


def test_capture_defaults_sensitivity_and_window_change(tmp_path):
    config = ScreenConfig(root_dir=tmp_path)
    probe = Mock()
    assert ContentObserver(config, probe).enrich(fake(), lambda: True).window_title is None
    probe.assert_not_called()
    config.watcher.include_window_titles = config.watcher.include_browser_pages = True
    config.privacy.enable_screenshot = config.privacy.enable_ocr = True
    observer = ContentObserver(config, probe)
    for item in [fake("支付"), fake("A", "WeChat.exe"), fake("Password"), fake("无痕模式")]:
        assert observer.enrich(item, lambda: True).window_title is None
    probe.assert_not_called()
    assert observer.enrich(fake(), lambda: False) is None
    probe.assert_not_called()


def test_capture_throttle_persistence_and_private_ai_projection(tmp_path):
    config = ScreenConfig(root_dir=tmp_path)
    config.watcher.include_browser_pages = True
    config.privacy.enable_screenshot = config.privacy.enable_ocr = True
    probe = Mock(side_effect=["https://demo.org/course?private=1#hash", "线 性 代 数 private123",
                            "https://demo.org/course", "https://github.com/synthetic/test"])
    observer = ContentObserver(config, probe, clock=lambda: 100)
    first, same, other = [observer.enrich(fake(), lambda: True) for _ in range(3)]
    assert first.window_title is None
    assert first.payload == {"page": "demo.org/course", "keywords": ["线性代数"]}
    assert not foreground_context_changed(first, same)
    assert foreground_context_changed(same, other)
    assert other.payload["keywords"] == []
    other.ts = START + timedelta(minutes=10)
    with SQLiteStore(config.storage.sqlite_path) as store:
        sid = store.start_session(START)
        store.insert_foreground_change(first, sid)
        store.insert_foreground_change(other, sid)
        store.finish_session(sid, END)
        assert "private" not in str([dict(row) for row in store.events_between(START, END)])
    config.llm.enabled = True
    client = Mock()
    client.summarize.return_value = "stub"
    service = ReportService(config, lambda: "synthetic", deepseek_client=client)
    rows = service.timeline(START, END, include_behavior=True)
    assert [r["behavior"] for r in rows] == [STUDY, DEV]
    record = service.generate_range(START, END, now=END)
    assert "demo.org/course" in record.markdown and "每日趋势" in record.markdown
    wire = json.dumps(client.summarize.call_args.args[0], ensure_ascii=False)
    assert all(value not in wire for value in ("demo.org", "github.com", "线性代数", "private123"))
    assert STUDY in wire and DEV in wire


def test_batches_and_single_request_cover_entire_window(tmp_path):
    config = ScreenConfig(root_dir=tmp_path)
    config.llm.enabled = True
    config.llm.include_window_titles = True
    rows = [span(i, f"title {i}", duration=1) for i in range(120)]
    client = Mock()
    client.summarize.return_value = "stub"
    service = ReportService(config, lambda: "synthetic", interval_provider=lambda *_: rows, deepseek_client=client)
    service.generate_range(START, END, now=END)
    assert client.summarize.call_count == 1
    samples = client.summarize.call_args.args[0]["samples"]
    assert [samples[0]["title"], samples[-1]["title"]] == ["title 0", "title 119"]
    config.llm.batch_analysis = True
    client.summarize.reset_mock()
    service.generate_range(START, END, now=END)
    assert client.summarize.call_count == 3
    assert [call.args[0]["samples"][0]["title"] for call in client.summarize.call_args_list] == [
        "title 0", "title 40", "title 80"]


def test_reading_timeout_only_extends_same_window(monkeypatch):
    import sys
    from types import SimpleNamespace
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(GetForegroundWindow=lambda: 100))
    monkeypatch.setattr("sut.daemon.foreground_watcher.desktop_idle_milliseconds",
                        Mock(side_effect=[0, 75000, 120000, None]))
    watcher = ForegroundWatcher(reader=lambda *_: fake(proc="SumatraPDF.exe"), reading_idle_seconds=120)
    assert watcher.read() and watcher.read()
    assert watcher.read() is None and watcher.idle_boundary
    assert watcher.read() is None and watcher.idle_boundary is None


def test_daily_windows_tile_and_night_is_supplement():
    one = report_window("daily", START.date(), "20:00", "14:00")
    two = report_window("daily", START.date() + timedelta(days=1), "20:00", "14:00")
    night = report_window("night", START.date(), "20:00", "14:00")
    assert one.end == two.start == night.start < night.end < two.end
