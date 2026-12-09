"""Report values; timestamps are timezone-aware and periods are half-open."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

ReportKind = Literal["daily", "night", "custom"]
ReportSource = Literal["local", "deepseek", "local_fallback"]


@dataclass(frozen=True)
class ReportWindow:
    kind: ReportKind
    report_date: date
    start: datetime
    end: datetime


@dataclass(frozen=True)
class ReportRecord:
    id: int
    kind: ReportKind
    report_date: date
    markdown: str
    period_start: datetime
    period_end: datetime
    created_at: datetime
    source: ReportSource
    error: str | None = None
