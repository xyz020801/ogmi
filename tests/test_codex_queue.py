"""One explicit Codex recipient, with no real subprocess or account in this suite."""

import io
import json
import threading
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/ogmi"))

from workbench import codex_queue as cq

THREAD = "0a1b2c3d-1234-4321-abcd-abcdef123456"
MARKER = "OGMi-0123456789abcdef01234567"
PROMPT = "OGMi 双窗互看 [" + MARKER + ']\n请核对原稿。标点样例 " & | < >'


class CodexSubmit(unittest.TestCase):
    def setUp(self):
        self.root = str(Path(tempfile.gettempdir()).resolve())
        self.cancel = threading.Event()
        self.stopped = threading.Event()
        self.addCleanup(self.stopped.set)
        self.sent = []
        self.stop_on_start = False
        self.reply = []
        self.meta = dict(id=THREAD, cwd=self.root, status={"type": "idle"})

        class Writer(io.BytesIO):
            def write(writer, data):
                self.sent.append(json.loads(data))
                if self.stop_on_start and self.sent[-1]["method"] == "turn/start":
                    self.cancel.set()
                return super().write(data)

        def reader():
            for packet in self.reply:
                yield json.dumps(packet).encode() + b"\n"
            self.stopped.wait(3)

        app = SimpleNamespace(
            stdin=Writer(),
            stdout=reader(),
            wait=lambda timeout: self.stopped.set(),
            terminate=self.stopped.set,
        )
        cmd = patch.object(cq, "executable", return_value="codex.exe")
        cmd.start()
        self.addCleanup(cmd.stop)
        p = patch.object(subprocess, "Popen", return_value=app)
        self.spawn = p.start()
        self.addCleanup(p.stop)
        for seq in range(1, 5):
            self.reply.append(dict(id=seq, result={} if seq == 1 else {"thread": dict(self.meta)}))
        self.reply[1]["result"]["thread"]["status"] = dict(type="notLoaded")

    def complete(self):
        turn = dict(id="one", status="inProgress")
        self.reply.extend(
            [
                dict(id=5, result=dict(turn=turn)),
                dict(method="turn/started", params=dict(threadId=THREAD, turn=turn)),
                dict(
                    method="item/agentMessage/delta",
                    params=dict(threadId=THREAD, delta="private-note" * 1000),
                ),
                dict(
                    method="turn/completed",
                    params=dict(threadId=THREAD, turn=dict(id="other", status="completed")),
                ),
                dict(
                    method="turn/completed",
                    params=dict(threadId=THREAD, turn=dict(id="one", status="completed")),
                ),
            ]
        )

    def send(self, prompt=PROMPT):
        return cq.submit(THREAD, self.root, prompt, cancel=self.cancel, timeout=1.5)

    def test_bad_identifier_folder_or_missing_origin_stamp_cannot_spawn(self):
        for target in (None, "探讨", "--last", THREAD[:8], THREAD + " "):
            with self.assertRaises(RuntimeError):
                cq.submit(target, self.root, PROMPT)
        for prompt in (None, "会议谈话", PROMPT + "\x00", PROMPT + "x" * 160000):
            with self.assertRaises(RuntimeError):
                self.send(prompt)
        with self.assertRaises(RuntimeError):
            cq.submit(THREAD, ".", PROMPT)
        self.spawn.assert_not_called()

    def test_exact_text_only_on_the_stdin_of_verified_thread_without_overriding_permissions(self):
        self.complete()
        body = PROMPT + "\n## My request:\n" + "跨行内容\n" * 11000
        note = self.send(body)
        self.assertIn("核对", note)
        self.assertNotIn("private-note", note)
        self.assertTrue(self.stopped.is_set())
        self.spawn.assert_called_once()
        args, kw = self.spawn.call_args
        self.assertEqual(args[0], ["codex.exe", "app-server", "--stdio"])
        self.assertNotIn("CODEX_THREAD_ID", kw["env"])
        self.assertNotIn("OPENAI_API_KEY", kw["env"])
        self.assertNotIn(MARKER, str(kw))
        self.assertFalse(kw.get("shell", False))
        self.assertEqual(
            [x["method"] for x in self.sent],
            ["initialize", "initialized", "thread/read", "thread/resume", "thread/read", "turn/start"],
        )
        self.assertEqual(self.sent[3]["params"], {"threadId": THREAD, "excludeTurns": True})
        self.assertEqual(set(self.sent[-1]["params"]), {"threadId", "input"})
        self.assertEqual(self.sent[-1]["params"]["threadId"], THREAD)
        self.assertEqual([i["text"] for i in self.sent[-1]["params"]["input"]], [body])

    def test_recheck_every_response_for_target_and_folder(self):
        self.reply[1]["result"]["thread"]["id"] = "other"
        with self.assertRaises(RuntimeError):
            self.send()
        self.assertNotIn("thread/resume", str(self.sent))

    def test_wrong_target_on_final_read(self):
        self.reply[3]["result"]["thread"]["id"] = "other"
        with self.assertRaises(RuntimeError):
            self.send()
        self.assertNotIn("turn/start", str(self.sent))

    def test_wrong_directory_after_resume(self):
        self.reply[2]["result"]["thread"]["cwd"] = "elsewhere"
        with self.assertRaises(RuntimeError):
            self.send()
        self.assertNotIn("turn/start", str(self.sent))

    def test_busy_before_resume(self):
        self.reply[1]["result"]["thread"]["status"] = dict(type="active")
        with self.assertRaises(RuntimeError):
            self.send()
        self.assertNotIn("thread/resume", str(self.sent))

    def test_queued_message_after_resume_prevents_additional_turn(self):
        self.reply[3]["result"]["thread"]["queuedMessages"] = [{"text": "unrelated"}]
        with self.assertRaises(RuntimeError):
            self.send()
        self.assertNotIn("turn/start", str(self.sent))

    def test_old_turn_racing_resume_is_not_overwritten(self):
        self.reply.insert(3, dict(method="turn/started", params=dict(threadId=THREAD, turn=dict(id="old"))))
        with self.assertRaises(RuntimeError):
            self.send()
        self.assertNotIn(MARKER, str(self.sent))

    def test_active_turn_in_recent_history_blocks_even_when_status_idle(self):
        self.reply[2]["result"]["thread"]["turns"] = [{"id": "prior", "status": "inProgress"}]
        with self.assertRaises(RuntimeError):
            self.send()
        self.assertNotIn(MARKER, str(self.sent))

    def test_cancel_while_waiting_terminates_only_owned_process_without_retry(self):
        self.complete()
        self.reply.pop()
        child = self.spawn.return_value
        closed = threading.Event()

        def terminate():
            closed.set()
            self.stopped.set()

        child.terminate = terminate
        self.stop_on_start = True
        with self.assertRaisesRegex(RuntimeError, "停止"):
            self.send()
        self.assertTrue(closed.is_set())
        self.assertEqual([m["method"] for m in self.sent].count("turn/start"), 1)

    def test_turn_notification_before_ack_is_matched(self):
        self.complete()
        self.reply.insert(4, self.reply.pop(5))
        self.assertIn("核对", self.send())
        self.assertEqual(str(self.sent).count("turn/start"), 1)

    def test_wrong_reply_id_or_visible_text_never_accepted(self):
        self.complete()
        self.reply[4] = dict(id=5, error={"message": "private-note"})
        with self.assertRaises(RuntimeError) as error:
            self.send()
        self.assertNotIn("private-note", str(error.exception))
        self.assertEqual([m["method"] for m in self.sent].count("turn/start"), 1)

    def test_permission_request_is_never_approved(self):
        self.complete()
        self.reply.insert(
            6, dict(id=10, method="item/commandExecution/requestApproval", params={"threadId": THREAD})
        )
        with self.assertRaisesRegex(RuntimeError, "授权"):
            self.send()
        self.assertNotIn("approve", str(self.sent))

    def test_timeout_does_not_retry_or_accept_unrelated_completion(self):
        self.complete()
        self.reply.pop()
        with self.assertRaisesRegex(RuntimeError, "超时"):
            cq.submit(THREAD, self.root, PROMPT, timeout=0.35)
        self.assertTrue(self.stopped.is_set())
        self.assertEqual([m["method"] for m in self.sent].count("turn/start"), 1)

    def test_cancel_before_start_does_not_send(self):
        self.cancel.set()
        with self.assertRaises(RuntimeError):
            self.send()
        self.spawn.assert_not_called()

    def test_stop_during_handshake(self):
        child = self.spawn.return_value

        def launch(*args, **kw):
            self.cancel.set()
            return child

        self.spawn.side_effect = launch
        with self.assertRaises(RuntimeError):
            self.send()
        self.assertTrue(self.stopped.is_set())
        self.assertNotIn("turn/start", str(self.sent))


class CodexReceipt(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name).resolve()
        self.b = SimpleNamespace(workspace=str(root), thread=THREAD, sessions=root / "sessions", roots=())
        self.path = self.b.sessions / "2026/12/18" / ("rollout-test-" + THREAD + ".jsonl")
        self.path.parent.mkdir(parents=True)
        self.write("session_meta", id=THREAD, cwd=str(root))

    def write(self, kind, **payload):
        with self.path.open("a", encoding="utf8") as f:
            f.write(json.dumps(dict(type=kind, payload=payload, timestamp="2026-12-18T17:06:22Z")) + "\n")

    def start(self, prompt, turn_id="turn"):
        self.write("event_msg", type="task_started", turn_id=turn_id)
        self.write(
            "response_item", type="message", role="user", content=[dict(type="input_text", text=prompt)]
        )

    def final(self, answer):
        self.write(
            "response_item",
            type="message",
            role="assistant",
            phase="final_answer",
            status="completed",
            content=[dict(type="output_text", text=answer)],
        )

    def test_only_latest_requested_turn_with_completed_answer_counts(self):
        self.start("另一条不相关的消息", "old")
        self.final("此前的用户内容 " + MARKER)
        self.write("event_msg", type="task_complete", turn_id="old")
        self.assertIsNone(cq.receipt(self.b, MARKER))
        self.start(PROMPT)
        self.final("加上原稿的反例")
        self.assertIsNone(cq.receipt(self.b, MARKER))
        self.write("event_msg", type="task_complete", turn_id="turn")
        self.assertEqual(
            cq.receipt(self.b, MARKER),
            dict(id=THREAD, at="2026-12-18T17:06:22Z", step="7", text="加上原稿的反例"),
        )
        self.start("后来用户私聊", "new")
        self.final("加上原稿的反例")
        self.write("event_msg", type="task_complete", turn_id="new")
        self.assertIsNone(cq.receipt(self.b, MARKER))

    def test_aborted_then_unrelated_quoted_request_does_not_count(self):
        self.start(PROMPT)
        self.write("event_msg", type="turn_aborted", turn_id="turn")
        self.assertIsNone(cq.receipt(self.b, MARKER))
        self.start("请分析以下引用\n" + PROMPT)
        self.final("新的回答")
        self.write("event_msg", type="task_complete", turn_id="turn")
        self.assertIsNone(cq.receipt(self.b, MARKER))

    def test_full_expected_text_without_interpreting_headings_or_raw_transcript_tags(self):
        actual = PROMPT + "\n## My request:\n正文 <USER_REQUEST> 未闭合的引用"
        self.start(actual)
        self.final("收到完整分析")
        self.write("event_msg", type="task_complete", turn_id="turn")
        self.assertIsNone(cq.receipt(self.b, MARKER, actual + "缺页"))
        self.assertIsNone(cq.receipt(self.b, MARKER, actual.replace("正文", "另一篇正文")))
        row = cq.receipt(self.b, MARKER, "  " + actual.replace("\n", "\r\n") + "\r\n")
        self.assertEqual(row["text"], "收到完整分析")
