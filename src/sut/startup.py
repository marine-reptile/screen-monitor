"""Opt-in desktop launch at Windows sign-in, scoped to the current user."""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_VALUE_NAME = "ScreenUsageTrackerDesktop"


def _desktop_command(config_path: Path, module: str) -> str:
    """Quote argv with Windows rules; no shell interpretation is involved."""
    executable = Path(sys.executable).resolve()
    arguments = [str(executable)]
    if not getattr(sys, "frozen", False):
        windowless = executable.with_name("pythonw.exe")
        if windowless.is_file():
            arguments[0] = str(windowless)
        arguments.extend(["-m", module])
    arguments.extend(["--config", str(Path(config_path).resolve()), "--minimized"])
    return subprocess.list2cmdline(arguments)


def desktop_startup_enabled(config_path: Path, *, module="sut.desktop_entry") -> bool:
    """Return whether this executable/configuration owns the sign-in entry."""
    import winreg

    expected = _desktop_command(config_path, module)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_READ) as key:
            value, value_type = winreg.QueryValueEx(key, _VALUE_NAME)
    except FileNotFoundError:
        return False
    return value_type == winreg.REG_SZ and value == expected


def set_desktop_startup(config_path: Path, enabled: bool, *, module="sut.desktop_entry") -> None:
    """Enable sign-in launch, or remove only the entry owned by this instance.

    Registration is an explicit setting change. Merely importing or checking
    this module never creates a registry key or value.
    """
    import winreg

    command = _desktop_command(config_path, module)
    if enabled:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, _VALUE_NAME, 0, winreg.REG_SZ, command)
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0,
                            winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
            value, value_type = winreg.QueryValueEx(key, _VALUE_NAME)
            if value_type == winreg.REG_SZ and value == command:
                winreg.DeleteValue(key, _VALUE_NAME)
    except FileNotFoundError:
        # Missing entries are already disabled. Never remove another config.
        return
