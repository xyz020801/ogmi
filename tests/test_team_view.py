import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from test_team import TeamCase, BRIEF, PLAN
from PySide6.QtWidgets import QApplication, QTextBrowser, QPushButton
from PySide6.QtCore import QTimer, Qt
from bubble import Bubble


ASTRA = dict(assessment="Neon 的统一时钟可行。", disagreements=["首版是否保留软件对时"])
NEON = dict(assessment="Astra 需要增加断线测试。", disagreements=["两路延时是否可接受"])


class TeamView(TeamCase):
    def setUp(self):
        super().setUp()
        self.app = QApplication.instance() or QApplication([])
        self.w = Bubble(self.b)
        self.w.show()
        self.addCleanup(self.w.close)

    def test_first_use_does_not_launch_any_model_and_modal_is_above_bubble(self):
        btn = self.w.findChild(QPushButton, "teamButton")
        self.assertTrue(self.w.more.isVisible())
        self.assertTrue(btn.isHidden())
        self.w.more.click()
        self.assertTrue(btn and btn.isVisible())
        seen = []

        def close():
            d = self.app.activeModalWidget()
            if d:
                seen.append(
                    (
                        d.windowHandle().transientParent() == self.w.windowHandle(),
                        bool(d.windowFlags() & Qt.WindowStaysOnTopHint),
                        d.main.toPlainText(),
                    )
                )
                d.reject()

        QTimer.singleShot(80, close)
        btn.click()
        self.assertTrue(seen[0][0] and seen[0][1])
        self.assertIn("Codex", seen[0][2])
        self.assertIn("独立", seen[0][2])
        self.assertIn("互相评审", seen[0][2])
        self.assertIn("Codex 定稿", seen[0][2])
        self.assertIn("分歧", seen[0][2])
        self.assertFalse(self.requests)

    def test_only_show_opened_drafts_and_keep_scroll_context(self):
        from workbench.team_view import TeamDialog

        team, key = self.drafts()
        d = TeamDialog(self.w, self.b)
        d.show()
        self.addCleanup(d.close)

        def text():
            return "\n".join(e.toPlainText() for e in d.findChildren(QTextBrowser))

        self.assertNotIn("蓝色灯塔", text())
        self.assertNotIn("橙色信号", text())
        d.pause.click()
        self.assertTrue(team.state(key)["paused"])
        d.pause.click()
        self.assertFalse(team.state(key)["paused"])
        team.reveal(key)
        d.refresh()
        self.assertIn("橙色信号", text())
        self.assertIn("蓝色灯塔", text())
        self.assertIn("双向评审", d.main.toPlainText())
        self.assertIn("0/2", d.main.toPlainText())
        team.critique(key, ASTRA)
        d.refresh()
        self.assertIn("1/2", d.main.toPlainText())
        self.assertNotIn(ASTRA["assessment"], text())
        self.assertNotIn(ASTRA["disagreements"][0], text())
        self.reply = json.dumps(NEON, ensure_ascii=False)
        team.review(key)
        d.refresh()
        self.assertIn("2/2", d.main.toPlainText())
        for source in ("consultation", "review_info"):
            self.assertIn(team.state(key)[source]["cid"][:8], text())
        for review in (ASTRA, NEON):
            self.assertIn(review["assessment"], text())
            self.assertIn(review["disagreements"][0], text())
        team.merge(key, PLAN)
        d.refresh()
        self.assertIn("橙色信号", text())
        self.assertIn("蓝色灯塔", text())
        self.assertIn(PLAN["alternatives"][0], text())
        self.assertEqual(len(self.requests), 2)
        self.assertIn(PLAN["pending"][0], text())
        self.assertIn("Codex 定稿", d.meta.text())
        for review in (ASTRA, NEON):
            self.assertIn(review["assessment"], text())
            self.assertIn(review["disagreements"][0], text())
        d.stop.click()
        self.assertNotEqual(team.state()["stage"], "stopped")
        d.stop.click()
        self.assertEqual(team.state()["stage"], "stopped")

    def test_repaired_review_discloses_codex_edit_and_preserves_original_response(self):
        from workbench.team_view import TeamDialog

        team, key = self.drafts()
        team.reveal(key)
        self.reply = "Neon 的非结构化评审原文"
        with self.assertRaises(RuntimeError):
            team.review(key)
        d = TeamDialog(self.w, self.b)
        self.addCleanup(d.close)
        self.assertNotIn(self.reply, d.main.toPlainText())
        team.critique(key, ASTRA)
        d.refresh()
        self.assertIn(self.reply, d.main.toPlainText())
        team.repair_review(key, NEON)
        d.refresh()
        self.assertIn("Codex 整理", d.main.toPlainText())
        self.assertIn(self.reply, d.main.toPlainText())
        self.assertIn(NEON["assessment"], d.main.toPlainText())
        self.assertEqual(len(self.requests), 2)

    def test_only_show_review_progress_until_both_have_submitted(self):
        from workbench.team_view import TeamDialog

        team, key = self.drafts()
        d = TeamDialog(self.w, self.b)
        d.show()
        self.addCleanup(d.close)
        doc = dict(
            team.reveal(key),
            stage="reviewing",
            opened=True,
            review_required=True,
            astra_review_ready=True,
            neon_review_ready=False,
            running="review",
            astra_review=ASTRA,
            neon_review=NEON,
        )
        d.render(doc)
        self.assertIn("Neon", d.chip.text())
        self.assertIn("评审", d.chip.text())
        self.assertIn("1/2", d.main.toPlainText())
        self.assertIn("Astra", d.main.toPlainText())
        self.assertIn("已提交", d.main.toPlainText())
        for box in d.findChildren(QTextBrowser):
            for review in (ASTRA, NEON):
                self.assertNotIn(review["assessment"], box.toPlainText())
                self.assertNotIn(review["disagreements"][0], box.toPlainText())
        d.render(dict(doc, paused=True))
        self.assertEqual(d.chip.text(), "已暂停")
        self.assertNotIn("正在评审", d.main.toPlainText())
        repair = dict(doc, running="", review_draft="Neon 未整理的原始评审")
        d.render(dict(repair, astra_review_ready=False))
        self.assertNotIn(repair["review_draft"], d.main.toPlainText())
        d.render(repair)
        self.assertIn(repair["review_draft"], d.main.toPlainText())
        self.assertNotIn("等待定稿", d.main.toPlainText())
        d.render(dict(doc, stage="stopped", running=""))
        self.assertNotIn(ASTRA["assessment"], d.main.toPlainText())
        self.assertNotIn("等待定稿", d.main.toPlainText())
        self.assertEqual(len(self.requests), 1)

    def test_preserve_review_differences_after_decision_and_do_not_show_them_in_old_runs(self):
        from workbench.team_view import TeamDialog

        team, key = self.drafts()
        d = TeamDialog(self.w, self.b)
        d.show()
        self.addCleanup(d.close)
        ready = dict(
            team.reveal(key),
            stage="planned",
            opened=True,
            review_required=True,
            plan=PLAN,
            astra_review_ready=True,
            neon_review_ready=True,
            astra_review=ASTRA,
            neon_review=dict(assessment="检查 <间隔> 和 & 号", disagreements=[]),
        )
        d.render(ready)
        contents = d.main.toPlainText()
        for text in (
            PLAN["decision"],
            PLAN["pending"][0],
            ASTRA["assessment"],
            ASTRA["disagreements"][0],
            "检查 <间隔> 和 & 号",
            "未提出分歧",
        ):
            self.assertIn(text, contents)
        legacy = {k: v for k, v in ready.items() if "review" not in k}
        d.render(legacy)
        contents = d.main.toPlainText()
        self.assertIn(PLAN["decision"], contents)
        self.assertNotIn("双向评审", contents)
        self.assertNotIn(ASTRA["assessment"], contents)
        self.assertNotIn("Codex 定稿", d.meta.text())
        self.assertEqual(len(self.requests), 1)

    def test_user_and_neon_led_rounds_retain_their_own_progress(self):
        from workbench.team_view import TeamDialog

        d = TeamDialog(self.w, self.b)
        self.addCleanup(d.close)
        for lead, title in (("user", "保留两种意见"), ("neon", "Neon 整合")):
            team, key = self.drafts(lead)
            team.reveal(key)
            d.refresh()
            self.assertIn(title, d.meta.text())
            self.assertNotIn("双向评审", d.main.toPlainText())
            self.assertIn("蓝色灯塔", d.sources["neon"].toPlainText())
            if lead == "user":
                self.assertIn("由你决定", d.main.toPlainText())
            team.stop(key)
        self.assertEqual(len(self.requests), 2)

    def test_first_round_arriving_while_panel_open_stays_fully_visible(self):
        from workbench.team_view import TeamDialog

        d = TeamDialog(self.w, self.b)
        d.show()
        self.addCleanup(d.close)
        self.app.processEvents()
        self.drafts(brief=BRIEF * 10)
        d.refresh()
        for _ in range(3):
            self.app.processEvents()
        self.assertLessEqual(d.history.geometry().right(), d.width() - 10)
        self.assertGreaterEqual(d.history.width(), 220)
