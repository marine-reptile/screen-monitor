"""Shared desktop widgets and a deliberately offline Markdown renderer."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout

# Compatibility re-exports; new code should import the lightweight owner.
from .display_labels import CATEGORY_LABELS, FIELD_LABELS

from .theme import STYLE
from .offline_browser import OfflineDocument, ReportBrowser



from .formatting import format_duration


def make_icon(size: int = 64) -> QIcon:
    """Plain monochrome icon; no artwork assets are loaded."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#2b2f36"))
    painter.drawRoundedRect(2, 2, size - 4, size - 4, size // 5, size // 5)
    painter.end()
    return QIcon(pixmap)


class MetricCard(QFrame):
    def __init__(self, label: str, value: str = "—", detail: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        title = QLabel(label)
        title.setObjectName("metricLabel")
        self.value = QLabel(value)
        self.value.setObjectName("metricValue")
        self.value.setWordWrap(True)
        self.detail = QLabel(detail)
        self.detail.setObjectName("muted")
        self.detail.setWordWrap(True)
        for widget in (title, self.value, self.detail):
            widget.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(widget)
        self.setMinimumHeight(116)
