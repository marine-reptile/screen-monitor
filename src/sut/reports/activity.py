"""Human-readable local reports and bounded, separately projected AI inputs."""
from __future__ import annotations
from datetime import time, timedelta

from sut.stats.behavior import UNKNOWN, GAME, MEDIA, DEV, STUDY, WRITE, STANDARD_BEHAVIORS


def range_name(start, end):
    if start.time() == end.time() == time.min:
        if start.weekday() == 0 and end.date() == start.date() + timedelta(days=7):
            return "周报"
        if start.day == 1 and end.date() == (start.date() + timedelta(days=32)).replace(day=1):
            return "月报"
    return "自定义区间报告"


def escape(text):
    text = " ".join(text.split())
    for char in "\\|[]`*_":
        text = text.replace(char, "\\" + char)
    return text.replace("<", "&lt;").replace(">", "&gt;")


def duration(seconds):
    if seconds >= 3600:
        return f"{int(seconds // 3600)} 小时 {int(seconds % 3600 // 60)} 分钟"
    if 0 < seconds < 60:
        return f"{seconds:.0f} 秒"
    return f"{round(seconds / 60, 1):g} 分钟"


def overview(window, activity):
    totals, blocks = activity["totals"], activity["blocks"]
    total = sum(totals.values())
    if not total:
        return []
    def clock(value):
        return value.astimezone(window.start.tzinfo).strftime("%m-%d %H:%M")
    def period(block):
        return f"{clock(block['start'])} – {clock(block['end'])}"

    unknown = totals.get(UNKNOWN, 0)
    lines = [f"**有效记录 {duration(total)}** · 可归类 {(total-unknown)/total:.0%} · 行为切换 {activity['switches']} 次", ""]
    known = [b for b in blocks if b["behavior"] != UNKNOWN]
    if known:
        longest = max(known, key=lambda b: b["seconds"])
        lines.extend([f"持续最久的是 **{escape(longest['behavior'])} · {escape(longest['topic'])}**，"
                      f"{period(longest)}，共 {duration(longest['seconds'])}。", ""])
    if unknown:
        lines.extend([f"有 {duration(unknown)}缺少明确线索。可检查窗口标题、浏览器页面的采集设置，或补充分类规则。", ""])
    lines.extend(["## 行为分布", "", "| 行为 | 时长 | 占比 |", "| --- | ---: | ---: |"])
    for kind, seconds in totals.items():
        lines.append(f"| {escape(kind)} | {duration(seconds)} | {seconds/total:.1%} |")
    lines.extend(["", "## 具体主题", ""])
    for kind in totals:
        pairs = [(topic, secs) for (behavior, topic), secs in activity["topics"].most_common() if kind == behavior]
        lines.append(f"**{escape(kind)}**")
        lines.append("")
        for topic, seconds in pairs[:8]:
            lines.append(f"- {escape(topic)} · {duration(seconds)}")
        if len(pairs) > 8:
            lines.append(f"- 其他 {len(pairs)-8} 个主题 · {duration(sum(sec for _, sec in pairs[8:]))}")
        lines.append("")
    if activity["pages"]:
        lines.extend(["## 浏览页面（按时长，最多 20 项）", "", "| 网站与路径 | 页面主题 | 时长 |", "| --- | --- | ---: |"])
        for (page, topic), seconds in activity["pages"].most_common(20):
            lines.append(f"| {escape(page)} | {escape(topic)} | {duration(seconds)} |")
        lines.append("")
    if window.kind == "custom" and len(activity["days"]) > 1:
        lines.extend(["## 每日趋势", "", "| 日期 | 记录 | 主要行为 | 游戏及影音 | 未知 |", "| --- | ---: | --- | ---: | ---: |"])
        for date, values in activity["days"].items():
            main, seconds = values.most_common(1)[0]
            lines.append(f"| {date} | {duration(sum(values.values()))} | {escape(main)} · {duration(seconds)} "
                         f"| {duration(values[GAME]+values[MEDIA])} | {duration(values[UNKNOWN])} |")
        lines.append("")
    lines.extend(["## 主要活动片段", "",
                  "展示时长最长的 15 段，按时间排列。相邻开发工具与文档可能归入同一项目，空档不合并。", ""])
    top = sorted(blocks, key=lambda b: -b["seconds"])[:15]
    for block in sorted(top, key=lambda b: b["start"]):
        lines.append(f"- {period(block)} · **{escape(block['behavior'])} / {escape(block['topic'])}** · {duration(block['seconds'])}")
        details = [d for d in block["details"] if d != block["topic"]]
        lines.append("  - " + " → ".join(escape(a) for a in block["apps"][:6]) +
                     (" · " + "、".join(escape(d) for d in details[:3]) if details else ""))
    changes = [(a, b) for a, b in zip(blocks, blocks[1:]) if a["end"] == b["start"]
               and a["behavior"] in (DEV, STUDY, WRITE) and b["behavior"] in (MEDIA, GAME)]
    if changes:
        lines.extend(["", f"从开发、学习或创作直接切换到影音或游戏共 {len(changes)} 次。"
                      "这只描述切换顺序，不能判断是否有意休息。"])
    return [*lines, ""]


def spread(rows, limit):
    if len(rows) <= limit:
        return rows
    return [rows[i * (len(rows)-1) // (limit-1)] for i in range(limit)]


def ai_segments(activity):
    """Only standard category names and times. No local topics, page paths or OCR text."""
    return [{"start": b["start"].isoformat(), "end": b["end"].isoformat(),
             "behavior": b["behavior"] if b["behavior"] in STANDARD_BEHAVIORS else UNKNOWN,
             "duration_seconds": round(b["seconds"], 2)} for b in spread(activity["blocks"], 30)]
