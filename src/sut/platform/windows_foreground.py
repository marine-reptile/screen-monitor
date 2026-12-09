from __future__ import annotations

from pathlib import Path

import psutil

from sut.models import ForegroundContext
from sut.time_utils import now_local


APP_NAME_MAP = {
    "msedge.exe": "Microsoft Edge",
    "code.exe": "Visual Studio Code",
    "typora.exe": "Typora",
    "qq.exe": "QQ",
    "qqnt.exe": "QQ",
    "explorer.exe": "File Explorer",
    "windowsterminal.exe": "Windows Terminal",
    "cmd.exe": "Command Prompt",
    "powershell.exe": "PowerShell",
    "pwsh.exe": "PowerShell",
    "python.exe": "Python",
    "pythonw.exe": "Python",
}


def derive_app_name(process_name: str | None, executable_path: str | None = None) -> str:
    if not process_name:
        return "Unknown"
    mapped = APP_NAME_MAP.get(process_name.lower())
    if mapped:
        return mapped
    stem = Path(process_name).stem
    return stem or "Unknown"


def desktop_idle_milliseconds(*, measure_input: bool = True) -> int | None:
    import pywintypes
    import win32api
    import win32service
    import win32ts

    try:
        state = win32ts.WTSQuerySessionInformation(
            win32ts.WTS_CURRENT_SERVER_HANDLE, win32ts.WTS_CURRENT_SESSION, win32ts.WTSConnectState
        )
        if state != win32ts.WTSActive:
            return None
        # DESKTOP_READOBJECTS is enough to query the input desktop's name.
        desktop = win32service.OpenInputDesktop(0, False, 0x0001)
        try:
            name = win32service.GetUserObjectInformation(desktop, win32service.UOI_NAME)
        finally:
            desktop.CloseDesktop()
        if name.casefold() != "default":
            return None
        if not measure_input:
            return 0
        last_input = win32api.GetLastInputInfo()
        return (win32api.GetTickCount() - last_input) & 0xFFFFFFFF
    except pywintypes.error:
        # The input desktop may be inaccessible while locked or disconnected.
        return None


def is_active_desktop(idle_timeout_seconds: int) -> bool:
    idle_ms = desktop_idle_milliseconds(measure_input=bool(idle_timeout_seconds))
    return idle_ms is not None and (not idle_timeout_seconds or idle_ms < idle_timeout_seconds * 1000)


def get_foreground_context(
    include_executable_path: bool = False, include_window_titles: bool = False
) -> ForegroundContext:
    try:
        import win32gui
        import win32process
    except ImportError:
        return ForegroundContext(
            ts=now_local(),
            hwnd=None,
            pid=None,
            process_name=None,
            executable_path=None,
            window_title=None,
            app="Unknown",
            confidence=0.0,
            payload={"error": "pywin32 is not available"},
        )

    ts = now_local()
    try:
        hwnd = win32gui.GetForegroundWindow()
    except Exception as exc:
        return ForegroundContext(
            ts=ts, app="Unknown", confidence=0.0,
            payload={"error": f"GetForegroundWindow failed: {exc}"},
        )
    if not hwnd:
        return ForegroundContext(
            ts=ts,
            hwnd=None,
            pid=None,
            process_name=None,
            executable_path=None,
            window_title=None,
            app="Unknown",
            confidence=0.2,
        )

    title = _safe_get_window_text(win32gui, hwnd) if include_window_titles else None
    pid = _safe_get_pid(win32process, hwnd)
    process_name = None
    executable_path = None

    if pid is not None:
        try:
            proc = psutil.Process(pid)
            process_name = proc.name()
            if include_executable_path:
                executable_path = proc.exe()
        except (psutil.Error, OSError, RuntimeError):
            pass

    return ForegroundContext(
        ts=ts,
        hwnd=str(hwnd),
        pid=pid,
        process_name=process_name,
        executable_path=executable_path,
        window_title=title,
        app=derive_app_name(process_name, executable_path),
        confidence=1.0 if process_name else 0.5,
    )


def _safe_get_window_text(win32gui_module, hwnd: int) -> str | None:
    try:
        title = win32gui_module.GetWindowText(hwnd)
    except Exception:
        return None
    return title if title != "" else None


def _safe_get_pid(win32process_module, hwnd: int) -> int | None:
    try:
        _, pid = win32process_module.GetWindowThreadProcessId(hwnd)
    except Exception:
        return None
    return pid or None
