"""Endpoint validation, redirect policy and shared client errors."""
from __future__ import annotations

import urllib.request
from urllib.parse import urlsplit


class DeepSeekError(RuntimeError):
    """Deliberately generic: never includes response, request or credential text."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def deepseek_endpoint(base_url: str) -> str:
    try:
        parsed = urlsplit(base_url)
        valid = (
            parsed.scheme == "https" and parsed.hostname == "api.deepseek.com"
            and parsed.port in (None, 443) and parsed.username is None
            and parsed.password is None and not parsed.query and not parsed.fragment
            and parsed.path in ("", "/", "/v1", "/v1/")
            and "\\" not in base_url
        )
    except (ValueError, TypeError):
        valid = False
    if not valid:
        raise DeepSeekError("Only the official DeepSeek HTTPS endpoint is supported.")
    # Reconstruct the trusted origin, rather than forwarding arbitrary URL text.
    prefix = "/v1" if parsed.path.rstrip("/") == "/v1" else ""
    return "https://api.deepseek.com" + prefix + "/chat/completions"


def local_chat_endpoint(base_url: str) -> str:
    try:
        parsed = urlsplit(base_url)
        port = parsed.port
        host = {"localhost": "127.0.0.1", "127.0.0.1": "127.0.0.1", "::1": "[::1]"}.get(parsed.hostname)
        valid = (
            parsed.scheme == "http" and host is not None and port != 0 and parsed.username is None
            and parsed.password is None and not parsed.query and not parsed.fragment
            and parsed.path in ("", "/", "/v1", "/v1/") and "\\" not in base_url
        )
    except (ValueError, TypeError):
        valid = False
    if not valid:
        raise DeepSeekError("本机服务地址应使用回环地址，例如 http://127.0.0.1:11434/v1。")
    return f"http://{host}:{port or 80}/v1/chat/completions"
