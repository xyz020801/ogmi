"""Project decisions and both attributed sources. Reading or filtering never starts a model."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QHBoxLayout,
    QTabWidget,
    QWidget,
    QPlainTextEdit,
    QFrame,
    QAbstractItemView,
)
from . import links
from .decisions import STATUS
from .native_view import STYLE, caption, button, short_date
from .team_view import browser, section, PANE
from .text import one


def copy_reference(text):
    from PySide6.QtWidgets import QApplication

    QApplication.clipboard().setText(text)


class DecisionDialog(QDialog):
    def __init__(self, parent, catalog, query="", focus=None):
        super().__init__(parent)
        self.setWindowTitle("OGMi · 项目决定")
        self.setObjectName("exchange")
        self.setStyleSheet(
            STYLE
            + PANE
            + """
        QListWidget{background:white;border:1px solid #dfe2ef;border-radius:10px;outline:none;padding:4px}
        QListWidget::item{margin:2px;padding:10px;border-radius:7px;color:#39415c}
        QListWidget::item:selected{background:#ebe9ff;color:#4b37a6}
        QPlainTextEdit{border:1px solid #dddff2;border-radius:7px}
        """
        )
        self.catalog = catalog
        self.record = None
        self.resize(925, 630)
        self.confirm = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 19, 20, 16)
        layout.setSpacing(10)
        h = QHBoxLayout()
        h.addWidget(caption("项目决定", 20, "#202845", True))
        self.tag = caption("", 13, "#0e776a", True)
        h.addWidget(self.tag)
        h.addStretch()
        h.addWidget(button("刷新", "refreshDecisions", lambda: self.update_list()))
        layout.addLayout(h)
        content = QHBoxLayout()
        content.setSpacing(14)
        layout.addLayout(content, 1)
        side = QVBoxLayout()
        self.search = QLineEdit(query)
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("搜索方案、取舍或窗口")
        self.search.setFixedWidth(250)
        self.search.setObjectName("decisionSearch")
        side.addWidget(self.search)
        self.items = QListWidget()
        self.items.setFixedWidth(250)
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.items.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.items.setWordWrap(True)
        side.addWidget(self.items, 1)
        content.addLayout(side)
        panel = QVBoxLayout()
        content.addLayout(panel, 1)
        self.tabs = QTabWidget()
        self.main = browser()
        self.tabs.addTab(self.main, "决定与依据")
        both = QWidget()
        row = QHBoxLayout(both)
        row.setContentsMargins(0, 0, 0, 0)
        self.astra = browser()
        self.neon = browser()
        for label, w, color in (("Astra 原稿", self.astra, "#0c7167"), ("Neon 原稿", self.neon, "#5c48b4")):
            box = QVBoxLayout()
            box.addWidget(caption(label, 14, color, True))
            box.addWidget(w, 1)
            row.addLayout(box, 1)
        self.tabs.addTab(both, "双方原话")
        panel.addWidget(self.tabs, 1)
        self.form = QFrame()
        edit = QVBoxLayout(self.form)
        edit.setContentsMargins(0, 0, 0, 0)
        self.chosen = QLineEdit()
        self.chosen.setMaxLength(2000)
        self.chosen.setPlaceholderText("新决定。暂时没有结论可留空，标为待重议")
        self.reason = QPlainTextEdit()
        self.reason.setFixedHeight(65)
        self.reason.setPlaceholderText("什么条件变了？原决定和当时的依据会保留。")
        edit.addWidget(self.chosen)
        edit.addWidget(self.reason)
        controls = QHBoxLayout()
        controls.addStretch()
        controls.addWidget(button("取消", "cancelChange", lambda: self.edit(False)))
        self.save = button("记录变化", "saveChange", self.replace, True)
        controls.addWidget(self.save)
        edit.addLayout(controls)
        panel.addWidget(self.form)
        bar = QHBoxLayout()
        self.jump = button("原 Codex 窗口", "decisionJump", self.goto)
        self.quote = button("预览引用", "quoteDecision", self.show_quote)
        self.cancel_quote = button("取消", "cancelQuote", self.hide_quote)
        self.copy_quote = button("复制这条决定", "copyQuote", self.share, True)
        self.preview = browser()
        panel.addWidget(self.preview, 1)
        self.approve = button("采纳方案", "acceptPlan", self.accept_plan, True)
        self.change = button("条件变了", "reconsider", lambda: self.edit(True))
        bar.addWidget(self.jump)
        for b in (self.quote, self.cancel_quote, self.copy_quote):
            bar.addWidget(b)
        bar.addStretch()
        bar.addWidget(self.change)
        bar.addWidget(self.approve)
        panel.addLayout(bar)
        self.note = caption()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.search.textChanged.connect(lambda *_: self.update_list())
        self.items.currentRowChanged.connect(self.select)
        self.update_list(focus)

    def edit(self, enabled):
        self.quote.setVisible(not enabled)
        self.confirm = False
        self.approve.setText("采纳方案")
        self.form.setVisible(enabled)
        self.change.setVisible(not enabled)
        self.approve.setVisible(not enabled and not (self.record or {}).get("events"))
        self.search.setEnabled(not enabled)
        self.items.setEnabled(not enabled)
        if enabled:
            self.reason.setFocus()
        else:
            self.reason.clear()
            self.chosen.clear()

    def update_list(self, focus=None):
        selected = -1
        self.items.blockSignals(True)
        self.items.clear()
        error = ""
        try:
            rows = self.catalog.search(self.search.text(), limit=100)
            for i, r in enumerate(rows):
                title = r["current"] or r["topic"]
                item = QListWidgetItem(
                    short_date(r["updated"]) + "    " + r["status"] + "\n" + one(title, 35)
                )
                item.setToolTip(r["topic"])
                item.setData(Qt.UserRole, r["run"])
                self.items.addItem(item)
                if i == 0 or r["run"] == focus:
                    selected = i
        except (RuntimeError, ValueError, OSError) as exc:
            error = str(exc)
        self.items.setCurrentRow(selected)
        self.items.blockSignals(False)
        self.select(selected)
        if error:
            self.note.setText(error)

    def select(self, i):
        self.record = None
        self.hide_quote()
        self.quote.setEnabled(False)
        self.edit(False)
        self.tabs.setCurrentIndex(0)
        self.tag.clear()
        self.main.clear()
        self.astra.clear()
        self.neon.clear()
        for w in (self.jump, self.approve, self.change):
            w.setEnabled(False)
        self.note.setText("仅本项目已定稿的协作。无项目私聊、收起或已失效的来源不参与跨窗检索。")
        if i < 0:
            self.main.setPlainText(
                "没有匹配的协作方案。回到 Codex 让两边各想一次并定稿，记录会自动出现在这里。"
            )
            return
        try:
            self.record = self.catalog.detail(self.items.item(i).data(Qt.UserRole))
        except (RuntimeError, ValueError, OSError) as exc:
            self.note.setText(str(exc))
            return
        r = self.record
        self.tag.setText(one(r["project_title"], 36))
        for w in (self.jump, self.approve, self.change):
            w.setEnabled(True)
        self.approve.setVisible(not r["events"])
        self.quote.setEnabled(r["status"] in (STATUS["accept"], STATUS["replace"]))
        self.astra.setPlainText(r["astra"])
        self.neon.setPlainText(r["neon"])
        html = section(
            r["status"] + "    ·    " + short_date(r["updated"]), r["current"] or "原方向待重议，尚未改定。"
        )
        html += section("当前依据", r["why"])
        if r["events"]:
            html += section(
                "决定变更",
                [
                    "  ·  ".join(
                        filter(None, [short_date(e["at"]), STATUS[e["kind"]], e.get("decision"), e["why"]])
                    )
                    for e in reversed(r["events"])
                ],
            )
            if r["status"] != "用户已采纳":
                html += section("最初的建议与依据", r["original"]["decision"] + "\n" + r["original"]["why"])
        html += section("当时未采用与原因", r["alternatives"]) + section(
            "当时的分歧与待确认事项", r["pending"]
        )
        html += section(
            "来源",
            r["source"]
            + "    ·    "
            + short_date(r["created"])
            + "    ·    "
            + r["thread"][:8]
            + "\n"
            + r["brief"],
        )
        self.main.setHtml(html)

    def reference_text(self):
        data = self.catalog.quote(self.record["run"], self.record["revision"])
        marker = data["source"]
        return (
            data["decision"]
            + "\n\n来源    codex://threads/"
            + marker["thread"]
            + "\nOGMi    "
            + marker["run"]
            + "    ·    "
            + marker["revision"][:12]
        )

    def hide_quote(self):
        self.preview.clear()
        for b in (self.preview, self.cancel_quote, self.copy_quote):
            b.hide()
        for b in (self.quote, self.change, self.jump, self.tabs):
            b.show()
        self.note.setText("仅复制已确认的决定与出处。")

    def show_quote(self):
        try:
            self.preview.setPlainText(self.reference_text())
        except (OSError, RuntimeError, ValueError) as e:
            self.update_list()
            self.note.setText(str(e))
            return
        for b in (self.preview, self.cancel_quote, self.copy_quote):
            b.show()
        for b in (self.quote, self.change, self.jump, self.tabs):
            b.hide()
        self.note.setText("只会复制上面的文字。未带入原稿、讨论历史或其他记录。")

    def share(self):
        try:
            text = self.reference_text()
            if text.replace("\r\n", "\n") != self.preview.toPlainText():
                raise RuntimeError("预览已变化，请重新核对。")
            copy_reference(text)
        except (OSError, RuntimeError, ValueError) as e:
            self.update_list()
            self.note.setText(str(e))
            return
        self.hide_quote()
        self.note.setText("已复制这条用户决定和出处。")

    def goto(self):
        if not self.record:
            return
        try:
            row = self.catalog.detail(self.record["run"])
        except (OSError, ValueError, RuntimeError) as exc:
            self.update_list()
            self.note.setText(str(exc))
            return
        if not links.jump(row["thread"]):
            self.note.setText("Codex 暂未接收打开请求。请按标题定位。")

    def apply_change(self, kind, value):
        if not self.record:
            return
        run = self.record["run"]
        try:
            self.catalog.change(run, self.record["revision"], kind, value)
        except (RuntimeError, ValueError, OSError) as exc:
            self.note.setText(str(exc))
            return
        self.update_list(run)
        self.note.setText("已记录。历史原稿及当时的理由仍可回查。")

    def accept_plan(self):
        if not self.confirm:
            self.confirm = True
            self.approve.setText("确认采纳")
            self.note.setText("再次点击将记录为你本人采纳，未决事项仍会保留。")
            return
        self.apply_change("accept", "在 OGMi 项目决定中确认采纳")

    def replace(self):
        text = self.chosen.text().strip()
        why = self.reason.toPlainText().strip()
        if not why:
            self.note.setText("请填写这次重议的原因。")
            return
        if text:
            self.apply_change("replace", dict(decision=text, why=why))
        else:
            self.apply_change("reopen", why)
