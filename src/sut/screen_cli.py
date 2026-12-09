from __future__ import annotations

import json
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import date
from functools import wraps
from pathlib import Path

import typer
import yaml

from sut.screen_config import ScreenConfig, load_config, write_default_config
from sut.daemon.pidfile import PidFile
from sut.daemon.runner import DaemonRunner
from sut.platform.windows_foreground import get_foreground_context
from sut.stats.app_usage import export_usage_json, usage_for_date
from sut.storage.sqlite_store import SQLiteStore, initialize_database
from sut.time_utils import format_duration

def _friendly_errors(command):
    @wraps(command)
    def wrapped(*args, **kwargs):
        try:
            return command(*args, **kwargs)
        except typer.Exit:
            raise
        except (OSError, ValueError, sqlite3.Error, yaml.YAMLError, RuntimeError,
                subprocess.SubprocessError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(1) from exc
    return wrapped


def _load(context: typer.Context, config: Path) -> ScreenConfig:
    return context.find_root().obj[0](config)


@_friendly_errors
def init(
    context: typer.Context,
    config: Path = typer.Option(Path("config.yaml"), "--config", help="Config file path."),
    force: bool = typer.Option(False, "--force", help="Overwrite config if it exists."),
) -> None:
    config_path = context.find_root().obj[1](config, force=force)
    cfg = _load(context, config_path)
    cfg.storage.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
    cfg.logging.log_dir.mkdir(parents=True, exist_ok=True)
    initialize_database(cfg.storage.sqlite_path)
    typer.echo(f"Config: {config_path}")
    typer.echo(f"Database: {cfg.storage.sqlite_path}")
    typer.echo(f"Logs: {cfg.logging.log_dir}")


@_friendly_errors
def run(
    context: typer.Context,
    config: Path = typer.Option(Path("config.yaml"), "--config", help="Config file path."),
) -> None:
    DaemonRunner(_load(context, config)).run()


@_friendly_errors
def gui(
    context: typer.Context,
    config: Path = typer.Option(Path("config.yaml"), "--config", help="Config file path."),
    minimized: bool = typer.Option(False, "--minimized", help="Start in the system tray."),
) -> None:
    try:
        import PySide6  # noqa: F401
    except ImportError:
        raise RuntimeError('Install the desktop dependencies: pip install -e ".[desktop]"') from None
    run_gui = context.find_root().obj[2]
    raise typer.Exit(run_gui(config, start_minimized=minimized))


@_friendly_errors
def status(
    context: typer.Context,
    config: Path = typer.Option(Path("config.yaml"), "--config", help="Config file path."),
) -> None:
    cfg = _load(context, config)
    typer.echo(f"Database: {cfg.storage.sqlite_path}")
    latest = None
    foreground = None
    if cfg.storage.sqlite_path.exists():
        with SQLiteStore(cfg.storage.sqlite_path, readonly=True) as store:
            latest = store.latest_event()
            foreground = store.latest_foreground()
    if latest is None:
        typer.echo("Latest event: none")
    else:
        typer.echo(f"Latest event: {latest['ts']}")
        typer.echo(f"Latest app: {(foreground['app'] if foreground else None) or 'Unknown'}")
    pid = PidFile(cfg.storage.sqlite_path.parent / "sut.pid").running_pid()
    typer.echo(f"Daemon: running (PID {pid})" if pid else "Daemon: not running")


@_friendly_errors
def today(
    context: typer.Context,
    config: Path = typer.Option(Path("config.yaml"), "--config", help="Config file path."),
) -> None:
    cfg = _load(context, config)
    with SQLiteStore(cfg.storage.sqlite_path, readonly=True) as store:
        usage = usage_for_date(store, date.today(), cfg.stats.max_segment_duration_minutes)
    typer.echo("Tracked today:")
    typer.echo("")
    if not usage:
        typer.echo("No foreground usage recorded yet.")
        return
    width = max(len(item.app) for item in usage)
    for item in usage:
        typer.echo(f"{item.app.ljust(width)} {format_duration(item.duration_seconds)}")
    typer.echo("")
    total = sum(item.duration_seconds for item in usage)
    typer.echo(f"Total tracked: {format_duration(total)}")


@_friendly_errors
def export(
    context: typer.Context,
    date_value: str = typer.Option(..., "--date", help="Date in YYYY-MM-DD format."),
    config: Path = typer.Option(Path("config.yaml"), "--config", help="Config file path."),
) -> None:
    try:
        parsed_date = date.fromisoformat(date_value)
        if parsed_date.isoformat() != date_value:
            raise ValueError("non-canonical date")
    except ValueError:
        typer.echo("--date must use YYYY-MM-DD", err=True)
        raise typer.Exit(2) from None
    cfg = _load(context, config)
    with SQLiteStore(cfg.storage.sqlite_path, readonly=True) as store:
        payload = export_usage_json(store, parsed_date, cfg.stats.max_segment_duration_minutes)
    typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))


def _startup_command(args: list[str], success_message: str) -> None:
    if platform.system() != "Windows":
        raise RuntimeError("Startup tasks require Windows")
    result = subprocess.run(args, capture_output=True, text=True, check=False, timeout=30)
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit code {result.returncode}"
        raise RuntimeError(f"Scheduled task command failed: {detail}")
    typer.echo(result.stdout.strip() or success_message)


@_friendly_errors
def install_startup(
    context: typer.Context,
    config: Path = typer.Option(Path("config.yaml"), "--config", help="Config file path."),
    desktop: bool = typer.Option(False, "--desktop", help="Start the graphical tool in the system tray."),
) -> None:
    cfg = _load(context, config)
    python = Path(sys.executable).resolve()
    if desktop and python.with_name("pythonw.exe").exists():
        python = python.with_name("pythonw.exe")
    module = context.find_root().obj[3]
    arguments = [str(python), "-m", module, "gui" if desktop else "run", "--config", str(config.resolve())]
    if desktop:
        arguments.append("--minimized")
    command = subprocess.list2cmdline(arguments)
    _startup_command([
        "schtasks", "/Create", "/TN", cfg.startup.task_name, "/SC", "ONLOGON",
        "/TR", command, "/F",
    ], f"Installed startup task: {cfg.startup.task_name}")


@_friendly_errors
def uninstall_startup(
    context: typer.Context,
    config: Path = typer.Option(Path("config.yaml"), "--config", help="Config file path."),
) -> None:
    cfg = _load(context, config)
    _startup_command(["schtasks", "/Delete", "/TN", cfg.startup.task_name, "/F"],
                     f"Removed startup task: {cfg.startup.task_name}")


@_friendly_errors
def doctor(
    context: typer.Context,
    config: Path = typer.Option(Path("config.yaml"), "--config", help="Config file path."),
) -> None:
    ok = sys.version_info >= (3, 11)
    typer.echo(f"Python: {sys.version.split()[0]} ({'ok' if ok else 'need 3.11+'})")
    is_windows = platform.system() == "Windows"
    typer.echo(f"Platform: {platform.system()} ({'ok' if is_windows else 'MVP-0 targets Windows'})")
    ok = ok and is_windows
    for module_name in ["psutil", "typer", "pydantic", "yaml", "win32gui", "win32process"]:
        try:
            __import__(module_name)
            typer.echo(f"Dependency {module_name}: ok")
        except ImportError:
            typer.echo(f"Dependency {module_name}: missing")
            ok = False

    cfg = _load(context, config)
    typer.echo(f"Config: ok ({config.resolve()})")
    try:
        with SQLiteStore(cfg.storage.sqlite_path) as store:
            store.can_open()
        typer.echo(f"Database: ok ({cfg.storage.sqlite_path})")
    except (OSError, sqlite3.Error, ValueError) as exc:
        typer.echo(f"Database: failed ({exc})")
        ok = False

    try:
        cfg.storage.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=cfg.storage.sqlite_path.parent) as probe:
            probe.write(b"ok")
            probe.flush()
        typer.echo("Data directory writable: ok")
    except OSError as exc:
        typer.echo(f"Data directory writable: failed ({exc})")
        ok = False

    try:
        foreground = get_foreground_context(
            cfg.watcher.include_executable_path, cfg.watcher.include_window_titles
        )
        error = (foreground.payload or {}).get("error")
        if error or not foreground.app or foreground.app == "Unknown" or foreground.confidence < 1:
            detail = error or f"{foreground.app or 'Unknown'}, confidence={foreground.confidence:g}"
            typer.echo(f"Foreground read: degraded ({detail})")
            ok = False
        else:
            typer.echo(f"Foreground read: ok ({foreground.app})")
    except Exception as exc:
        typer.echo(f"Foreground read: failed ({exc})")
        ok = False

    if is_windows:
        available = bool(shutil.which("schtasks"))
        typer.echo(f"schtasks: {'ok' if available else 'missing'}")
        ok = ok and available
    raise typer.Exit(0 if ok else 1)


def create_app(*, load=load_config, initialize=write_default_config, run_gui=None, module="sut.screen_cli"):
    if run_gui is None:
        from sut.screen_desktop import run_gui

    app = typer.Typer(help="Local screen usage tracker.")

    @app.callback()
    def configure(context: typer.Context):
        context.obj = (load, initialize, run_gui, module)

    app.command()(init)
    app.command()(run)
    app.command()(gui)
    app.command()(status)
    app.command()(today)
    app.command()(export)
    app.command('install-startup')(install_startup)
    app.command('uninstall-startup')(uninstall_startup)
    app.command()(doctor)
    return app


app = create_app()


if __name__ == "__main__":
    app()
