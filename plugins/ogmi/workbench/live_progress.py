"""Transient, verifiable CLI activity shared by manual and Codex-initiated turns."""

from html import escape
from . import consult, materials
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


class Line(QLabel):
    """A long filename must not widen a bubble or turn into a rich-text link."""

    def __init__(self, name):
        super().__init__()
        self.setObjectName(name)
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.full = ""

    def show_text(self, text):
        if self.full != text:
            self.full = text
            self.setAccessibleName(text)
            self.setToolTip(f"<p>{escape(text)}</p>" if text else "")
            self.fit()

    def fit(self):
        self.setText(self.fontMetrics().elidedText(self.full, Qt.ElideMiddle, max(1, self.width())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


class LiveProgress(QFrame):
    """The clock measures time since a CLI event, never simulated model progress."""

    def __init__(self):
        super().__init__()
        self.setObjectName("cliProgress")
        self.setStyleSheet("""
            QFrame#cliProgress { background:#f0effc; border-radius:11px; }
            QLabel { color:#626681; font-size:11px; }
            QLabel#cliAction { color:#46389c; font-size:13px; font-weight:600; }
            QPushButton { color:#5847b3; font-size:12px; padding:2px 4px; }
            QPushButton:hover { background:#e2defb; }
        """)
        box = QVBoxLayout(self)
        box.setContentsMargins(11, 6, 8, 7)
        box.setSpacing(2)
        head = QHBoxLayout()
        head.setSpacing(5)
        box.addLayout(head)
        self.action = Line("cliAction")
        head.addWidget(self.action, 1)
        self.toggle = QPushButton("最近动态")
        self.toggle.setObjectName("cliHistory")
        self.toggle.setCursor(Qt.PointingHandCursor)
        self.toggle.setCheckable(True)
        self.toggle.setToolTip(
            "查看材料准备、读取、分析和失败状态等最近 5 条公开动态。\n时间为提问后经过的分和秒。"
        )
        head.addWidget(self.toggle)
        self.timing = Line("cliTiming")
        box.addWidget(self.timing)
        self.volumes = Line("cliVolumes")
        self.quiet = None
        box.addWidget(self.volumes)
        self.log = QScrollArea()
        self.log.setWidgetResizable(True)
        self.log.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.log.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        body = QWidget()
        history = QVBoxLayout(body)
        history.setContentsMargins(0, 2, 4, 0)
        history.setSpacing(3)
        self.lines = [Line("cliEntry") for _ in range(5)]
        for line in self.lines:
            history.addWidget(line)
        self.log.setWidget(body)
        body.setAutoFillBackground(False)
        box.addWidget(self.log)
        self.toggle.toggled.connect(self._expand)
        self._expand(False)
        self.hide()

    def _expand(self, expanded):
        self.toggle.setText("收起动态" if expanded else "最近动态")
        self.log.setVisible(expanded)

    def clear(self):
        self.hide()
        self.toggle.setChecked(False)
        for line in [self.action, self.timing, self.volumes, *self.lines]:
            line.show_text("")

    def display(self, metrics, now, started, mode, fallback, *, local=False):
        activity = metrics.get("_activity") or {}
        items = activity.get("items") or []
        elapsed = max(0, int(now - started))
        gap = max(0, int(now - activity.get("last", started)))
        limit = int(metrics.get("limit") or (consult.DEEP_LIMIT if mode == "deep" else 180))
        interval = f"{limit // 60} 分钟" if limit % 60 == 0 else f"{limit} 秒"
        quiet = gap >= 30
        phase = metrics.get("dispatch_state")
        current = items[-1][1] if items else fallback
        if quiet and items:
            current = "上次动态 · " + current
        if phase == "failed":
            current = "请求失败 · 请查看错误提示"
        elif phase == "completed":
            current = "回复已完成"
        elif phase == "sending":
            current = "发送中 · 尚未收到 CLI 回执"
        elif phase == "waiting":
            if not items or current == "CLI 已就绪":
                current = "等待回复"
            elif current != "正在生成正文" and not metrics.get("stage") and not quiet:
                current = "等待回复 · " + current
        elif not items and "等待" in fallback:
            current = "尚未发起 · 正在准备本轮请求"
        stage = metrics.get("stage")
        if stage and stage not in current:
            current = stage + " · " + current
        self.action.show_text(current)
        age = f"已 {gap} 秒无新事件" if quiet else (f"{gap} 秒前更新" if gap else "刚刚更新")
        if not items and not quiet:
            age = "尚无 CLI 动态"
        if quiet != self.quiet:
            self.quiet = quiet
            self.timing.setStyleSheet("color:#a45314; font-weight:600" if quiet else "")
        reminder = "  ·  可停止" if local and elapsed >= consult.REMIND and mode == "deep" else ""
        self.timing.show_text(f"已等 {elapsed} 秒  ·  {age}  ·  CLI 上限 {interval}" + reminder)
        hint = "没有新事件时，无法判断 Gemini 是否卡住。计时包含本地准备时间。"
        if reminder:
            hint += "点停止可保留已经收到的正文，不会自动重发。"
        self.timing.setToolTip(hint)
        volumes = materials.progress(metrics) if local else ""
        if counts := metrics.get("live_evidence"):
            volumes = (
                f"已提供 {counts['provided']} 份 · 读取有据 {counts['read']} · 缺失 {counts['missing']}"
            )
            if counts["image_done"]:
                volumes += f" · 原图工具完成 {counts['image_done']}"
        self.volumes.setVisible(bool(volumes))
        self.volumes.show_text(volumes)
        self.volumes.setToolTip("文件读取和卷末回执都不能证明逐字理解。")
        self.toggle.setVisible(bool(items))
        if not items:
            self.toggle.setChecked(False)
        for i, line in enumerate(self.lines):
            line.setVisible(i < len(items))
            if i < len(items):
                when, text = items[-1 - i]
                line.show_text(f"{when // 60:02}:{when % 60:02}    {text}")
        # Keep the editor and Stop reachable with every optional toolbar shown.
        room = max(35, self.window().height() - 475)
        self.log.setFixedHeight(min(room, len(items) * (self.lines[0].sizeHint().height() + 3) + 3))
        self.show()
