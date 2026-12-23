"""One request, two sealed drafts, an explicit reveal, at most one final plan."""

from contextlib import redirect_stdout, redirect_stderr
import io, json, sys, uuid, threading
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/ogmi"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_native import NativeCase

BRIEF = "如何让两台相机同时采样？要求离线可验证。"
REVIEW = dict(assessment="认同方案，注意在两种光照下验证", disagreements=[])
PLAN = dict(
    decision="共同触发，统一时钟",
    why="时间戳可复核",
    alternatives=["轮询会产生抖动"],
    pending=["驱动支持情况"],
    checks=["用同一脉冲验证两路记录"],
)


class TeamCase(NativeCase):
    def setUp(self):
        super().setUp()
        self.requests = []
        self.reply = "Neon独立稿-蓝色灯塔"

        def send(**kwargs):
            self.requests.append(kwargs)
            self.assertFalse(list(Path(kwargs["cwd"]).iterdir()))
            return str(uuid.uuid4()), self.reply

        provider = patch("workbench.team.ask_agy", side_effect=send)
        self.mock = provider.start()
        self.addCleanup(provider.stop)

    def team(self, b=None):
        from workbench.team import Team

        return Team(b or self.b)

    def drafts(self, lead="astra", brief=BRIEF):
        t = self.team()
        key = t.start(brief, lead)["run"]
        t.own(key, "Astra独立稿-橙色信号")
        t.think(key)
        return t, key

    def cross_review(self, t, k):
        t.critique(k, REVIEW)
        with patch.object(self, "reply", json.dumps(REVIEW, ensure_ascii=False)):
            t.review(k)

    def decided(self):
        t, k = self.drafts()
        t.reveal(k)
        self.cross_review(t, k)
        t.merge(k, PLAN)
        return t, k

    def cli(self, action, body="", extra=()):
        stream = io.StringIO()
        text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
        with patch("sys.stdin", io.StringIO(text)), redirect_stderr(stream), redirect_stdout(stream):
            try:
                rc, _output = self.run_cli(["team", action, *extra])
            except SystemExit as err:
                rc, _output = err.code, stream.getvalue()
        return rc, _output


class TeamFlow(TeamCase):
    def test_think_first_or_own_first_neither_draft_is_shown_early(self):
        for first in ("own", "think"):
            t = self.team()
            k = t.start(BRIEF + first, "astra")["run"]
            do = {"own": lambda: t.own(k, "陆地稿"), "think": lambda: t.think(k)}
            result = do[first]()
            self.assertNotIn("蓝色灯塔", str(result))
            with self.assertRaises(RuntimeError):
                t.reveal(k)
            do["think" if first == "own" else "own"]()
            for item in [t.state(), self.team().history()]:
                self.assertNotIn("蓝色灯塔", str(item))
                self.assertNotIn("陆地稿", str(item))
            self.assertEqual(self.team().reveal(k)["neon"], self.reply)
            self.assertEqual(t.state(k)["astra"], "陆地稿")
            self.assertFalse(t.state(k)["informed"])
            t.stop(k)

    def test_same_pair_no_reuse_and_identical_brief_only_one_call(self):
        self.b.ask("原有私聊")
        old = self.b.route_info()["conversation"]
        t, k = self.drafts()
        self.assertEqual(t.start(BRIEF, "astra")["run"], k)
        with self.assertRaises(RuntimeError):
            t.think(k)
        with self.assertRaises(RuntimeError):
            t.own(k, "抢写第二稿")
        with self.assertRaises(RuntimeError):
            t.merge(k, PLAN)
        self.assertEqual(len(self.requests), 1)
        sent = self.requests[0]
        self.assertIsNone(sent["conversation"])
        self.assertFalse(sent.get("read_sources"))
        self.assertIn(BRIEF, sent["question"])
        for v in ("橙色信号", "原有私聊", "见 handoff", "合成测试", str(self.old)):
            self.assertNotIn(v, sent["question"])
        t.reveal(k)
        self.cross_review(t, k)
        self.assertEqual(t.merge(k, PLAN)["plan"], PLAN)
        self.assertEqual(self.b.route_info()["conversation"], old)
        self.assertEqual(len(self.requests), 2)
        self.assertNotIn("原有私聊", self.requests[1]["question"])
        with self.assertRaises(RuntimeError):
            t.merge(k, PLAN)

    def test_neon_can_integrate_once_user_can_leave_both_unmerged(self):
        t, k = self.drafts("neon")
        t.reveal(k)
        self.reply = "\x60\x60\x60json\n" + json.dumps(PLAN) + "\n\x60\x60\x60"
        with self.assertRaises(RuntimeError):
            t.merge(k, PLAN)
        self.assertEqual(t.merge(k)["plan"], PLAN)
        with self.assertRaises(RuntimeError):
            t.merge(k)
        self.assertEqual(len(self.requests), 2)
        for v in ("蓝色灯塔", "橙色信号"):
            self.assertIn(v, self.requests[1]["question"])
        self.reply = "独立意见"
        t, k = self.drafts("user", "两个机会怎么选")
        self.assertEqual(t.reveal(k)["stage"], "opinions")
        with self.assertRaises(RuntimeError):
            t.merge(k, PLAN)
        self.assertEqual(len(self.requests), 3)

    def test_invalid_integrator_response_remains_visible_and_does_not_restart(self):
        t, k = self.drafts("neon")
        t.reveal(k)
        self.reply = "缺失验收样例的初稿"
        with self.assertRaises(RuntimeError):
            t.merge(k)
        self.assertIn("缺失验收", t.state(k)["draft"])
        self.assertFalse(t.state(k).get("plan"))
        with self.assertRaises(RuntimeError):
            t.merge(k)
        self.assertEqual(len(self.requests), 2)

    def test_user_bias_and_known_exposure_visible(self):
        t = self.team()
        k = t.start("我倾向 A，请查漏", "astra")["run"]
        self.assertTrue(t.state(k)["informed"])
        t.stop(k)
        self.assertTrue(t.start(BRIEF, "neon", informed=True)["informed"])

    def test_busy_race_pause_rejects_late_result_even_after_resume(self):
        t = self.team()
        k = t.start(BRIEF, "neon")["run"]
        entered = threading.Event()
        release = threading.Event()
        errors = []

        def late(**args):
            entered.set()
            release.wait(4)
            self.assertTrue(args["cancel"].is_set())
            return "late", "不能越轮"

        self.mock.side_effect = late

        def go():
            try:
                t.think(k)
            except RuntimeError as err:
                errors.append(str(err))

        worker = threading.Thread(target=go)
        worker.start()
        try:
            self.assertTrue(entered.wait(3))
            with self.assertRaises(RuntimeError):
                self.team().think(k)
            t.own(k, "本地并行原稿")
            t.pause(k)
            with self.assertRaises(RuntimeError):
                t.think(k)
            t.resume(k)
        finally:
            release.set()
            worker.join(4)
        self.assertTrue(errors)
        self.assertFalse(t.state(k)["neon_ready"])
        self.assertTrue(t.state(k)["astra_ready"])

    def test_wrong_owner_rejected_and_interruption_preserves_plan(self):
        t, k = self.decided()
        other = self.team(self.pair(1))
        with self.assertRaises(RuntimeError):
            other.state(k)
        self.assertEqual(other.history(), [])
        k2 = t.start("改成四个相机", "astra")["run"]
        with self.assertRaises(RuntimeError):
            t.stop(k)
        self.assertEqual(t.state(k)["plan"], PLAN)
        t.stop(k2)
        with self.assertRaises(RuntimeError):
            t.own(k2, "过期稿")
        self.s.write("update sessions set folder=? where external=?", (str(self.new), self.b.thread))
        with self.assertRaises(RuntimeError):
            t.state(k)

    def test_no_secrets_no_implicit_reads_when_collapsed(self):
        t = self.team()
        for b in ["", "password=orange", "Z" * 32100]:
            with self.assertRaises((ValueError, RuntimeError)):
                t.start(b, "astra")
        self.s.label("codex:" + self.b.thread, hidden=True)
        t = self.team(self.pair())
        self.assertTrue(t.start(BRIEF, "astra")["private"])
        self.assertFalse(self.requests)

    def test_real_entry(self):
        rc, s = self.cli("start", BRIEF, ["--lead", "astra"])
        self.assertEqual(rc, 0, s[:170])
        key = json.loads(s)["run"]
        for op, text in [
            ("think", ""),
            ("own", "我的独立分析"),
            ("reveal", ""),
            ("critique", REVIEW),
            ("review", ""),
            ("merge", PLAN),
            ("state", ""),
        ]:
            if op == "review":
                self.reply = json.dumps(REVIEW)
            rc, s = self.cli(op, text, ["--run", key])
            self.assertEqual(rc, 0, s)
            if op in ("think", "own"):
                self.assertNotIn("蓝色灯塔", s)
        self.assertEqual(json.loads(s)["plan"], PLAN)
        self.assertNotEqual(self.cli("stop")[0], 0)

    def test_neon_malformed_can_be_repaired_locally_with_provenance(self):
        t, k = self.drafts("neon")
        t.reveal(k)
        self.reply = "非 JSON 回稿"
        with self.assertRaises(RuntimeError):
            t.merge(k)
        doc = t.repair(k, PLAN)
        self.assertEqual(doc["draft"], "非 JSON 回稿")
        self.assertEqual(doc["stage"], "planned")
        self.assertTrue(doc["repaired"])
        with self.assertRaises(RuntimeError):
            t.repair(k, PLAN)
        self.assertEqual(len(self.requests), 2)

    def test_provider_issue_and_unexpected_tools_cannot_be_a_complete_opinion(self):
        t = self.team()
        k = t.start(BRIEF)["run"]

        def suspicious(**kw):
            kw["metrics"]["tools"] = 1
            return "cli-test", "未声明使用工具"

        self.mock.side_effect = suspicious
        with self.assertRaises(RuntimeError):
            t.think(k)
        self.assertFalse(t.state(k)["neon_ready"])
        self.assertFalse(t.state(k)["running"])
        self.assertTrue(t.state(k)["error"])
        self.assertEqual(len(self.mock.call_args_list), 1)
