from __future__ import annotations

import os
import tempfile
from datetime import time
from pathlib import Path
from typing import Literal
from uuid import uuid4

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ConfigSection(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StorageConfig(ConfigSection):
    sqlite_path: Path = Path("./data/activity.sqlite")


class LoggingConfig(ConfigSection):
    log_dir: Path = Path("./logs")
    log_level: str = "INFO"

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        normalized = value.upper()
        normalized = {"WARN": "WARNING", "FATAL": "CRITICAL"}.get(normalized, normalized)
        if normalized not in {"NOTSET", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("log_level must be NOTSET, DEBUG, INFO, WARNING, ERROR, or CRITICAL")
        return normalized


class WatcherConfig(ConfigSection):
    foreground_poll_interval_sec: float = Field(default=3, gt=0, allow_inf_nan=False)
    record_only_on_change: bool = True
    include_executable_path: bool = False
    include_window_titles: bool = False
    include_browser_pages: bool = False
    reading_idle_seconds: int = Field(default=0, ge=0, le=1800)
    idle_timeout_seconds: int = Field(default=60, ge=0, le=86400)

    @model_validator(mode="after")
    def validate_change_only(self) -> "WatcherConfig":
        if not self.record_only_on_change:
            raise ValueError("MVP-0 requires record_only_on_change=true")
        return self


class PrivacyConfig(ConfigSection):
    enable_screenshot: bool = False
    enable_ocr: bool = False
    enable_keylogging: bool = False
    enable_mouse_tracking: bool = False
    enable_webpage_body_reading: bool = False
    enable_chat_message_reading: bool = False

    @model_validator(mode="after")
    def validate_privacy(self) -> "PrivacyConfig":
        enabled = [
            name
            for name, value in self.model_dump().items()
            if value is True and name not in {"enable_screenshot", "enable_ocr"}
        ]
        if enabled or self.enable_screenshot != self.enable_ocr:
            raise ValueError("Invalid privacy flags: only paired in-memory screenshot and local OCR are supported")
        return self


class StartupConfig(ConfigSection):
    task_name: str = "ScreenUsageTracker"


class StatsConfig(ConfigSection):
    max_segment_duration_minutes: int = Field(default=180, gt=0)


class ContentRule(ConfigSection):
    id: str = Field(default_factory=lambda: uuid4().hex, min_length=1)
    name: str = Field(min_length=1, max_length=120)
    category: Literal["productive", "distraction", "blocked"]
    field: Literal["title", "process", "app"] = "title"
    behavior: str = Field(default="", max_length=40)
    topic: str = Field(default="", max_length=100)
    pattern: str = Field(min_length=1, max_length=500)
    enabled: bool = True

    @field_validator("name", "pattern")
    @classmethod
    def nonempty_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Rule names and patterns cannot be blank")
        return value


class AlertsConfig(ConfigSection):
    enabled: bool = True
    distraction_seconds: int = Field(default=300, ge=1, le=86400)
    blocked_seconds: int = Field(default=60, ge=1, le=86400)
    qq_density_enabled: bool = True
    qq_window_seconds: int = Field(default=600, ge=1, le=86400)
    qq_threshold_seconds: int = Field(default=300, ge=1, le=86400)

    @model_validator(mode="after")
    def validate_qq_density(self) -> "AlertsConfig":
        if self.qq_threshold_seconds > self.qq_window_seconds:
            raise ValueError("qq_threshold_seconds must not exceed qq_window_seconds")
        return self


class ReportsConfig(ConfigSection):
    enabled: bool = True
    daily_time: str = "23:00"
    night_end_time: str = "06:00"
    output_dir: Path = Path("./reports")

    @field_validator("daily_time", "night_end_time")
    @classmethod
    def validate_clock(cls, value: str) -> str:
        parsed = time.fromisoformat(value)
        if len(value) != 5 or parsed.tzinfo is not None or parsed.second or parsed.microsecond:
            raise ValueError("Report times must use HH:MM")
        return parsed.strftime("%H:%M")

    @model_validator(mode="after")
    def night_ends_next_morning(self) -> "ReportsConfig":
        if self.night_end_time >= self.daily_time:
            raise ValueError("Night end time must be earlier in the day than daily report time")
        return self


class LLMConfig(ConfigSection):
    enabled: bool = False
    batch_analysis: bool = False
    base_url: str = "https://api.deepseek.com"
    model: Literal["deepseek-chat", "deepseek-reasoner"] = "deepseek-chat"
    timeout_seconds: int = Field(default=45, ge=5, le=120)
    include_window_titles: bool = False

    @field_validator("base_url")
    @classmethod
    def official_endpoint(cls, value: str) -> str:
        value = value.rstrip("/")
        if value not in {"https://api.deepseek.com", "https://api.deepseek.com/v1"}:
            raise ValueError("Use the official HTTPS DeepSeek API endpoint")
        return value


class DesktopConfig(ConfigSection):
    minimize_to_tray: bool = True
    start_minimized: bool = False
    launch_at_login: bool = False




class ScreenConfig(ConfigSection):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    storage: StorageConfig = StorageConfig()
    logging: LoggingConfig = LoggingConfig()
    watcher: WatcherConfig = WatcherConfig()
    privacy: PrivacyConfig = PrivacyConfig()
    startup: StartupConfig = StartupConfig()
    stats: StatsConfig = StatsConfig()
    rules: list[ContentRule] = Field(default_factory=list)
    alerts: AlertsConfig = AlertsConfig()
    reports: ReportsConfig = ReportsConfig()
    llm: LLMConfig = LLMConfig()
    desktop: DesktopConfig = DesktopConfig()
    root_dir: Path = Path(".")

    @model_validator(mode="after")
    def resolve_paths(self) -> "ScreenConfig":
        root = self.root_dir.resolve()
        self.storage.sqlite_path = _resolve_under_root(self.storage.sqlite_path, root)
        self.logging.log_dir = _resolve_under_root(self.logging.log_dir, root)
        self.reports.output_dir = _resolve_under_root(self.reports.output_dir, root)
        if len({rule.id for rule in self.rules}) != len(self.rules):
            raise ValueError("Rule IDs must be unique")
        return self


def _resolve_under_root(path: Path, root: Path) -> Path:
    return path if path.is_absolute() else (root / path).resolve()


def load_config(path: Path = Path("config.yaml"), *, config_type=ScreenConfig) -> ScreenConfig:
    config_path = path.resolve()
    if not config_path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")
    with config_path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ValueError("Config must contain a YAML mapping")
    # Paths are always relative to the actual config file, not a YAML override.
    data["root_dir"] = config_path.parent
    return config_type.model_validate(data)


def save_config(config: ScreenConfig, path: Path) -> None:
    """Validate and atomically replace settings; credentials are stored separately."""
    target = Path(path).resolve()
    data = config.model_dump(mode="json", exclude={"root_dir"})
    validated = type(config).model_validate({**data, "root_dir": target.parent})
    data = validated.model_dump(mode="json", exclude={"root_dir"})
    for section, key in (("storage", "sqlite_path"), ("logging", "log_dir"), ("reports", "output_dir")):
        candidate = Path(data[section][key])
        try:
            data[section][key] = str(candidate.relative_to(target.parent))
        except ValueError:
            pass
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent,
                                         prefix=".sut-config-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            yaml.safe_dump(data, handle, allow_unicode=True, sort_keys=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def write_default_config(path: Path = Path("config.yaml"), force: bool = False, *, template_name="screen-default.yaml") -> Path:
    target = path.resolve()
    if target.exists() and not force:
        return target
    template = (Path(__file__).parent / template_name).read_text(encoding="utf-8")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("w" if force else "x", encoding="utf-8") as handle:
            handle.write(template)
    except FileExistsError:
        # Another initializer created it after our check; preserve their file.
        if force:
            raise
    return target
