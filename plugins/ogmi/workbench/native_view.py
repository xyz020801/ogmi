"""An explicit, local preview. Binding here does not send a prompt or reset a CLI conversation."""

from datetime import datetime
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QLabel,
    QPushButton,
)
from PySide6.QtGui import QFontMetrics
from .text import CN

STYLE = """
QDialog#exchange {background:#f6f7fc;}
QFrame#card {background:white; border:1px solid #e0e3f0; border-radius:14px;}
QTableWidget,QLineEdit {background:white; border:1px solid #dde1f2; border-radius:9px; padding:5px; selection-background-color:#ebe8ff; selection-color:#4939ac;}
QTableWidget::item {padding:3px 6px; border:0;}
QHeaderView::section {border:0; background:#f2f3fa; text-align:left; padding:7px; color:#606983;}
QPushButton {background:#fff; color:#5141b5; border:1px solid #dddff2; border-radius:8px; padding:7px 12px;}
QPushButton:hover {background:#eeebff;}
QPushButton:disabled {color:#9499b4; background:#f1f1f6;}
QPushButton[primary="true"] {background:#6250d5; color:white; border:1px solid #6250d5;}
QPushButton[primary="true"]:hover {background:#503ec1;}
QPushButton[primary="true"]:disabled {background:#e0ddf6; color:#777389; border-color:#e0ddf6;}
QPlainTextEdit {background:white; font-size:14px; padding:4px 1px; color:#222942;}
"""


def short_date(s):
    try:
        return datetime.fromisoformat(s).astimezone(CN).strftime("%m/%d %H:%M")
    except (TypeError, ValueError):
        return "时间未知"


def caption(text="", size=13, color="#626c87", bold=False):
    w = QLabel()
    w.setTextFormat(Qt.PlainText)
    w.setStyleSheet(f"font-size:{size}px;color:{color};font-weight:{600 if bold else 400};")
    w.setText(text)
    return w


def button(text, name, fn, primary=False):
    w = QPushButton(text)
    w.setObjectName(name)
    w.setAutoDefault(False)
    w.setDefault(False)
    w.setProperty("primary", primary)
    w.setCursor(Qt.PointingHandCursor)
    w.clicked.connect(fn)
    return w


def fit(label, text, width):
    label.setText(QFontMetrics(label.font()).elidedText(text, Qt.ElideRight, width))
    label.setToolTip(text)
