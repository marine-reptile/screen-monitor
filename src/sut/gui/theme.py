"""Minimal flat theme: neutral colors, thin borders, no decoration."""
from __future__ import annotations

STYLE = """
QWidget { font-family: 'Microsoft YaHei UI', 'Microsoft YaHei', 'Segoe UI', sans-serif; font-size: 14px; color: #1f2328; }
QMainWindow, QDialog, QMessageBox { background: #ffffff; }
QLabel#brand { font-size: 15px; font-weight: 600; color: #111418; }
QLabel#eyebrow { font-size: 12px; color: #6b7280; }
QLabel#pageTitle { font-size: 18px; font-weight: 600; color: #111418; }
QLabel#subtitle, QLabel#muted { color: #6b7280; }
QLabel#sectionTitle { font-size: 14px; font-weight: 600; color: #111418; }
QLabel#metricValue { font-size: 20px; font-weight: 600; color: #111418; }
QLabel#metricLabel { color: #6b7280; font-size: 12px; }
QLabel#statusPill { color: #374151; }
QFrame#card { background: #ffffff; border: 1px solid #e3e3e5; border-radius: 6px; }
QPushButton { background: #ffffff; border: 1px solid #d5d7db; border-radius: 4px; padding: 6px 12px; min-height: 18px; }
QPushButton:hover { background: #f5f6f7; }
QPushButton:pressed { background: #eceef0; }
QPushButton:disabled { color: #9ca3af; background: #f5f5f6; }
QPushButton[primary="true"] { background: #2b2f36; color: #ffffff; border-color: #2b2f36; }
QPushButton[primary="true"]:hover { background: #3a3f47; border-color: #3a3f47; }
QPushButton[danger="true"] { color: #b42318; }
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDateEdit, QTimeEdit, QDateTimeEdit { background: #ffffff; border: 1px solid #d5d7db; border-radius: 4px; padding: 6px; min-height: 18px; selection-background-color: #dfe3e8; }
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDateEdit:focus, QTimeEdit:focus, QDateTimeEdit:focus { border-color: #8b929c; }
QLineEdit:read-only { background: #f5f5f6; color: #6b7280; }
QCheckBox { spacing: 7px; padding: 3px 0; }
QCheckBox::indicator { width: 15px; height: 15px; }
QTableWidget, QListWidget#reportList, QTextBrowser { background: #ffffff; border: 1px solid #e3e3e5; border-radius: 4px; gridline-color: #f0f0f1; selection-background-color: #eceef1; selection-color: #111418; outline: none; }
QHeaderView::section { background: #fafafa; border: 0; border-bottom: 1px solid #e3e3e5; padding: 8px; color: #6b7280; font-weight: 600; }
QTableWidget::item { padding: 6px; }
QListWidget#reportList::item { padding: 10px 8px; border-bottom: 1px solid #f0f0f1; }
QScrollArea, QStackedWidget, QWidget#settingsContent { border: none; background: transparent; }
QScrollBar:vertical { width: 10px; background: transparent; margin: 0; }
QScrollBar::handle:vertical { background: #cfd2d6; border-radius: 5px; min-height: 24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QStatusBar { background: #fafafa; color: #6b7280; border-top: 1px solid #e3e3e5; }
QToolTip { background: #2b2f36; color: #ffffff; border: 0; padding: 4px; }
QMenu { background: #ffffff; border: 1px solid #e3e3e5; padding: 4px; }
QMenu::item { padding: 6px 18px; border-radius: 3px; }
QMenu::item:selected { background: #f0f1f3; }
QTabWidget::pane { border: 0; }
QTabBar::tab { padding: 8px 12px; background: transparent; color: #6b7280; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { color: #111418; border-bottom: 2px solid #2b2f36; }
"""
