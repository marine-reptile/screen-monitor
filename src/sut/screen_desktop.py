"""Standalone desktop entry point for screen monitoring."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def run_gui(config_path: Path, start_minimized: bool = False) -> int:
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication, QMainWindow, QMenu, QMessageBox, QSystemTrayIcon

    from sut.daemon.pidfile import AlreadyRunningError, PidFile
    from sut.gui.screen_monitor import ScreenMonitorPanel
    from sut.gui.theme import STYLE
    from sut.gui.widgets import make_icon
    from sut.screen_config import load_config, write_default_config
    from sut.screen_service import ScreenService

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("ScreenMonitor")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setQuitOnLastWindowClosed(False)
    lock = None
    service = None
    tray = None
    try:
        config_path = write_default_config(config_path)
        config = load_config(config_path)
        # Share the workstation's lock when the user explicitly selects the same data directory.
        lock = PidFile(config.storage.sqlite_path.parent / "sut-desktop.pid")
        lock.acquire()
        service = ScreenService(config_path)

        class Window(QMainWindow):
            def closeEvent(self, event):  # noqa: N802
                if tray is not None and tray.isVisible() and service.config.desktop.minimize_to_tray:
                    self.hide()
                    event.ignore()
                else:
                    event.accept()
                    app.quit()

        window = Window()
        window.setWindowTitle("屏幕监控")
        window.setWindowIcon(make_icon())
        window.setStyleSheet(STYLE)
        window.resize(1080, 760)
        panel = ScreenMonitorPanel(service, window.statusBar().showMessage)
        window.setCentralWidget(panel)

        def refresh():
            panel.apply_snapshot(service.snapshot())
            for event in service.drain_events():
                panel.handle_event(event)

        if QSystemTrayIcon.isSystemTrayAvailable():
            tray = QSystemTrayIcon(window.windowIcon(), window)
            tray.setToolTip("屏幕监控")
            menu = QMenu(window)
            menu.addAction("打开屏幕监控", window.showNormal)
            menu.addAction("退出", app.quit)
            tray.setContextMenu(menu)
            tray.show()

        timer = QTimer(window)
        timer.timeout.connect(refresh)
        panel.refresh_requested.connect(refresh)
        service.start()
        refresh()
        timer.start(2000)
        if tray is None or not (start_minimized or config.desktop.start_minimized):
            window.show()
        return app.exec()
    except AlreadyRunningError:
        QMessageBox.information(None, "屏幕监控", "此数据目录已有采集窗口在运行。")
        return 1
    except Exception as exc:
        QMessageBox.critical(None, "无法启动屏幕监控", str(exc))
        return 1
    finally:
        if tray is not None:
            tray.hide()
        if service is not None:
            service.stop()
        if lock is not None:
            lock.release()


def main() -> int:
    parser = argparse.ArgumentParser(description="屏幕监控")
    parser.add_argument("--config", type=Path, default=Path("config.yaml"))
    parser.add_argument("--minimized", action="store_true")
    args = parser.parse_args()
    return run_gui(args.config, start_minimized=args.minimized)


if __name__ == "__main__":
    raise SystemExit(main())
