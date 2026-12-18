"""Opt-in enrichment for one foreground window. No desktop-wide capture."""
from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import re
import subprocess
import threading
import time
from urllib.parse import urlsplit, unquote

from sut.stats.behavior import BROWSERS, EDITORS, MESSENGERS, READERS, keywords, process_name

PRIVATE = re.compile(
    r"密码|验证码|登录|登陆|付款|支付|网银|银行|钱包|结算|私密|隐私浏览|无痕|隐身|收件箱|聊天|独立对话|勿听雪|"
    r"password|sign[ -]?in|login|log[ -]?in|checkout|wallet|bank|paypal|alipay|payment|"
    r"incognito|inprivate|private browsing|bitwarden|1password|keepass|authenticat|"
    r"api[ _-]?key|access[ _-]?token|\.env\b|secret|credential|mail\.|chatgpt|claude\.ai|"
    r"chat\.|web\.whatsapp|web\.telegram|discord\.com|accounts\.", re.I,
)
EXCLUDED = MESSENGERS | {"keepass", "keepassxc", "1password", "bitwarden", "outlook", "thunderbird"}
URL = re.compile(r"https?://[^\s]+", re.I)


def clean_page(value):
    value = value.strip()
    if not value or any(c.isspace() for c in value) or "\\" in value:
        return ""
    try:
        url = urlsplit(value if "://" in value else "https://" + value)
        host = url.hostname or ""
        if (url.scheme not in ("https", "http") or url.username is not None or "." not in host
                or not re.fullmatch(r"[\w.-]+", host) or PRIVATE.search(unquote(value))):
            return ""
        parts = []
        for part in url.path.strip("/").split("/")[:3]:
            if not part or not re.fullmatch(r"[\w.-]{1,36}", part) or re.search(r"\d{7}|[a-zA-Z0-9_-]{24}", part):
                break
            parts.append(part)
        return "/".join([host, *parts])[:180]
    except ValueError:
        return ""


def clean_title(value):
    if not value or PRIVATE.search(value):
        return None
    value = URL.sub(lambda m: clean_page(m.group()), value)
    value = re.sub(r"\S+@\S+|\b\d{7,}\b|\b[A-Za-z0-9_-]{32,}\b", "…", value)
    return value[:300] or None


def _read_lines(pipe, answers):
    try:
        with pipe:
            for line in pipe:
                answers.put(line)
    finally:
        answers.put(None)


class WindowProbe:
    """Reuse one hidden helper. A hung app or unavailable API cannot stall the daemon."""
    process = None
    retry_at = 0

    def __call__(self, operation, hwnd):
        if time.monotonic() < self.retry_at:
            return ""
        try:
            starting = self.process is None
            if starting:
                script = Path(__file__).with_name("observe.ps1").read_text(encoding="utf-8")
                self.process = subprocess.Popen(
                    [str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
                     "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW, text=True, encoding="utf-8",
                )
                self.answers = queue.Queue()
                threading.Thread(target=_read_lines, args=(self.process.stdout, self.answers), daemon=True).start()
            self.process.stdin.write(f"{operation} {int(hwnd)}\n")
            self.process.stdin.flush()
            line = self.answers.get(timeout=5 if starting or operation == "ocr" else 1)
            if line is None:
                raise OSError("Local window helper exited")
            result = json.loads(line)
            return result if isinstance(result, str) else ""
        except (OSError, ValueError, queue.Empty):
            self.close()
            self.retry_at = time.monotonic() + 60
            return ""

    def close(self):
        process, self.process = self.process, None
        if process:
            process.kill()
            process.wait()
            process.stdin.close()


class ContentObserver:
    def __init__(self, config, probe=None, clock=time.monotonic):
        self.pages = config.watcher.include_browser_pages
        self.ocr = config.privacy.enable_ocr and config.privacy.enable_screenshot
        self.titles = config.watcher.include_window_titles
        self.probe = probe or WindowProbe()
        self.clock = clock
        self.last_ocr = -100
        self.reset()

    def reset(self):
        self.identity = None
        self.words = ()

    def close(self):
        self.probe.close()

    def enrich(self, context, still_current):
        proc = process_name(context.process_name)
        raw_title = context.window_title or ""
        context.window_title = clean_title(raw_title) if self.titles else None
        if proc in EXCLUDED or PRIVATE.search(raw_title):
            context.window_title = None
            self.reset()
            return context
        if not context.hwnd or not proc or not (self.pages or self.ocr):
            self.reset()
            return context
        if proc not in BROWSERS | EDITORS | READERS:
            self.reset()
            return context
        page = ""
        if self.pages and proc in BROWSERS and still_current():
            address = self.probe("address", context.hwnd)
            if PRIVATE.search(unquote(address)):
                context.window_title = None
                self.reset()
                return context
            page = clean_page(address)
        identity = (context.hwnd, context.pid, hash(raw_title), page)
        if identity != self.identity:
            self.reset()
            self.identity = identity
        eligible = proc in EDITORS | READERS or bool(page)
        if self.ocr and eligible and self.clock() - self.last_ocr >= 45 and still_current():
            self.last_ocr = self.clock()
            text = self.probe("ocr", context.hwnd)
            self.words = () if PRIVATE.search(text) else keywords(text)
        if not still_current():
            self.reset()
            return None
        if page or self.words:
            context.payload = {**(context.payload or {}), "page": page, "keywords": list(self.words)}
        return context
