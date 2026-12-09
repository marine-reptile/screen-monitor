from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime
from math import isfinite

from sut.screen_config import AlertsConfig, ContentRule
from sut.models import ForegroundContext

PRIORITY = {"blocked": 0, "distraction": 1, "productive": 2}
LABELS = {"blocked": "禁止内容", "distraction": "无意义内容", "productive": "工作", "neutral": "未分类"}

_QQ_NAMES = frozenset({"qq.exe", "qq", "腾讯qq"})
_WECHAT_NAMES = frozenset({"wechat.exe", "weixin.exe", "wechat", "weixin", "微信"})
_QQ_RULE = ContentRule(id="builtin-qq", name="QQ", category="distraction", field="process", pattern="QQ.exe")
_WECHAT_RULE = ContentRule(id="builtin-wechat", name="微信", category="productive",
                           field="process", pattern="WeChat.exe")


def _has_app_name(context: ForegroundContext, names: frozenset[str]) -> bool:
    # Titles and substring matching must never identify a built-in application.
    return any(value and value.casefold() in names for value in (context.process_name, context.app))


def match_rule(context: ForegroundContext, rules: list[ContentRule]) -> ContentRule | None:
    values = {"title": context.window_title or "", "process": context.process_name or "", "app": context.app or ""}
    for rule in sorted(rules, key=lambda item: PRIORITY[item.category]):
        if rule.enabled and rule.pattern.casefold() in values[rule.field].casefold():
            return rule
    if _has_app_name(context, _QQ_NAMES):
        return _QQ_RULE
    if _has_app_name(context, _WECHAT_NAMES):
        return _WECHAT_RULE
    return None


def classify(context: ForegroundContext, rules: list[ContentRule]) -> str:
    rule = match_rule(context, rules)
    return rule.category if rule else "neutral"


@dataclass(frozen=True)
class Reminder:
    category: str
    rule_name: str
    elapsed_seconds: float
    message: str
    kind: str = "continuous"


class ReminderEngine:
    """One reminder per continuous category episode, based on observed samples."""
    def __init__(self, rules: list[ContentRule], settings: AlertsConfig, gap_limit: float = 60):
        self.rules = rules
        self.settings = settings
        self.gap_limit = gap_limit
        self.reset()

    def reset(self) -> None:
        self.category = "neutral"
        self.elapsed_seconds = 0.0
        self._last_time: datetime | None = None
        self._last_tick: float | None = None
        self._last_density_qq = False
        self._notified = False

    def observe(self, context: ForegroundContext, monotonic_time: float | None = None) -> Reminder | None:
        if context.payload and context.payload.get("error"):
            self.reset()
            return None
        rule = match_rule(context, self.rules)
        category = rule.category if rule else "neutral"
        elapsed = 0.0
        if self._last_time is not None:
            wall_elapsed = (context.ts - self._last_time).total_seconds()
            elapsed = (monotonic_time - self._last_tick
                       if monotonic_time is not None and self._last_tick is not None else wall_elapsed)
            if wall_elapsed < 0 or wall_elapsed > self.gap_limit or elapsed < 0 or elapsed > self.gap_limit:
                self.reset()
                elapsed = 0.0
        density_qq = (category == "distraction" and self.settings.qq_density_enabled
                      and _has_app_name(context, _QQ_NAMES))
        if category != self.category or density_qq or self._last_density_qq:
            self.elapsed_seconds = 0.0
            self._notified = False
        else:
            self.elapsed_seconds += elapsed
        self.category = category
        self._last_time = context.ts
        self._last_tick = monotonic_time
        self._last_density_qq = density_qq
        if not self.settings.enabled or self._notified or category not in {"blocked", "distraction"}:
            return None
        if density_qq:
            # QQDensityEngine owns QQ distraction alerts; blocked rules still apply.
            return None
        threshold = (self.settings.blocked_seconds if category == "blocked"
                     else self.settings.distraction_seconds)
        if self.elapsed_seconds < threshold:
            return None
        self._notified = True
        name = rule.name if rule else LABELS[category]
        return Reminder(category, name, self.elapsed_seconds,
                        f"你已连续浏览{LABELS[category]} {int(self.elapsed_seconds // 60)} 分钟。\n"
                        f"匹配规则：{name}\n可以关闭当前内容，回到原本计划的事情。")


class QQDensityEngine:
    """Rolling QQ residence time across every successful foreground sample.

    Feed this alongside ReminderEngine, even when the foreground did not change.
    Each interval belongs to the previous sample. A sample switching away from QQ
    can therefore complete the threshold. Call reset() on pause or discontinuity,
    and rebuild the engine when rules/settings change. Gaps and errors also reset.
    A high-density episode alerts only once; falling below the threshold rearms it,
    with at least one full window between alerts even across separate episodes.
    """

    def __init__(self, rules: list[ContentRule], settings: AlertsConfig, gap_limit: float = 60):
        self.rules = rules
        self.settings = settings
        self.gap_limit = gap_limit
        self.reset()

    def reset(self) -> None:
        self.elapsed_seconds = 0.0
        self._intervals: deque[tuple[float, float]] = deque()
        self._last_time: datetime | None = None
        self._last_tick: float | None = None
        self._last_qq = False
        self._rule_name = "QQ"
        self._clock = 0.0
        self._notified = False
        self._last_notification: float | None = None

    def observe(self, context: ForegroundContext, monotonic_time: float | None = None) -> Reminder | None:
        if (not self.settings.enabled or not self.settings.qq_density_enabled
                or (context.payload and context.payload.get("error"))
                or (monotonic_time is not None and not isfinite(monotonic_time))):
            self.reset()
            return None

        rule = match_rule(context, self.rules)
        is_qq = _has_app_name(context, _QQ_NAMES)
        # An explicit productive/blocked QQ rule opts out of density entirely.
        if is_qq and rule is not None and rule.category != "distraction":
            self.reset()
            return None
        current_qq = is_qq and rule is not None and rule.category == "distraction"
        elapsed = 0.0
        if self._last_time is not None:
            wall_elapsed = (context.ts - self._last_time).total_seconds()
            elapsed = (monotonic_time - self._last_tick
                       if monotonic_time is not None and self._last_tick is not None else wall_elapsed)
            if (wall_elapsed < 0 or wall_elapsed > self.gap_limit
                    or elapsed < 0 or elapsed > self.gap_limit):
                self.reset()
                elapsed = 0.0

        start = self._clock
        self._clock += elapsed
        if self._last_qq and elapsed > 0:
            if self._intervals and self._intervals[-1][1] == start:
                previous_start, _ = self._intervals.pop()
                self._intervals.append((previous_start, self._clock))
            else:
                self._intervals.append((start, self._clock))
            self.elapsed_seconds += elapsed

        cutoff = self._clock - self.settings.qq_window_seconds
        while self._intervals and self._intervals[0][1] <= cutoff:
            begin, end = self._intervals.popleft()
            self.elapsed_seconds -= end - begin
        if self._intervals and self._intervals[0][0] < cutoff:
            begin, end = self._intervals.popleft()
            self.elapsed_seconds -= cutoff - begin
            self._intervals.appendleft((cutoff, end))
        self.elapsed_seconds = max(0.0, self.elapsed_seconds)

        self._last_time = context.ts
        self._last_tick = monotonic_time
        self._last_qq = current_qq
        if current_qq:
            self._rule_name = rule.name
        if self.elapsed_seconds < self.settings.qq_threshold_seconds:
            self._notified = False
            return None
        if (self._notified or (rule is not None and rule.category == "blocked")
                or (self._last_notification is not None
                    and self._clock - self._last_notification < self.settings.qq_window_seconds)):
            return None

        self._notified = True
        self._last_notification = self._clock
        return Reminder(
            "distraction", self._rule_name, self.elapsed_seconds,
            f"最近 {self.settings.qq_window_seconds / 60:g} 分钟内，"
            f"QQ 已累计使用 {self.elapsed_seconds / 60:g} 分钟。\n"
            "可以暂时关闭 QQ，回到原本计划的事情。",
            kind="qq_density",
        )
