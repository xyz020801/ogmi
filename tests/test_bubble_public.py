"""Offline privacy and collaboration checks for the community bubble."""

import os
import json
from pathlib import Path
import sys
import tempfile
from time import monotonic
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "ogmi"))
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QPlainTextEdit, QPushButton
from bubble import Bubble
from bridge import Bridge
from workbench import research
from workbench.research_dialog import Preview


class LocalBridge:
    thread = "00000000-0000-4000-8000-000000000001"
    label = "Sample cart"
    title = "Retry behavior"
    index = None
    has_index = True
    model = "gemini-demo"
    loose = False

    def __init__(self, root):
        self.home = Path(root)
        self.workspace = str(self.home)
        self.prepared = []
        self.sent = []

    def native(self):
        raise AssertionError("Desktop bridge must stay off")

    def enter_private(self):
        self.private = True

    def history(self):
        return []

    def refresh_identity(self):
        return None

    def select_mode(self, mode):
        self.mode = mode

    def preview(self):
        raise AssertionError("No general project access")

    def prepare(self, *, scope, question, include_code, **options):
        self.prepared.append((scope, question, include_code))
        files = {"index.md": "Local index", "history/users.md": "Choose a safe retry policy"}
        if include_code:
            files["project/order.md"] = "mockOrder()"
        manifest = {k: dict(source=k, kind="sample", chars=len(v)) for k, v in files.items()}
        pack = dict(files=files, manifest=manifest, comparison={}, missing=[], coverage="Example")
        return dict(
            scope=scope,
            pack=pack,
            review_folder=self.workspace,
            include_project=include_code,
            read_sources=False,
            images={},
            text=files["index.md"],
        )

    def ask(self, prompt, callback, cancel, *, context=None):
        self.sent.append((prompt, context))
        return "Review complete"


class PublicBubble(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.bridge = LocalBridge(temp.name)
        self.b = Bubble(self.bridge)
        self.b.resize(440, 500)
        self.b.show()
        self.addCleanup(self.b.close)
        self.app.processEvents()
        self.b.editor.setPlainText("Check for duplicate orders")

    def settle(self, widget):
        deadline = monotonic() + 3
        while widget.busy and monotonic() < deadline:
            QTest.qWait(15)
        self.assertFalse(widget.busy)

    def test_character_art_sets_and_welcome(self):
        from PIL import Image
        from PySide6.QtWidgets import QLabel
        from bubble import portrait

        art = Path(__file__).resolve().parents[1] / "plugins/ogmi/art"
        self.assertIn(self.b.form, ("moe", "canonical"))
        for actor in ("gpt", "gemini"):
            for style in ("moe", "canonical"):
                for pose in ("avatar", "calm", "happy", "thinking"):
                    with Image.open(art / actor / style / (pose + ".webp")) as image:
                        image.load()
                        self.assertEqual(image.mode, "RGBA")
                        self.assertFalse(image.getexif() or "xmp" in image.info)
        faces = {w.accessibleName(): w for w in self.b.findChildren(QLabel) if w.accessibleName()}
        for name, actor, pose in (("GPT 龙娘", "gpt", "calm"), ("Gemini 猫娘", "gemini", "happy")):
            # QLabel returns a screen-scaled pixmap, including on the offscreen platform.
            expected = QLabel()
            expected.setPixmap(portrait(actor, self.b.form, pose, 106))
            self.assertFalse(faces[name].pixmap().isNull())
            self.assertEqual(faces[name].pixmap().toImage(), expected.pixmap().toImage())
        self.assertNotEqual(
            portrait("gpt", "moe", "calm", 64).toImage(),
            portrait("gpt", "canonical", "calm", 64).toImage(),
        )

    def test_first_send_is_only_the_typed_question(self):
        self.assertEqual(self.b.scope.currentData(), "none")
        self.assertEqual(
            {self.b.scope.itemData(i) for i in range(self.b.scope.count())},
            {"none", "smart", "blind", "audit"},
        )
        self.assertFalse(self.b.with_context.isChecked())
        self.assertIn("Google", self.b.auto_hint.text())
        self.b.more.click()
        self.assertIsNone(self.b.findChild(QPushButton, "peerButton"))
        self.b.send.click()
        self.settle(self.b)
        self.assertEqual(self.bridge.prepared, [])
        self.assertEqual(self.bridge.sent, [("Check for duplicate orders", None)])

    def test_cancel_preview_does_not_send_or_read_project(self):
        self.b.scope.setCurrentIndex(self.b.scope.findData("blind"))
        seen = []

        def cancel(dialog):
            self.settle(dialog)
            seen.append(dialog.question)
            self.assertFalse(dialog.project.isChecked())
            self.assertIn("Google", dialog.ok.text())
            self.assertIsNone(dialog.findChild(QPushButton, "researchRemote"))
            return QDialog.Rejected

        self.b._modal = cancel
        self.b._submit()
        self.settle(self.b)
        self.assertEqual(self.bridge.sent, [])
        self.assertEqual(seen, ["Check for duplicate orders"])
        self.assertEqual(self.bridge.prepared, [("blind", seen[0], False)])
        self.assertEqual(self.b.editor.toPlainText(), seen[0])

    def test_only_approved_snapshot_reaches_transport(self):
        self.b.scope.setCurrentIndex(self.b.scope.findData("blind"))

        def approve(dialog):
            self.assertIsInstance(dialog, Preview)
            self.settle(dialog)
            dialog.project.click()
            self.settle(dialog)
            for i in range(dialog.files.count()):
                item = dialog.files.item(i)
                if item.data(Qt.UserRole)[1] == "history/users.md":
                    item.setCheckState(Qt.Unchecked)
            dialog.ok.click()
            self.settle(dialog)
            return dialog.result()

        self.b._modal = approve
        self.b._submit()
        self.settle(self.b)
        self.assertEqual([r[2] for r in self.bridge.prepared], [False, True])
        self.assertEqual(len(self.bridge.sent), 1)
        text, draft = self.bridge.sent[0]
        self.assertTrue(draft["confirmed"])
        self.assertEqual(draft["approved_question"], text)
        self.assertEqual(draft["approved_signature"], research.signature(draft))
        self.assertFalse(draft["read_sources"])
        self.assertNotIn("history/users.md", str(draft["pack"]["files"]))
        self.assertIn("project/order.md", draft["pack"]["files"])
        self.assertEqual(draft["images"], {})
        self.assertEqual(self.b.scope.currentData(), "none")

    def test_changed_prompt_voids_previously_approved_material(self):
        self.b.scope.setCurrentIndex(self.b.scope.findData("blind"))

        def select(dialog):
            self.settle(dialog)
            dialog.ok.click()
            return dialog.result()

        self.b._modal = select
        self.assertTrue(self.b._review())
        self.assertTrue(self.b.draft)
        self.assertFalse(self.bridge.sent)
        self.b.editor.insertPlainText("New direction ")
        self.assertIsNone(self.b.draft)
        with patch.object(self.b, "_modal", return_value=QDialog.Rejected) as confirm:
            self.b._submit()
            self.settle(self.b)
            confirm.assert_called_once()
            self.assertFalse(self.bridge.sent)

    def test_independent_draft_receipt_visible_without_opening_private_chat(self):
        (self.bridge.home / "team.sqlite3").touch()
        with patch("workbench.team.Team") as team:
            team.return_value.latest_marker.return_value = ("run", "writing")
            data = dict(stage="writing", running="think", astra_ready=False, neon_ready=False)
            team.return_value.state.return_value = data
            self.b._team_link(force=True)
            self.assertTrue(self.b.team_button.isVisible())
            self.assertIn("Gemini", self.b.team_button.text())
            data.update(neon_ready=True, running="")
            self.b._team_link(force=True)
            self.assertIn("Gemini 已交稿", self.b.team_button.text())
            self.assertIn("等待 Codex", self.b.team_button.text())
            self.assertEqual(self.b.editor.toPlainText(), "Check for duplicate orders")
            self.assertFalse(self.bridge.sent)

    def test_secrets_cannot_go_to_clipboard_inbox_or_codex(self):
        simulated = "password" + "=" + "invalid-for-testing"
        with (
            patch("bubble.QApplication.clipboard") as clipboard,
            patch("workbench.links.deliver") as inbox,
            patch.object(self.b, "_cross_review") as submit,
        ):
            for cross in (False, True):

                def confirm(dialog):
                    dialog.findChild(QCheckBox, "crossReview").setChecked(cross)
                    return QDialog.Accepted

                self.b._modal = confirm
                self.b._handoff(simulated)
            self.b._copy(simulated)
            clipboard.assert_not_called()
            inbox.assert_not_called()
            submit.assert_not_called()
            self.assertNotIn(simulated, self.b.status.text())

    def test_only_edited_selection_sent_to_original_window(self):
        def confirm(dialog):
            dialog.findChild(QCheckBox, "crossReview").setChecked(True)
            dialog.findChild(QPlainTextEdit, "handoffText").setPlainText("Only this")
            return QDialog.Accepted

        self.b._modal = confirm
        with patch.object(self.b, "_cross_review") as submit:
            self.b._handoff("Omit this. Only this.")
            submit.assert_called_once_with("Only this")

    def test_smart_filters_repeated_transcripts_and_their_index_entries(self):
        original = self.bridge.prepare

        def all_history(**kw):
            draft = original(**kw)
            pack = draft["pack"]
            for name, body in (
                ("history/full.md", "Old transcript"),
                ("discussion/gemini-001.md", "Old chat"),
                ("history/latest.md", "This turn"),
                ("history/latest-2.md", "Continued"),
            ):
                pack["files"][name] = body
                pack["manifest"][name] = dict(source=name, kind="sample", chars=len(body))
                pack["files"]["index.md"] += "\n" + name
            return draft

        with patch.object(self.bridge, "prepare", all_history):
            dialog = Preview(self.b, "smart")
            self.addCleanup(dialog.close)
            self.settle(dialog)
            dialog.ok.click()
            pack = dialog.chosen["pack"]
            self.assertEqual(set(pack["files"]), {"history/latest.md", "history/latest-2.md", "index.md"})
            self.assertNotIn("history/full", pack["files"]["index.md"])
            self.assertNotIn("discussion/", pack["files"]["index.md"])
            self.assertNotIn("history/users", str(pack["files"]))

    def test_cancel_editing_prior_selection_discards_previous_authorization(self):
        self.b.scope.setCurrentIndex(self.b.scope.findData("blind"))

        def select(dialog):
            self.settle(dialog)
            dialog.ok.click()
            return dialog.result()

        self.b._modal = select
        self.assertTrue(self.b._review())
        self.assertTrue(self.b.draft)
        self.b._modal = lambda dialog: QDialog.Rejected
        self.assertFalse(self.b._review())
        self.assertIsNone(self.b.draft)
        self.b._submit()
        self.settle(self.b)
        self.assertFalse(self.bridge.sent)

    def test_switching_models_requires_new_preview(self):
        self.b.scope.setCurrentIndex(self.b.scope.findData("blind"))

        def select(dialog):
            self.settle(dialog)
            dialog.ok.click()
            return dialog.result()

        self.b._modal = select
        self.assertTrue(self.b._review())
        self.b.mode.setCurrentIndex(1 - self.b.mode.currentIndex())
        self.assertIsNone(self.b.draft)

    def test_startup_does_not_probe_project_metadata(self):
        with patch.object(self.bridge, "code_target", create=True) as probe:
            probe.return_value = dict(folder=self.bridge.workspace, version="", warning="")
            other = Bubble(self.bridge)
            self.addCleanup(other.close)
            probe.assert_not_called()

    def test_current_turn_only_from_modal_to_isolated_evidence_directory(self):
        root = self.bridge.home
        project = root / "shop"
        project.mkdir()
        b = Bridge(project, self.bridge.thread, home=root / "state", command=["offline"])
        b.sessions = root / "sessions"
        log = b.sessions / "2026/02/01" / ("rollout-x-" + b.thread + ".jsonl")
        log.parent.mkdir(parents=True)
        rows = [dict(type="session_meta", payload=dict(id=b.thread, cwd=str(project)))]
        for role, value in (
            ("user", "Previous request"),
            ("assistant", "Previous response"),
            ("user", "Inspect order retry"),
            ("assistant", "Current visible response"),
        ):
            rows.append(
                dict(
                    type="response_item",
                    payload=dict(
                        type="message",
                        role=role,
                        phase="final_answer",
                        content=[dict(type="output_text", text=value)],
                    ),
                )
            )
        log.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf8")
        w = Bubble(b)
        self.addCleanup(w.close)
        w.show()
        w.editor.setPlainText("Review the latest answer")
        w.scope.setCurrentIndex(w.scope.findData("smart"))
        payload, failures = [], []

        def send(**kwargs):
            folder = Path(kwargs["cwd"])
            payload.append({key: (folder / key).read_text(encoding="utf8") for key in kwargs["evidence"]})
            return "offline", "Synthetic feedback"

        def confirm():
            dialog = w.findChild(Preview)
            if not dialog:
                failures.append("Expected real selection dialog")
                return
            try:
                self.settle(dialog)
                self.assertTrue(dialog.ok.isEnabled(), dialog.notice.text())
                self.assertFalse(payload)
                self.assertEqual(dialog.prompt.toPlainText(), w.editor.toPlainText())
                dialog.ok.click()
            except Exception as exc:
                failures.append(str(exc))
                dialog.reject()

        with patch("bridge.ask_agy", side_effect=send):
            QTimer.singleShot(10, confirm)
            QTest.keyClick(w.editor, Qt.Key_Return)
            self.settle(w)
        self.assertFalse(failures, failures)
        self.assertEqual(len(payload), 1, w.status.text())
        self.assertEqual(set(payload[0]), {"history/latest.md", "index.md"})
        self.assertNotIn("Previous", str(payload[0]))
        self.assertIn("Current visible response", payload[0]["history/latest.md"])
        self.assertEqual(b.history()[-1]["answer"], "Synthetic feedback")

    def test_unchecked_original_images_are_not_shared(self):
        with (
            patch(
                "workbench.research_images.candidates",
                return_value=[dict(id="demo", label="Synthetic", error="", thumbnail=b"")],
            ),
            patch("workbench.research_images.pick", return_value={}) as image_pick,
        ):
            dialog = Preview(self.b, "blind")
            self.addCleanup(dialog.close)
            self.settle(dialog)
            dialog.tabs.setCurrentWidget(dialog.images_page)
            self.settle(dialog)
            self.assertEqual(dialog.images.item(0).checkState(), Qt.Unchecked)
            dialog.ok.click()
            self.settle(dialog)
            image_pick.assert_called_once_with(self.bridge, [])
            self.assertEqual(dialog.chosen["images"], {})
            self.assertEqual(dialog.chosen["image_ids"], [])


if __name__ == "__main__":
    unittest.main()
