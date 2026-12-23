import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/ogmi"))
from bridge import Bridge


ID = "12345678-1234-1234-1234-123456789001"


class Context(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.project = self.home / "repo"
        self.project.mkdir()
        self.b = Bridge(
            self.project,
            ID,
            home=self.home / "state",
            command=[sys.executable, "-I", str(Path(__file__).with_name("fake_agy.py").resolve())],
        )
        self.b.sessions = self.home / "sessions"
        self.p = self.b.sessions / "2026/12/03" / f"rollout-x-{ID}.jsonl"
        self.p.parent.mkdir(parents=True)
        self.p.write_text(
            json.dumps({"type": "session_meta", "payload": {"cwd": str(self.project), "id": ID}}) + "\n"
        )
        self.say("user", "看一下之前的讨论")
        self.say("assistant", "第一轮，api_key=TopSecretExample/abc")
        self.say("assistant", "第二轮，尚未跑完")

    def say(self, role, text):
        with self.p.open("a", encoding="utf8") as f:
            f.write(
                json.dumps(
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
                + "\n"
            )
