"""Public boundary tests. No provider access or installed profile."""

import json
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/ogmi"))
from bridge import Bridge, HOME
from workbench import research


class Policy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / "project"
        self.project.mkdir()
        self.b = Bridge(self.project, str(uuid.uuid4()), home=self.root / "state")
        self.b.sessions = self.root / "sessions"
        path = self.b.sessions / "2026/01/01" / ("rollout-x-" + self.b.thread + ".jsonl")
        path.parent.mkdir(parents=True)
        rows = [dict(type="session_meta", payload=dict(id=self.b.thread, cwd=str(self.project)))]
        for role, text in (("user", "Review main.py"), ("assistant", "private earlier conclusion")):
            rows.append(
                dict(
                    type="response_item",
                    payload=dict(
                        type="message",
                        role=role,
                        phase="final_answer",
                        content=[dict(type="output_text", text=text)],
                    ),
                )
            )
        path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf8")
        self.main = self.project / "main.py"
        self.main.write_text("print('evidence123')", encoding="utf8")
        (self.project / ".env").write_text("DO_NOT_SHARE", encoding="utf8")
        provider = patch("bridge.ask_agy", return_value=("cid", "answer"))
        self.send = provider.start()
        self.addCleanup(provider.stop)

    def test_community_home(self):
        self.assertEqual(HOME.name, ".ogmi-community")

    def test_no_ambient_access_or_session_carryover(self):
        self.b.ask("one")
        self.b.ask("two")
        self.assertEqual(self.send.call_count, 2)
        for call in self.send.call_args_list:
            self.assertFalse(call.kwargs["read_sources"])
            self.assertIsNone(call.kwargs["conversation"])
            self.assertNotEqual(call.kwargs["cwd"], self.project)
        self.assertEqual(self.send.call_args.kwargs["question"], "two")

    def test_no_credential_in_typed_question(self):
        for question in (
            "token " + "ghp_" + "a" * 32,
            "api_key" + "=SYNTHETIC",
            "AIza" + "A" * 35,
            "github_pat_" + "a" * 70,
            "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
        ):
            with self.assertRaises(RuntimeError):
                self.b.ask(question)
        self.send.assert_not_called()

    def test_no_implicit_file_sampling(self):
        doc = self.b.prepare(scope="smart", question="main.py")
        self.assertFalse(doc["include_project"])
        self.assertNotIn("evidence123", str(doc["pack"]))

    def test_reject_unconfirmed_or_changed_text_and_draft(self):
        doc = self.b.prepare(scope="blind", question="review", include_code=True)
        with self.assertRaises(RuntimeError):
            self.b.ask("review", context=doc)
        doc.update(confirmed=True, approved_question="review", approved_signature=research.signature(doc))
        with self.assertRaises(RuntimeError):
            self.b.ask("changed", context=doc)
        doc["pack"]["files"]["index.md"] += "modified"
        with self.assertRaises(RuntimeError):
            self.b.ask("review", context=doc)
        self.send.assert_not_called()

    def test_no_remote_and_no_web(self):
        with self.assertRaises((ValueError, RuntimeError)):
            self.b.prepare(scope="smart", question="review", remote=True)
        doc = self.b.prepare(scope="smart", question="main.py", include_code=True)
        doc.update(confirmed=True, approved_question="main.py", approved_signature=research.signature(doc))
        seen = {}

        def send(**kw):
            self.assertFalse(kw.get("allow_web"))
            self.assertFalse(kw["read_sources"])
            for n in kw["evidence"]:
                seen[n] = (Path(kw["cwd"]) / n).read_text(encoding="utf8")
            return "cid", "answer"

        self.send.side_effect = send
        self.b.ask("main.py", context=doc)
        self.assertIn("evidence123", str(seen))
        self.assertNotIn("DO_NOT_SHARE", str(seen))

    def test_changing_a_source_requires_a_new_preview(self):
        doc = self.b.prepare(scope="smart", question="main.py", include_code=True)
        doc.update(confirmed=True, approved_question="main.py", approved_signature=research.signature(doc))
        self.main.write_text("print('new evidence')", encoding="utf8")
        with self.assertRaises(RuntimeError):
            self.b.ask("main.py", context=doc)
        self.send.assert_not_called()

    def test_only_explicit_thread_bound(self):
        from workbench.community import bind, windows

        self.assertEqual(windows(self.b.home), [])
        bind(self.b.home, self.b.thread, self.project)
        self.assertEqual([x["external"] for x in windows(self.b.home)], [self.b.thread])
        other = self.root / "other"
        other.mkdir()
        with self.assertRaises(RuntimeError):
            bind(self.b.home, self.b.thread, other)

    def test_suspicious_credentials_and_no_provider_permission_escalation(self):
        import agy
        from workbench.native import safe

        for text in [
            "token=" + "fakevalue",
            "Cookie: session=" + "test",
            "Basic " + "YWFh" * 5,
            "eyJ" + "a" * 23 + ".abcdefghij.abcdefghij",
            "ssh://" + ":".join(("demo", "fake")) + "@example.invalid/test",
        ]:
            with self.subTest(kind=text[:3]), self.assertRaises(RuntimeError):
                safe(text)
        for option in ({"read_sources": True}, {"allow_web": True}, {"project": "other"}):
            with (
                patch("subprocess.Popen", side_effect=AssertionError("child started")),
                self.assertRaises(RuntimeError),
            ):
                agy.ask_agy(
                    command=["fixture"],
                    cwd=self.project,
                    conversation=None,
                    question="test",
                    model=agy.DEFAULT_MODEL,
                    timeout=5,
                    on_delta=None,
                    cancel=None,
                    **option,
                )
        self.assertFalse(agy.SETTINGS["allowNonWorkspaceAccess"])

    def test_credential_in_approved_material_does_not_send(self):
        doc = self.b.prepare(scope="smart", question="check")
        doc["pack"]["files"]["index.md"] += "\\nBearer " + "x" * 30
        doc.update(confirmed=True, approved_question="check", approved_signature=research.signature(doc))
        with self.assertRaises(RuntimeError):
            self.b.ask("check", context=doc)
        self.send.assert_not_called()

    def test_import_filtered_before_pre_fill(self):
        with patch("bridge.latest_codex", return_value="Review demo@example.invalid now"):
            self.assertNotIn("example.invalid", self.b.latest_codex())
