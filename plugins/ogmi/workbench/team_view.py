"""Inspect or interrupt the work of the original Codex thread. Opening this panel never starts a model."""

from html import escape
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
    QTextBrowser,
    QTabWidget,
)
from . import visibility
from .native_view import STYLE, caption, button, short_date, fit
from .team import Team, STAGES

LEADER = dict(astra="Astra 整合", neon="Neon 整合", user="保留两种意见")
GUIDE = (
    "用 OGMi 双模型协作。你和 Neon 先独立交稿，再互相评审。最后由 Codex 定稿，写清取舍和仍有分歧的地方。"
)
PANE = """
QTextBrowser{background:white;border:1px solid #e0e3f1;border-radius:12px;padding:12px;color:#27314b;font-size:14px}
QComboBox{background:white;border:1px solid #dddff2;border-radius:7px;padding:6px 10px}
QTabWidget::pane{border:0;padding-top:6px}
QTabBar::tab{border:0;padding:9px 18px;color:#66718c}
QTabBar::tab:selected{background:#e9e6ff;color:#4c3ab4;border-radius:8px;font-weight:bold}
"""


def section(title, text):
    if not text:
        return ""
    if isinstance(text, list):
        text = "\n".join("•  " + x for x in text)
    return (
        '<p style="font-size:13px;color:#6250ba;margin:12px 0 4px 0"><b>' + escape(title) + "</b></p>"
        '<p style="line-height:142%;margin:0 0 10px 0">' + escape(text).replace("\n", "<br>") + "</p>"
    )


def browser():
    box = QTextBrowser()
    box.setOpenLinks(False)
    box.setOpenExternalLinks(False)
    return box


def cross_review(doc):
    """Show the original critiques only when both parties have submitted."""
    sides = (("astra", "Astra", "Neon"), ("neon", "Neon", "Astra"))
    count = sum(bool(doc.get(key + "_review_ready")) for key, _, _ in sides)
    title = f"双向评审 · {count}/2"
    if count < 2 or doc["stage"] == "reviewing":
        labels = []
        for key, reviewer, author in sides:
            if doc.get(key + "_review_ready"):
                labels.append(f"{reviewer} 已提交对 {author} 初稿的评审。")
            elif key == "neon" and doc["running"] == "review" and not doc["paused"]:
                labels.append(f"{reviewer} 正在评审 {author} 的初稿。")
            else:
                labels.append(f"{reviewer} 尚未提交对 {author} 初稿的评审。")
        if doc.get("review_draft") and doc.get("astra_review_ready"):
            return section(title, labels) + section("Neon 评审原文 · 格式待整理", doc["review_draft"])
        labels.append(
            "两份评审交齐后一起显示。可在「两份原稿」中对照初稿。"
            if doc["stage"] != "stopped"
            else "本轮结束时评审未交齐，已交内容仍封存。"
        )
        return section(title, "\n".join(labels))
    out = section(
        title,
        "双方已提交评审，等待 Codex 定稿。" if doc["stage"] == "revealed" else "双方的评审与保留意见如下。",
    )
    for key, reviewer, author in sides:
        review = doc.get(key + "_review")
        if review:
            source = " · 由 Codex 整理格式" if key == "neon" and doc.get("review_repaired") else ""
            out += section(f"{reviewer} 对 {author} 的评审" + source, review["assessment"])
            out += section(f"{reviewer} 提出的分歧", review["disagreements"] or "未提出分歧")
    if doc.get("review_repaired"):
        out += section("Neon 评审原文 · 整理前", doc.get("review_draft"))
    return out


def assessment(doc):
    labels = dict(pending="待验证", pass_="通过", blocked="阻塞", passed="当时放行")
    labels["pass"] = labels.pop("pass_")
    html = ""
    for n, review in reversed(list(enumerate(doc.get("audits", []), 1))):
        header = (
            ("首次验收" if n == 1 else "针对性复核")
            + "   ·   "
            + review["build"]
            + "   ·   "
            + review["revision"][:10]
        )
        result = labels.get(review["stage"], "待验证")
        if doc["running"] == "audit" and not review["lanes"]:
            result = "两路审查中"
        html += section(header, result)
        for tag, name in (("neon", "Neon · 需求与体验"), ("astra", "独立 Astra · 实现与回归")):
            lane = review["lanes"].get(tag)
            if not lane:
                continue
            notes = [lane["summary"]]
            for b in lane.get("blockers", []):
                notes += [
                    "触发　" + b["trigger"],
                    "影响　" + b["impact"],
                    "修复　" + b["fix"] + "　" + "、".join(b["proof"]),
                ]
            notes += ["待补　" + m for m in lane.get("missing", []) if m != lane["summary"]]
            notes += ["建议　" + m for m in lane.get("advice", [])]
            if lane.get("proof"):
                notes += ["依据　" + "、".join(lane["proof"])]
            html += section(name + "   ·   " + labels[lane["state"]], "\n".join(notes))
    if doc.get("manual"):
        html += section("已停止自动互评", "已达复核上限。主控继续处理未解决的问题。")
    if doc.get("build"):
        lines = []
        for t in doc.get("tests", []):
            lines.append(
                t["id"]
                + "   ·   验收项 "
                + "、".join(map(str, t["covers"]))
                + "   ·   "
                + labels[t["outcome"]]
                + f"   ·   退出码 {t['exit']}   ·   {t['seconds']} 秒"
            )
        html += section("本地验证 · " + doc["build"], lines or "等待本版本的验证记录。")
    return html


class TeamDialog(QDialog):
    def __init__(self, parent, b):
        super().__init__(parent)
        self.setWindowTitle("OGMi · 协作进度")
        self.setObjectName("exchange")
        self.setStyleSheet(STYLE + PANE)
        work = (parent.screen() if parent else self.screen()).availableGeometry()
        width = min(1040, max(806, work.width() // 2), work.width() - 44)
        if parent and parent.isVisible():
            here = parent.frameGeometry()
            space = max(here.left() - work.left(), work.right() - here.right()) - 40
            if space >= 690:
                width = min(space, width)
        self.resize(width, min(820, max(590, work.height() * 4 // 5), work.height() - 76))
        self.setSizeGripEnabled(True)
        self.team = Team(b)
        self.confirm = None
        self.shown = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(11)
        top = QHBoxLayout()
        top.addWidget(caption("协作进度", 20, "#202845", True))
        self.chip = caption("", 13, "#07766d", True)
        top.addWidget(self.chip)
        top.addStretch()
        self.decisions = button("项目决定", "teamDecisions", self.open_decisions)
        top.addWidget(self.decisions)
        self.history = QComboBox()
        self.history.setFixedWidth(min(312, max(220, width - 450)))
        self.history.activated.connect(self.refresh)
        top.addWidget(self.history)
        layout.addLayout(top)
        self.origin = caption()
        fit(
            self.origin,
            "Codex    " + b.label + "  /  " + (b.title or "当前对话") + "    ·    " + b.thread[:8],
            max(120, width - 66),
        )
        layout.addWidget(self.origin)
        self.meta = caption("", 13, "#343d62", True)
        self.meta.setWordWrap(True)
        layout.addWidget(self.meta)
        self.tabs = QTabWidget()
        self.main = browser()
        self.tabs.addTab(self.main, "进度和取舍")
        pair = QWidget()
        halves = QHBoxLayout(pair)
        halves.setContentsMargins(0, 0, 0, 0)
        self.sources = {}
        from bubble import portrait

        for key, text, actor, color in (
            ("astra", "Astra  ·  Codex", "gpt", "#0c7167"),
            ("neon", "Neon  ·  AGY CLI", "gemini", "#5c48b4"),
        ):
            col = QVBoxLayout()
            header = QHBoxLayout()
            pic = caption()
            pic.setPixmap(portrait(actor, "moe", "avatar", 32))
            header.addWidget(pic)
            header.addWidget(caption(text, 14, color, True), 1)
            col.addLayout(header)
            view = browser()
            self.sources[key] = view
            col.addWidget(view, 1)
            halves.addLayout(col, 1)
        self.tabs.addTab(pair, "两份原稿")
        layout.addWidget(self.tabs, 1)
        self.foot = caption()
        self.foot.setWordWrap(True)
        layout.addWidget(self.foot)
        actions = QHBoxLayout()
        self.copy = button("复制发起语", "copyTeam", self.hint)
        actions.addWidget(self.copy)
        visibility.follow(self, b.home, lambda values: self.copy.setVisible(values["team_copy"]))
        actions.addStretch()
        self.pause = button("暂停", "pauseTeam", self.toggle)
        self.stop = button("结束本轮", "stopTeam", self.finish)
        actions.addWidget(self.pause)
        actions.addWidget(self.stop)
        actions.addWidget(button("关闭", "closeTeam", self.reject, True))
        layout.addLayout(actions)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1600)
        self.refresh()

    def follow_run(self, run):
        """An explicit wake follows this window's current round, even from a history tab."""
        self.history.setCurrentIndex(0)
        self.refresh()
        if not self.shown or self.shown["run"] != run or self.history.currentData() != run:
            raise RuntimeError("本窗轮次已变化，未打开其他协作。")
        self.tabs.setCurrentIndex(0)
        self.main.verticalScrollBar().setValue(0)
        if self.isMinimized():
            self.showNormal()
        if self.isVisible():
            self.raise_()
            self.activateWindow()

    def open_decisions(self):
        from .decision_view import DecisionDialog
        from .decisions import Decisions

        try:
            catalog = Decisions.for_team(self.team)
            if not catalog.project:
                self.foot.setText("本窗为独立对话或已收起，不参与跨窗项目记忆。")
                return
            d = DecisionDialog(self, catalog, focus=(self.shown or {}).get("run"))
            try:
                if hasattr(self.parentWidget(), "_modal"):
                    self.parentWidget()._modal(d)
                else:
                    d.exec()
            finally:
                d.deleteLater()
            self.refresh()
        except (RuntimeError, ValueError, OSError) as e:
            self.foot.setText(str(e))

    def hint(self):
        QApplication.clipboard().setText(GUIDE)
        self.foot.setText("已复制一句发起语，不含项目内容。请在 Codex 原窗口补充需求。")

    def refresh(self):
        try:
            rows = self.team.history()
            selected = self.history.currentData() if self.history.currentIndex() > 0 else None
            if [r["run"] for r in rows] != [self.history.itemData(i) for i in range(self.history.count())]:
                self.history.clear()
                for r in rows:
                    label = short_date(r["created"]) + "   " + " ".join(r["brief"].split())
                    self.history.addItem(
                        self.history.fontMetrics().elidedText(
                            label, Qt.ElideRight, self.history.width() - 46
                        ),
                        r["run"],
                    )
                    self.history.setItemData(self.history.count() - 1, label[:260], Qt.ToolTipRole)
                self.history.setCurrentIndex(max(0, self.history.findData(selected)))
            self.history.setVisible(bool(rows))
            doc = self.team.state(self.history.currentData()) if rows else {}
            if doc == self.shown:
                return
            self.shown = doc
            self.confirm = None
            self.stop.setText("结束本轮")
            self.render(doc)
        except (RuntimeError, OSError, ValueError) as exc:
            self.shown = None
            self.render({})
            self.history.clear()
            self.foot.setText(str(exc))

    def render(self, doc):
        active = bool(
            doc and self.history.currentIndex() == 0 and doc["stage"] not in ("stopped", "passed")
        )
        self.pause.setVisible(active and doc["stage"] != "opinions")
        self.stop.setVisible(active)
        self.pause.setText("继续" if doc.get("paused") else "暂停")
        self.tabs.setTabVisible(1, bool(doc))
        for key, w in self.sources.items():
            w.setPlainText(
                doc.get(key) or ("已交稿，尚未互看。" if doc.get(key + "_ready") else "等待交稿。")
            )
        if not doc:
            self.chip.setText("从 Codex 开始")
            self.meta.setText("把需求说一次，让两个模型分别判断。")
            self.main.setHtml(
                section("在当前 Codex 窗口说", GUIDE)
                + section(
                    "你可以指定谁来收尾",
                    "默认由 Codex（Astra）定稿。也可以指定 Neon 整合，或说「先别互看」「分歧留给我」。",
                )
                + section("已有 Codex 结论？", "回到气泡选「先盲审再对照」，确认材料后再发送。")
            )
            self.foot.setText("此页只查看进度，打开时不会向模型发送消息。")
            return
        docstage = STAGES.get(doc["stage"], doc["stage"])
        mutual = doc.get("review_required") and doc["lead"] == "astra"
        working = {
            "audit": "双路审查中",
            "check": "正在验证",
            "merge": "正在定稿",
            "review": "Neon 正在评审",
        }.get(doc["running"])
        self.chip.setText("已暂停" if doc["paused"] else working or docstage)
        self.meta.setText(
            "   ·   ".join(
                [
                    "Astra " + ("已交稿" if doc["astra_ready"] else "待交稿"),
                    "Neon "
                    + (
                        "已交稿"
                        if doc["neon_ready"]
                        else ("思考中" if doc["running"] == "think" else "待交稿")
                    ),
                    "由 Codex 定稿" if mutual else LEADER[doc["lead"]],
                    "本窗私有" if doc["private"] else "本项目",
                ]
            )
        )
        out = section("需要处理", doc.get("error")) + assessment(doc)
        if doc.get("plan"):
            p = doc["plan"]
            from .decisions import STATUS

            if doc.get("events"):
                event = doc["events"][-1]
                out += section(
                    "最新决定 · " + STATUS[event["kind"]],
                    (event.get("decision", "") + "\n" + event["why"]).strip(),
                )
            if doc.get("repaired"):
                out += section("来源", "已由 Astra 整理 Neon 非结构化回稿，原回稿保留在本轮。")
            out += (
                section("最初的协作方案" if doc.get("events") else "协作方案 · AI 建议", p["decision"])
                + section("为什么这样选", p["why"])
                + section("未采用与原因", p["alternatives"])
            )
            out += section("待确认与分歧", p["pending"]) + section("如何验收", p["checks"])
        elif doc.get("draft"):
            out += section("未定稿的回复", doc["draft"])
        elif doc["stage"] == "opinions":
            out += section("由你决定", "两份观点已保留，可在「两份原稿」中并排查看。")
        elif not doc["opened"]:
            out += section(
                "分别起草",
                "双方独立交稿后再互相评审。两份评审交齐后，Codex 汇总取舍并保留分歧。"
                if mutual
                else "交齐后由 Codex 按你的要求发起互看。「先别互看」会保留两份封存稿。",
            )
        elif doc["running"] == "merge":
            out += section("正在整合", "Neon 已收到两份原稿，正在整理成一份方案。")
        if mutual and doc["opened"]:
            out += cross_review(doc)
        out += section("共同题面", doc["brief"])
        if doc.get("informed"):
            out += section("已有倾向", "题面包含判断，或有一方已看过相关意见。")
        for field, title in (("consultation", "Neon 初稿"), ("review_info", "Neon 评审")):
            if c := doc.get(field):
                out += section(
                    title + " · 模型记录" if mutual else "模型记录",
                    f"{c['model']}    ·    {c['seconds']} 秒    ·    CLI {c['cid'][:8]}",
                )
        self.main.setHtml(out)
        self.foot.setText(
            "已保留现有记录。继续后按需重新发起中断的请求。"
            if doc["paused"]
            else "暂停或结束会阻止本轮新结果写入。已发出的请求无法撤回。关闭此页不影响进度。"
        )

    def toggle(self):
        try:
            (self.team.resume if self.shown["paused"] else self.team.pause)(self.shown["run"])
            self.refresh()
        except RuntimeError as exc:
            self.foot.setText(str(exc))

    def finish(self):
        run = self.shown["run"]
        if self.confirm != run:
            self.confirm = run
            self.stop.setText("确认结束")
            self.foot.setText("再次点击结束本轮，保留已有记录。后续请求请用新题面发起。")
            return
        try:
            self.team.stop(run)
            self.refresh()
        except RuntimeError as exc:
            self.foot.setText(str(exc))
