"""Offline rich-text display, independent of theme assets and other UI widgets."""
from PySide6.QtCore import QSize, QUrl
from PySide6.QtGui import QFont, QTextDocument
from PySide6.QtWidgets import QTextBrowser


class OfflineDocument(QTextDocument):
    """Markdown is text only: never resolve file, data, HTTP or other resources."""

    def loadResource(self, resource_type: int, name: QUrl):  # noqa: N802 (Qt API)
        return None


class ReportBrowser(QTextBrowser):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDocument(OfflineDocument(self))
        self.setOpenExternalLinks(False)
        self.setOpenLinks(False)
        self.setReadOnly(True)
        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(17)
        font.setWeight(QFont.Weight.Medium)
        self.document().setDefaultFont(font)
        self.document().setDefaultStyleSheet(
            "body {color:#24334b; font-size:17px; font-weight:500;} h1 {color:#1c4381;} "
            "h2 {color:#315b91;} p {line-height:1.6;} "
            "th,td {padding:8px; border:1px solid #e4eaf3;}"
        )
        self.anchorClicked.connect(lambda _url: None)

    def loadResource(self, resource_type: int, name: QUrl):  # noqa: N802
        return None

    def sizeHint(self):  # noqa: N802
        return QSize(580, 420)
