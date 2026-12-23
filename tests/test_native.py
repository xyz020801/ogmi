"""Route a Codex conversation without relying on the newest AGY tab or directory name."""

import json
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/ogmi"))
from bridge import Bridge
from workbench.store import Store


import os, io, ogmi
from contextlib import redirect_stdout, redirect_stderr


class NativeCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.old = self.root / "启动目录"
        self.new = self.root / "新 实现"
        self.old.mkdir()
        self.new.mkdir()
        (self.old / "legacy.ts").write_text("old project", encoding="utf8")
        (self.new / "panel.ts").write_text("new project", encoding="utf8")
        (self.new / "handoff.md").write_text("只在新实现中的进度", encoding="utf8")
        self.s = Store(self.root / "ogmi")
        self.pid = self.s.add_project(self.old, "翼面实验")
        self.s.write(
            "insert into project_links(project,external,folder,position,roots) values(?,?,?,0,'[]')",
            (self.pid, "codex-p", str(self.old)),
        )
        self.ids = [str(uuid.uuid4()) for _ in range(2)]
        for tid in self.ids:
            self.s.write(
                """INSERT INTO sessions(ref,external,project,folder,title,present,warning,provider,cursor)
            VALUES(?,?,?,?,?,1,'','codex','{}')""",
                ("codex:" + tid, tid, self.pid, str(self.old), "01- 合成测试"),
            )
            folder = self.root / ".codex/sessions/2026/12/12"
            folder.mkdir(exist_ok=True, parents=True)
            path = folder / f"rollout-x-{tid}.jsonl"
            content = [dict(type="session_meta", payload=dict(id=tid, cwd=str(self.old)))]
            for role, body in [("user", "检查取样"), ("assistant", "见 handoff.md")]:
                content.append(
                    dict(
                        type="response_item",
                        payload=dict(
                            type="message",
                            role=role,
                            phase="final_answer",
                            content=[dict(type="output_text", text=body)],
                        ),
                    )
                )
            path.write_text("".join(json.dumps(x) + "\n" for x in content), encoding="utf8")
        provider = patch("bridge.ask_agy", return_value=("synthetic-conversation", "Test answer"))
        provider.start()
        self.addCleanup(provider.stop)
        self.b = self.pair()

    def pair(self, n=0):
        b = Bridge(self.old, self.ids[n], home=self.s.home)
        b.sessions = self.root / ".codex/sessions"
        return b

    def run_cli(self, args, cid=None):
        out = io.StringIO()
        with (
            # Rebuilding the Windows process environment deletes inherited empty
            # values. Replace only the mapping consulted by this in-process CLI.
            patch.object(os, "environ", {**os.environ, "CODEX_THREAD_ID": cid or self.b.thread}),
            redirect_stdout(out),
            redirect_stderr(out),
        ):
            try:
                rc = ogmi.main(args, home=self.s.home, workspace=self.old, command=["unused"])
            except SystemExit as exc:
                rc = exc.code
        return rc, out.getvalue()
