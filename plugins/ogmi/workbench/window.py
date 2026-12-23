"""Opt-in project memory, private review launcher and optional local answer generation."""

import ctypes
import os
import sqlite3
import threading
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSystemTrayIcon,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from . import __version__, community, links
from .decisions import Decisions
from .local import LocalModel
from .store import Store
from .text import one

STYLE = """
QWidget {color:#282b48; font:14px "Microsoft YaHei UI";background:#f6f7fc;}
QFrame#paper,QListWidget,QLineEdit,QTextBrowser {background:white;border:1px solid #e0e2f0;border-radius:12px;}
QFrame#paper QLabel {background:transparent;}
QListWidget {padding:6px; outline:none;}
QListWidget::item {padding:13px 9px; border-radius:7px;}
QListWidget::item:selected {background:#eeebff;color:#5142af;}
QLineEdit,QTextBrowser {padding:9px;selection-background-color:#7164de;}
QPushButton {padding:9px 13px;border-radius:8px;background:white;border:1px solid #dcdfee;font-weight:500;}
QPushButton:hover {background:#eeedff;}
QPushButton#primary {background:#5c50ca;color:white;border-color:#5c50ca;}
QPushButton#primary:hover {background:#473cab;}
QPushButton:disabled {color:#959db0;background:#eeeff5;border-color:#e7e8ef;}
QCheckBox {spacing:6px;color:#606387;}
QMenu::item {padding:8px 16px;} QMenu::item:selected{background:#eeebff;}
"""


def label(text, size=13, color="#686d89", bold=False):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    w.setStyleSheet(
        f"font-size:{size}px;color:{color};font-weight:{650 if bold else 400};background:transparent"
    )
    w.setWordWrap(True)
    return w


def button(text, fn, primary=False):
    w = QPushButton(text)
    w.setCursor(Qt.PointingHandCursor)
    if primary:
        w.setObjectName("primary")
    w.clicked.connect(fn)
    return w


class Desk(QWidget):
    answered = Signal(str, str)

    def __init__(self, home, *, system=False):
        super().__init__()
        self.home = Path(home)
        self.s = Store(self.home)
        self.hotkey = False
        self.tray = None
        self.model = None
        self.busy = False
        from bubble import portrait

        self.setWindowTitle("OGMi Community")
        self.setWindowIcon(QIcon(portrait("gpt", "moe", "avatar", 128)))
        self.setStyleSheet(STYLE)
        self.resize(930, 630)
        self.setMinimumSize(835, 550)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 21, 24, 20)
        layout.setSpacing(15)
        bar = QHBoxLayout()
        logo = QLabel()
        logo.setAccessibleName("GPT 龙娘")
        logo.setPixmap(portrait("gpt", "moe", "avatar", 44))
        bar.addWidget(logo)
        bar.addWidget(label("OGMi", 25, "#5046b8", True))
        bar.addWidget(label("Community   /   " + __version__))
        bar.addStretch()
        bar.addWidget(button("刷新", lambda: self.reload()))
        bar.addWidget(button("关联当前 Codex 窗口", self.attach, True))
        layout.addLayout(bar)
        content = QHBoxLayout()
        content.setSpacing(18)
        layout.addLayout(content, 1)
        left = QVBoxLayout()
        left.addWidget(label("已关联窗口", 15, "#292d4b", True))
        self.list = QListWidget()
        self.list.setFixedWidth(260)
        self.list.currentRowChanged.connect(self.select)
        self.list.itemDoubleClicked.connect(self.launch)
        left.addWidget(self.list)
        self.remove = button("移出列表，保留本地历史", self.forget)
        left.addWidget(self.remove)
        content.addLayout(left)
        right = QVBoxLayout()
        right.setSpacing(11)
        content.addLayout(right, 1)
        card = QFrame()
        card.setObjectName("paper")
        block = QVBoxLayout(card)
        block.setContentsMargins(20, 18, 20, 18)
        block.setSpacing(12)
        self.heading = label("", 20, "#28284b", True)
        block.addWidget(self.heading)
        self.details = label("")
        block.addWidget(self.details)
        row = QHBoxLayout()
        self.open = button("打开 Gemini 气泡", self.launch, True)
        self.open.setIcon(QIcon(portrait("gemini", "moe", "avatar", 28)))
        self.open.setIconSize(QSize(28, 28))
        self.team = button("协作进度", self.progress)
        self.memory = button("项目决定", self.decisions)
        for w in (self.open, self.team, self.memory):
            row.addWidget(w)
        row.addStretch()
        block.addLayout(row)
        right.addWidget(card)
        right.addWidget(label("查找项目决定", 16, "#292d4b", True))
        row = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setPlaceholderText("按关键词查找，留空查看近期决定")
        self.input.returnPressed.connect(self.lookup)
        row.addWidget(self.input)
        self.search = button("查找", self.lookup)
        row.addWidget(self.search)
        right.addLayout(row)
        self.all = QCheckBox("包含其他已关联项目的决定")
        self.all.toggled.connect(self.lookup)
        right.addWidget(self.all)
        self.output = QTextBrowser()
        self.output.setOpenExternalLinks(False)
        right.addWidget(self.output, 1)
        row = QHBoxLayout()
        self.local = button("选择本地模型…", self.configure)
        self.answer = button("用本地模型回答", self.summarize)
        row.addWidget(self.local)
        row.addWidget(self.answer)
        row.addStretch()
        right.addLayout(row)
        self.foot = label("只保留主动关联的窗口。未启用活动记录、自动识屏或云端摘要。", 12, "#187463")
        layout.addWidget(self.foot)
        self.answered.connect(self.finish)
        self.reload()
        if system and os.name == "nt" and QApplication.platformName() != "offscreen":
            self.hotkey = bool(
                ctypes.windll.user32.RegisterHotKey(
                    ctypes.c_void_p(int(self.winId())), 0x6742, 0x4003, ord("G")
                )
            )
            if not self.hotkey:
                self.foot.setText(
                    "Ctrl + Alt + G 已被占用。请通过上方按钮或 Codex 插件打开，不会接管已有热键。"
                )
            if QSystemTrayIcon.isSystemTrayAvailable():
                self.tray = QSystemTrayIcon(self.windowIcon(), self)
                menu = QMenu(self)
                menu.addAction("打开工作台", self.route)
                menu.addAction("当前窗口的气泡", self.attach)
                menu.addAction("退出 OGMi Community", QApplication.quit)
                self.tray.setContextMenu(menu)
                self.tray.activated.connect(
                    lambda r: self.route() if r == QSystemTrayIcon.Trigger else None
                )
                self.tray.show()

    def active(self):
        item = self.list.currentItem()
        return item.data(Qt.UserRole) if item else None

    def reload(self, focus=""):
        target = focus or (self.active() or {}).get("external")
        self.list.blockSignals(True)
        self.list.clear()
        selected = -1 if focus else 0
        for n, r in enumerate(community.windows(self.home)):
            it = QListWidgetItem(one(r["label"], 22) + "\n" + one(r["title"], 26))
            it.setData(Qt.UserRole, dict(r))
            self.list.addItem(it)
            if r["external"] == target:
                selected = n
        self.list.setCurrentRow(selected)
        self.list.blockSignals(False)
        self.select()

    def select(self):
        r = self.active()
        for w in (self.open, self.search, self.remove, self.team, self.memory, self.input, self.all):
            w.setEnabled(bool(r))
        self.answer.setEnabled(bool(r and self.model and not self.busy))
        self.heading.setText(one(r["label"], 40) if r else "在 Codex 中听听第二意见")
        self.details.setText(
            one(r["title"], 60)
            if r
            else "在当前 Codex 对话里按 Ctrl + Alt + G，或用右上角的按钮。关联只记录窗口和项目，不会发送问题。"
        )
        self.lookup()

    def attach(self):
        target = community.current(self.home)
        if not target:
            self.route()
            self.foot.setText("未能核实当前窗口。在目标 Codex 窗口里说“用 OGMi Community 打开气泡”。")
            return
        self.reload(target[0])
        if not self.active() or self.active()["external"] != target[0]:
            self.foot.setText("目标窗口已不可用，请重新选择。")
            return
        self.launch()

    def launch(self, *args):
        r = self.active()
        if r:
            try:
                links.launch("window", folder=r["folder"], thread=r["external"])
            except (OSError, ValueError):
                self.foot.setText("该项目目录不可用，请从 Codex 重新关联。")

    def progress(self):
        from bridge import Bridge
        from .team_view import TeamDialog

        r = self.active()
        if r:
            try:
                TeamDialog(self, Bridge(r["folder"], r["external"], home=self.home)).exec()
            except (ValueError, OSError, RuntimeError):
                self.foot.setText("无法打开协作记录，请从原窗口重新打开。")

    def decisions(self):
        from .decision_view import DecisionDialog

        r = self.active()
        if r:
            DecisionDialog(self, Decisions(self.home, r["project"]), self.input.text().strip()).exec()

    def lookup(self, *args):
        r = self.active()
        self.records = []
        if not r:
            self.output.setPlainText(
                "你的工作台从空白开始。\n\n1   关联一个项目窗口。\n\n2   在气泡里直接提问，或选择盲审并预览材料。\n\n3   想让两边一起讨论时，在 Codex 里说“用 OGMi，你俩各自想一遍，再互相评审”。"
            )
            return
        projects = {r["project"]}
        if self.all.isChecked():
            projects.update(x["project"] for x in community.windows(self.home))
        try:
            for pid in projects:
                self.records.extend(Decisions(self.home, pid).search(self.input.text().strip()))
        except (RuntimeError, sqlite3.Error):
            self.records = []
            self.output.setPlainText("当前记录忙，请稍后刷新。")
            return
        self.records.sort(key=lambda d: d["updated"], reverse=True)
        body = "\n\n".join(
            f"{x['project_title']}  ·  {x['status']}\n{x['topic']}\n{x['current']}\n{x['why']}"
            for x in self.records[:20]
        )
        self.output.setPlainText(
            body or "没有找到决定。完成一次双模型互评并由 Codex 定稿后，即可在这里查找。"
        )

    def forget(self):
        r = self.active()
        if r:
            self.s.write("UPDATE sessions SET present=0 WHERE external=?", (r["external"],))
            self.reload()

    def configure(self):
        if self.model:
            self.model.close()
            self.model = None
            self.local.setText("选择本地模型…")
            self.select()
            return
        exe, _ = QFileDialog.getOpenFileName(
            self, "选取你信任的 llama-server.exe", "", "llama.cpp (llama-server.exe)"
        )
        if not exe:
            return
        f, _ = QFileDialog.getOpenFileName(self, "选择本机 GGUF 文件", "", "GGUF (*.gguf)")
        if not f:
            return
        model = LocalModel(exe, f)
        if not model.available:
            self.foot.setText("请选择本机的 llama-server.exe 和 GGUF 模型。")
            return
        self.model = model
        self.local.setText("停用本次模型")
        self.select()

    def context_key(self):
        from .native import identifier

        return identifier(
            (self.active() or {}).get("external"),
            self.input.text(),
            self.all.isChecked(),
            [(x["run"], x["revision"]) for x in self.records],
        )

    def summarize(self):
        if not self.active() or not self.model or self.busy:
            return
        self.lookup()
        if not self.records:
            return
        question = self.input.text().strip() or "请总结这些决定的依据和分歧"
        prompt = (
            question[:400]
            + "\n"
            + "\n".join(f"{x['topic']}\n{x['current']}\n{x['why']}" for x in self.records[:5])
        )
        model = self.model
        key = self.context_key()
        self.busy = True
        self.answer.setEnabled(False)
        self.local.setEnabled(False)
        self.foot.setText("本机 CPU 推理中，只处理当前搜索前五条决定摘要。")

        def work():
            try:
                value = model.ask(prompt)
            except (ValueError, OSError, RuntimeError):
                value = "本机模型不可用，保留检索结果。未改用云端。"
            self.answered.emit(key, value)

        threading.Thread(target=work, daemon=True).start()

    def finish(self, key, text):
        self.busy = False
        self.local.setEnabled(True)
        self.answer.setEnabled(bool(self.active() and self.model))
        self.foot.setText("本机请求结束。退出工作台或卸载模型可释放资源。")
        if self.active() and self.context_key() == key:
            self.output.setPlainText(text + "\n\n" + self.output.toPlainText())

    def nativeEvent(self, kind, message):
        if getattr(self, "hotkey", False):
            from ctypes.wintypes import MSG

            msg = MSG.from_address(int(message))
            if msg.message == 0x312 and msg.wParam == 0x6742:
                QTimer.singleShot(0, self.attach)
                return True, 0
        return super().nativeEvent(kind, message)

    def route(self, quick=False, focus=""):
        self.reload(focus)
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        if self.tray:
            self.hide()
            event.ignore()
        else:
            super().closeEvent(event)

    def shutdown(self):
        if self.hotkey:
            ctypes.windll.user32.UnregisterHotKey(ctypes.c_void_p(int(self.winId())), 0x6742)
            self.hotkey = False
        if self.tray:
            self.tray.hide()
        if self.model:
            self.model.close()
