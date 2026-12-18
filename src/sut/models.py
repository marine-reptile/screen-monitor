from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ForegroundContext(BaseModel):
    ts: datetime
    hwnd: str | None = None
    pid: int | None = None
    process_name: str | None = None
    executable_path: str | None = None
    window_title: str | None = None
    app: str | None = None
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    payload: dict[str, Any] | None = None


def foreground_context_changed(
    previous: ForegroundContext | None, current: ForegroundContext
) -> bool:
    if previous is None:
        return True
    return (
        previous.pid != current.pid
        or previous.process_name != current.process_name
        or previous.window_title != current.window_title
        or previous.payload != current.payload
    )


class RawEvent(BaseModel):
    ts: datetime
    source: str
    event_type: str
    app: str | None = None
    process_name: str | None = None
    executable_path: str | None = None
    window_title: str | None = None
    hwnd: str | None = None
    pid: int | None = None
    confidence: float = 1.0
    payload_json: str | None = None
