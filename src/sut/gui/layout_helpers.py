"""Small, reusable Qt layout primitives; no service or persistence dependencies."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QVBoxLayout, QWidget


def label(text: str, name: str = "muted") -> QLabel:
    result = QLabel(text)
    result.setObjectName(name)
    result.setWordWrap(True)
    result.setTextFormat(Qt.TextFormat.PlainText)
    return result


def button(text: str, handler, primary: bool = False) -> QPushButton:
    result = QPushButton(text)
    result.setProperty("primary", primary)
    result.clicked.connect(handler)
    return result


def section(title: str, description: str) -> tuple[QWidget, QVBoxLayout]:
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(30, 26, 30, 24)
    layout.setSpacing(18)
    layout.addWidget(label(title, "pageTitle"))
    layout.addWidget(label(description, "subtitle"))
    return page, layout


def card_layout() -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(22, 20, 22, 20)
    layout.setSpacing(14)
    return card, layout
