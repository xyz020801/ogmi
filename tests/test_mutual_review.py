"""The two judgments and the two reviews each have their own disclosure boundary."""

import json
from test_team import TeamCase, BRIEF, PLAN


CODEX = {"assessment": "甲评指出了调度延迟", "disagreements": ["软件触发不能保证同拍"]}
GEMINI = {"assessment": "乙评指出了接线成本", "disagreements": ["应保留软同步选项"]}


class MutualReview(TeamCase):
    def test_no_direct_merge_after_reveal(self):
        t, k = self.drafts()
        t.reveal(k)
        with self.assertRaisesRegex(RuntimeError, "互评"):
            t.merge(k, PLAN)
        self.assertEqual(t.state(k)["stage"], "reviewing")
        self.assertTrue(t.state(k)["review_required"])
        self.assertEqual(len(self.requests), 1)

    def test_two_seals_both_orders_and_attributed_dissent_in_final_and_project(self):
        from workbench.decisions import Decisions

        for first in ("astra", "neon"):
            self.reply = "Neon 原稿 蓝色灯塔"
            t, k = self.drafts(brief=BRIEF + first)
            self.reply = json.dumps(GEMINI, ensure_ascii=False)
            do = {"astra": lambda: t.critique(k, CODEX), "neon": lambda: t.review(k)}
            for action in do.values():
                with self.assertRaises(RuntimeError):
                    action()
            self.assertEqual(t.reveal(k)["stage"], "reviewing")
            for state in [do[first](), self.team().state(), t.reveal(k), t.start(BRIEF + first)]:
                self.assertTrue(state[first + "_review_ready"])
                self.assertNotIn("甲评", str(state))
                self.assertNotIn("乙评", str(state))
            with self.assertRaises(RuntimeError):
                do[first]()
            with self.assertRaises(RuntimeError):
                t.merge(k, PLAN)
            doc = do["neon" if first == "astra" else "astra"]()
            self.assertEqual(doc["stage"], "revealed")
            self.assertEqual(doc["astra_review"], CODEX)
            self.assertEqual(doc["neon_review"], GEMINI)
            review = self.requests[-1]
            self.assertIsNone(review["conversation"])
            self.assertFalse(review["read_sources"])
            self.assertNotIn("甲评", review["question"])
            self.assertNotIn("软件触发不能保证", review["question"])
            for word in (BRIEF, "橙色信号", "蓝色灯塔"):
                self.assertIn(word, review["question"])
            for action in do.values():
                with self.assertRaises(RuntimeError):
                    action()
            result = t.merge(k, dict(PLAN, pending=[]))
            pending = result["plan"]["pending"]
            self.assertEqual(len(pending), 2)
            self.assertTrue(any("Codex" in v and "软件触发不能保证同拍" in v for v in pending))
            self.assertTrue(any("Gemini" in v and "保留软同步" in v for v in pending))
            detail = Decisions.for_team(t).detail(k)
            self.assertEqual(detail["pending"], pending)
            self.assertEqual(detail["astra_review"], CODEX)
            self.assertEqual(detail["neon_review"], GEMINI)
            self.assertEqual(self.team().state(k)["neon_review"], GEMINI)
        self.assertEqual(len(self.requests), 4)

    def test_invalid_remote_response_needs_local_repair_no_replay_or_early_disclosure(self):
        t, k = self.drafts()
        t.reveal(k)
        self.reply = "原评语未按格式填写，保留软同步。"
        with self.assertRaises(RuntimeError):
            t.review(k)
        self.assertNotIn("原评语", str(t.state(k)))
        with self.assertRaises(RuntimeError):
            t.repair_review(k, GEMINI)
        with self.assertRaises(RuntimeError):
            t.review(k)
        for bad in [dict(CODEX, assessment=""), dict(CODEX, disagreements="无"), {"assessment": "漏字段"}]:
            with self.assertRaises(RuntimeError):
                t.critique(k, bad)
        self.assertEqual(t.critique(k, CODEX)["review_draft"], self.reply)
        with self.assertRaises(RuntimeError):
            t.merge(k, PLAN)
        fixed = t.repair_review(k, GEMINI)
        self.assertTrue(fixed["review_repaired"])
        self.assertEqual(fixed["review_draft"], self.reply)
        with self.assertRaises(RuntimeError):
            t.repair_review(k, GEMINI)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(t.merge(k, PLAN)["stage"], "planned")

    def test_cli_default_lead_and_consent_no_manufactured_dispute(self):
        rc, out = self.cli("start", BRIEF)
        self.assertEqual(rc, 0, out)
        key = json.loads(out)["run"]
        args = ["--run", key]
        self.assertEqual(json.loads(out)["lead"], "astra")
        for action, body in [("own", "共同触发最合适"), ("think", ""), ("reveal", "")]:
            self.assertEqual(self.cli(action, body, args)[0], 0)
        self.assertNotEqual(self.cli("merge", PLAN, args)[0], 0)
        review = dict(assessment="采纳共同触发，注意驱动支持", disagreements=[])
        self.reply = json.dumps(review)
        self.assertEqual(self.cli("critique", review, args)[0], 0)
        self.assertEqual(self.cli("review", "", args)[0], 0)
        rc, raw = self.cli("merge", PLAN, args)
        self.assertEqual(rc, 0, raw)
        self.assertEqual(json.loads(raw)["plan"], PLAN)
        self.assertEqual(len(self.requests), 2)

    def test_pause_during_review_discards_late_result(self):
        t, k = self.drafts()
        t.reveal(k)

        def interrupted(**kw):
            self.assertEqual(t.state(k)["running"], "review")
            t.critique(k, CODEX)
            t.pause(k)
            t.resume(k)
            return "late", json.dumps(GEMINI)

        self.mock.side_effect = interrupted
        with self.assertRaisesRegex(RuntimeError, "迟到"):
            t.review(k)
        doc = t.state(k)
        self.assertFalse(doc["neon_review_ready"])
        self.assertTrue(doc["astra_review_ready"])
        self.assertFalse(doc["running"])
        with self.assertRaises(RuntimeError):
            t.merge(k, PLAN)

    def test_legacy_records_do_not_claim_reviews(self):
        t, k = self.drafts()
        with t.entry(k) as doc:
            doc.pop("review_required", None)
        self.assertEqual(t.reveal(k)["stage"], "revealed")
        saved = t.merge(k, PLAN)
        self.assertEqual(saved["plan"], PLAN)
        self.assertNotIn("neon_review", saved)
        self.assertEqual(len(self.requests), 1)
