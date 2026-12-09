"""Pure display formatting for the Chinese desktop UI; no Qt dependency.

Separate from time_utils.format_duration: that function formats compact English
CLI output. Keeping both contracts explicit avoids silently changing either UI.
"""


def format_duration(seconds: float | int) -> str:
    value = max(0, int(seconds))
    hours, remainder = divmod(value, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours} 小时 {minutes:02d} 分"
    if minutes:
        return f"{minutes} 分 {secs:02d} 秒"
    return f"{secs} 秒"
