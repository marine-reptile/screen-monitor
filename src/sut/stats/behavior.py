"""Local behavior inference. No network, model calls or raw screenshots."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, time, timedelta, timezone
import re

from sut.models import ForegroundContext
from sut.rules import match_rule

DEV, STUDY, SEARCH = "编程开发", "学习研究", "信息检索"
GAME, MEDIA, WRITE = "游戏娱乐", "影音娱乐", "内容创作"
SOCIAL, DAILY, UNKNOWN = "社交沟通", "日常事务", "未知行为"
BROWSERS = {"chrome", "msedge", "firefox", "brave", "vivaldi", "opera"}
EDITORS = {"code", "cursor", "pycharm64", "devenv", "idea64", "codex", "antigravity", "windsurf"}
SHELLS = {"cmd", "powershell", "pwsh", "windowsterminal", "wezterm-gui", "git-bash"}
MESSENGERS = {"qq", "qqnt", "wechat", "weixin", "telegram", "discord", "slack", "teams", "ms-teams"}
PLAYERS = {"vlc", "potplayer64", "mpv", "cloudmusic", "spotify", "qqmusic", "bilibili"}
READERS = {"acrord32", "acrobat", "sumatrapdf", "zotero", "calibre", "ebook-viewer"}

# The only screen text that may leave the in-memory OCR stage is this vocabulary.
TERMS = {
    GAME: "游戏攻略 游戏实况 游戏视频 通关 攻略 配装 英雄联盟 原神 鸣潮 我的世界 Minecraft Steam Dota Valorant",
    DEV: "Python TypeScript JavaScript GitHub GitLab PySide6 pytest SQL OpenRouter React Rust Docker 编程 源码 接口文档 调试 代码",
    STUDY: "论文 课程 网课 讲义 教程 线性代数 高等数学 微积分 概率论 数学 物理 算法 arXiv Abstract References",
    WRITE: "写作 小说创作 大纲 剪辑 分镜 文稿 绘画 Photoshop 剪映",
    SEARCH: "搜索结果 百科 维基百科 新闻 Wikipedia",
    MEDIA: "电视剧 电影 番剧 音乐 播放列表 直播 短视频",
    DAILY: "购物 订单 快递",
}
SITES = {
    DEV: ("github.com", "gitlab.com", "stackoverflow.com", "python.org", "npmjs.com", "developer.mozilla.org", "openrouter.ai"),
    STUDY: ("arxiv.org", "coursera.org", "icourse163.org", "edx.org", "scholar.google.com", "cnki.net"),
    GAME: ("steampowered.com", "steamcommunity.com", "gamersky.com", "3dmgame.com"),
    SEARCH: ("google.com", "bing.com", "baidu.com", "wikipedia.org", "zhihu.com"),
    MEDIA: ("bilibili.com", "youtube.com", "netflix.com", "douyin.com", "youku.com", "iqiyi.com"),
    DAILY: ("taobao.com", "jd.com", "tmall.com"),
}
SUFFIX = re.compile(r"\s+[-–—|]\s+(?:Google Chrome|Microsoft Edge|Mozilla Firefox|Brave|Opera|Visual Studio Code|Cursor)(?:\s.*)?$", re.I)


def process_name(process, app=""):
    return (process or app or "").casefold().removesuffix(".exe")


VOCABULARY = {word: kind for kind, terms in TERMS.items() for word in terms.split()}
MATCHERS = {word: re.compile(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", re.I)
            for word in VOCABULARY if word.isascii()}
STANDARD_BEHAVIORS = frozenset(TERMS) | {SOCIAL, UNKNOWN}


def keywords(text):
    compact = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text[:32000]).casefold()
    return tuple(word for word in VOCABULARY
                 if (MATCHERS[word].search(compact) if word.isascii() else word in compact))[:12]


def _infer(proc, title, page, words):
    if proc in MESSENGERS:
        return SOCIAL
    if proc in EDITORS:
        return DEV
    host = page.partition("/")[0].casefold()
    site = next((kind for kind, domains in SITES.items()
                 if any(host == domain or host.endswith("." + domain) for domain in domains)), None)
    if proc in {"steam", "league of legends", "genshinimpact", "dota2", "cs2", "minecraft.windows"}:
        return GAME
    if proc in {"winword", "powerpnt", "obsidian", "typora", "photoshop", "jianyingpro", "blender"}:
        return WRITE
    if proc in {"explorer", "systemsettings", "control", "taskmgr"}:
        return DAILY
    for hints in (keywords(title) if title else (), words):
        for term in hints:
            if term in VOCABULARY:
                return VOCABULARY[term]
        if site and site != MEDIA:
            break
    if site:
        return site
    if proc in PLAYERS or re.search("哔哩哔哩|bilibili|youtube|爱奇艺|优酷|抖音", title, re.I):
        return MEDIA
    if proc in READERS or title.lower().endswith(".pdf"):
        return STUDY
    if re.search("百度搜索|Google 搜索|Google Search|必应搜索|知乎", title, re.I):
        return SEARCH
    return UNKNOWN


def identify(interval, rules):
    proc = process_name(interval.process_name, interval.app)
    raw = interval.window_title or ""
    title = SUFFIX.sub("", " ".join(raw.split())).strip(" ●*")
    page = getattr(interval, "page", "")
    words = getattr(interval, "keywords", ())
    context = ForegroundContext(ts=interval.start, app=interval.app, process_name=interval.process_name,
                                window_title=raw)
    rule = match_rule(context, rules)
    kind = (rule and rule.behavior) or _infer(proc, title, page, words)
    project = ""
    if proc in EDITORS and " - " in title:
        project = title.rsplit(" - ", 1)[1].strip()
        if "\\" in project or "/" in project:
            project = re.split(r"[\\/]", project)[-1]
    topic = (rule and rule.topic) or project or title or page or " · ".join(words[:3])
    if not topic:
        topic = "浏览器页面未知" if proc in BROWSERS else re.split(r"[\\/]", interval.app)[-1]
    return kind, " ".join(topic.split())[:100], proc, bool(project or (rule and rule.topic))


def analyze(intervals, window, rules):
    """Deduplicate time, preserve unknowns and gaps, then join related adjacent work."""
    start, end = (dt.astimezone(timezone.utc) for dt in (window.start, window.end))
    cursor = start
    rows = []
    daily = {}
    for item in sorted(intervals, key=lambda x: (x.start, x.end)):
        left, right = max(cursor, item.start.astimezone(timezone.utc)), min(end, item.end.astimezone(timezone.utc))
        if right <= left:
            continue
        kind, topic, proc, anchor = identify(item, rules)
        app = re.split(r"[\\/]", item.app)[-1][:80]
        seconds = (right - left).total_seconds()
        row = dict(start=left, end=right, seconds=seconds, behavior=kind, topic=topic, app=app,
                   proc=proc, anchor=anchor, page=getattr(item, "page", ""))
        rows.append(row)
        cursor = right

    blocks = []
    totals, topics, pages = Counter(), Counter(), Counter()
    switches = 0
    for i, row in enumerate(rows):
        previous = blocks[-1] if blocks and blocks[-1]["end"] == row["start"] else None
        kind, topic = row["behavior"], row["topic"]
        # A terminal sandwiched between development activities may belong to that task.
        if (previous and previous["behavior"] == DEV and kind == UNKNOWN and row["proc"] in SHELLS
                and row["seconds"] <= 600 and i+1 < len(rows) and rows[i+1]["start"] == row["end"]
                and rows[i+1]["behavior"] == DEV and not row["anchor"]):
            kind, topic = DEV, previous["topic"]
        linked = previous and previous["behavior"] == kind and (
            previous["topic"] == topic or
            (kind == DEV and (previous["anchor"] or row["anchor"]) and not
             (previous["anchor"] and row["anchor"] and previous["topic"] != topic))
        )
        if not linked:
            if previous and previous["behavior"] != kind:
                switches += 1
            blocks.append(dict(start=row["start"], behavior=kind, topic=topic,
                               anchor=row["anchor"], apps=[], details=[], seconds=0.0))
        block = blocks[-1]
        if row["anchor"]:
            block.update(anchor=True, topic=topic)
        block["end"] = row["end"]
        block["seconds"] += row["seconds"]
        if row["app"] not in block["apps"]:
            block["apps"].append(row["app"])
        for detail in (row["topic"], row["page"]):
            if detail and detail not in block["details"] and len(block["details"]) < 6:
                block["details"].append(detail)
        if row["page"]:
            pages[(row["page"], row["topic"])] += row["seconds"]
        totals[kind] += row["seconds"]
    for block in blocks:
        topics[(block["behavior"], block["topic"])] += block["seconds"]
        left, right = block["start"], block["end"]
        day = left.astimezone(window.start.tzinfo).date()
        while left < right:
            tomorrow = day + timedelta(days=1)
            boundary = datetime.combine(tomorrow, time.min, window.start.tzinfo).astimezone(timezone.utc)
            cut = min(right, boundary)
            daily.setdefault(day.isoformat(), Counter())[block["behavior"]] += (cut - left).total_seconds()
            left, day = cut, tomorrow
    return dict(blocks=blocks, totals=dict(totals.most_common()), topics=topics, pages=pages,
                switches=switches, days=daily)
