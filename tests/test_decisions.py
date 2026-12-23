"""A shared project can recall reasons, never private windows or superseded recommendations as current."""

from test_team import TeamCase, PLAN, BRIEF
import json


class Decisions(TeamCase):
    def directory(self, bridge=None):
        from workbench.decisions import Decisions

        return Decisions.for_team(self.team(bridge or self.pair(1)))

    def test_only_final_available_and_backed_by_source(self):
        t, k = self.drafts()
        rec = self.directory()
        self.assertEqual(rec.search(""), [])
        t.reveal(k)
        self.assertFalse(rec.search("共同触发"))
        self.cross_review(t, k)
        self.assertFalse(rec.search(""))
        t.merge(k, PLAN)
        (row,) = rec.search("上次为什么没选第二种？")
        self.assertEqual(row["run"], k)
        self.assertEqual(row["status"], "AI 建议")
        self.assertNotIn("橙色信号", str(row))
        self.assertIn("轮询", str(row["alternatives"]))
        self.assertEqual(row["thread"], self.b.thread)
        self.assertEqual(rec.search("上次相机为什么没用轮询方案")[0]["run"], k)
        self.assertFalse(rec.search("墨西哥日出"))
        self.assertEqual(rec.detail(k)["neon"], self.reply)
        self.assertIn("橙色信号", rec.detail(k)["astra"])
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.s.memory(self.pid), [])

    def test_rename_same_project_and_duplicate_title_elsewhere(self):
        t, k = self.decided()
        self.s.write("UPDATE projects SET title=? WHERE id=?", ("相机实验", self.pid))
        self.assertEqual(self.directory().detail(k)["project_title"], "相机实验")
        pid2 = self.s.add_project(self.new, "相机实验")
        self.s.write("UPDATE sessions SET project=? WHERE external=?", (pid2, self.ids[1]))
        self.assertEqual(self.directory().search(""), [])
        with self.assertRaises(RuntimeError):
            self.directory().detail(k)

    def test_revalidate_source_before_read_and_before_write(self):
        t, k = self.decided()
        rec = self.directory()
        row = rec.detail(k)
        for flag, back in (
            ("hidden=1", "hidden=0"),
            ("present=0", "present=1"),
            ("warning='invalid'", "warning=''"),
        ):
            self.s.write("UPDATE sessions SET " + flag + " WHERE external=?", (self.b.thread,))
            self.assertEqual(rec.search(""), [])
            with self.assertRaises(RuntimeError):
                rec.detail(k)
            with self.assertRaises(RuntimeError):
                rec.change(k, row["revision"], "accept", "采用方案一")
            self.s.write("UPDATE sessions SET " + back + " WHERE external=?", (self.b.thread,))
        self.s.write("UPDATE sessions SET folder=? WHERE external=?", (str(self.new), self.b.thread))
        self.assertFalse(rec.search("轮询"))

    def test_manual_change_keeps_old_evidence_and_rejects_stale_revision(self):
        t, k = self.decided()
        rec = self.directory()
        first = rec.detail(k)
        chosen = rec.change(k, first["revision"], "accept", "就按共同触发推进")
        self.assertEqual(chosen["status"], "用户已采纳")
        with self.assertRaises(RuntimeError):
            rec.change(k, first["revision"], "reopen", "用户又改了")
        pending = rec.change(k, chosen["revision"], "reopen", "新驱动移除了触发接口")
        self.assertEqual(pending["status"], "待重议")
        self.assertFalse(pending["current"])
        latest = rec.change(
            k,
            pending["revision"],
            "replace",
            dict(decision="改为外部同步脉冲", why="新驱动支持独立脉冲输入"),
        )
        self.assertEqual(latest["status"], "用户已改定")
        (row,) = rec.search("独立脉冲")
        self.assertEqual(row["current"], "改为外部同步脉冲")
        self.assertEqual(latest["original"], PLAN)
        self.assertEqual(len(latest["events"]), 3)
        self.assertEqual(latest["events"][0]["thread"], self.ids[1])
        self.assertEqual(t.state(k)["plan"], PLAN)
        self.assertFalse(any("private" in x for x in self.s.memory(self.pid)))

    def test_private_threads_and_personal_judgement_never_indexed(self):
        t, k = self.drafts("user", "收入与个人选择")
        t.reveal(k)
        self.assertEqual(self.directory().search(""), [])
        self.s.write("UPDATE project_links SET external='scratch'")
        b = self.pair()
        t = self.team(b)
        key = t.start(BRIEF, "astra")["run"]
        t.own(key, "非项目原稿")
        t.think(key)
        t.reveal(key)
        self.cross_review(t, key)
        t.merge(key, PLAN)
        self.assertTrue(t.state(key)["private"])
        self.assertFalse(self.directory().search(""))
        self.s.write("UPDATE project_links SET external='codex-p'")
        self.assertFalse(self.directory().search(""))

    def test_no_write_by_unguarded_or_outdated_command(self):
        t, k = self.decided()
        rc, out = self.cli("recall", "上次为什么没选第二种？")
        self.assertEqual(rc, 0, out)
        key = json.loads(out)[0]["revision"]
        rc, s = self.cli("accept", "建议采用方案一", ["--run", k, "--revision", key])
        self.assertNotEqual(rc, 0)
        self.assertEqual(self.directory().detail(k)["status"], "AI 建议")
        rc, s = self.cli("source", "", ["--run", k])
        self.assertEqual(rc, 0, s)
        self.assertIn("蓝色灯塔", s)
