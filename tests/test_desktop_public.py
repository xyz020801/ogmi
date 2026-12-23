import os
import sys
import unittest
import tempfile
import uuid
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/ogmi"))
from PySide6.QtWidgets import QApplication
from workbench import community
from workbench.local import LocalModel


class Desktop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "community"

    def test_desktop_character_header_and_launcher(self):
        from PySide6.QtWidgets import QLabel
        from workbench.desktop import Desk

        desk = Desk(self.home)
        self.addCleanup(desk.close)
        logo = next((w for w in desk.findChildren(QLabel) if w.accessibleName() == "GPT 龙娘"), None)
        self.assertIsNotNone(logo)
        self.assertFalse(logo.pixmap().isNull())
        self.assertFalse(desk.open.icon().isNull())

    def test_no_work_on_launch(self):
        from workbench.desktop import Desk

        with (
            patch("subprocess.Popen", side_effect=AssertionError("spawned")),
            patch("workbench.community.current", side_effect=AssertionError("ambient lookup")),
        ):
            desk = Desk(self.home)
            self.addCleanup(desk.close)
            self.assertFalse(desk.list.count())
            self.assertFalse(desk.hotkey)
            self.assertFalse(desk.s.setting("local_enabled", False))
            self.assertFalse(desk.search.isEnabled())

    def test_explicit_window_list_and_unlink(self):
        from workbench.desktop import Desk

        thread = str(uuid.uuid4())
        community.bind(self.home, thread, self.root, "Only one")
        desk = Desk(self.home)
        self.addCleanup(desk.close)
        self.assertEqual(desk.list.count(), 1)
        self.assertTrue(desk.search.isEnabled())
        desk.forget()
        self.assertEqual(community.windows(self.home), [])
        self.assertFalse(desk.search.isEnabled())

    def test_model_needs_explicit_paths_no_launch(self):
        with patch("subprocess.Popen", side_effect=AssertionError("spawned")):
            self.assertFalse(LocalModel(None, None).available)
            self.assertFalse(LocalModel(Path("remote.exe"), Path("model.gguf")).available)
            with self.assertRaises(RuntimeError):
                LocalModel(None, None).ask("test")

    def test_target_disappears_or_query_changes(self):
        from workbench.desktop import Desk

        thread = str(uuid.uuid4())
        community.bind(self.home, thread, self.root, "Only one")
        desk = Desk(self.home)
        self.addCleanup(desk.close)
        with (
            patch("workbench.community.current", return_value=(str(uuid.uuid4()), self.root)),
            patch("workbench.links.launch") as launch,
        ):
            desk.attach()
            launch.assert_not_called()
        desk.reload(thread)
        key = desk.context_key()
        desk.all.setChecked(True)
        desk.finish(key, "old result")
        self.assertNotIn("old result", desk.output.toPlainText())
