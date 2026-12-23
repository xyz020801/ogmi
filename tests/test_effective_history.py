"""Synthetic, indexed sessions. Byte cuts are local, ordinals include all ancestor headers."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import unittest

import test_context as fixture
from test_context import ID
from test_window_history import message
from workbench import window_history as history

MID, LEAF, FORK = [ID[:-1] + n for n in "234"]


def encode(rows):
    return b"".join((json.dumps(r, ensure_ascii=False) + "\r\n").encode() for r in rows)


def edge(parent, lines, inherited=0):
    return dict(
        thread_id=parent, end_ordinal_exclusive=inherited + len(lines), end_byte_offset=len(encode(lines))
    )


class Branches(unittest.TestCase):
    say = fixture.Context.say

    def setUp(self):
        fixture.Context.setUp(self)
        self.db = self.home / "state_5.sqlite"
        self.mid, self.leaf, self.fork = [
            self.p.with_name(self.p.stem + "_" + key + ".jsonl") for key in (MID, LEAF, FORK)
        ]
        self.a = [
            self.meta(),
            message("user", "出发点 🐉", "2026-11-20"),
            message("assistant", "前文", "2026-11-21"),
            {"type": "event_msg", "payload": {"type": "task_complete"}},
        ]
        self.b1 = [
            self.meta(edge(ID, self.a)),
            {"type": "compacted", "payload": {"message": "隐藏摘要"}},
            message("user", "逐次修正"),
            message("user", "逐次修正"),
            message("assistant", "中段结论", "2026-10-20"),
        ]
        self.c = [
            self.meta(edge(MID, self.b1, len(self.a))),
            message("user", "末段要求", "2026-09-01"),
            message("assistant", "末段答复", "2026-09-02"),
        ]
        self.p.write_bytes(encode(self.a + [message("user", "放弃的请求")]))
        self.mid.write_bytes(
            encode(self.b1 + [message("assistant", "废弃回答"), message("assistant", "另一废弃回答")])
        )
        self.leaf.write_bytes(encode(self.c))
        self.fork.write_bytes(encode([self.meta(edge(ID, self.a)), message("assistant", "另一个分支")]))
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("CREATE TABLE threads(id,title,cwd,updated_at,archived,rollout_path,source)")
            db.execute(
                "INSERT INTO threads VALUES(?,?,?,0,0,?,?)",
                (ID, "标题", str(self.project), str(self.leaf), "vscode"),
            )

    def meta(self, base=None):
        data = dict(id=ID, session_id=ID, cwd=str(self.project), source="vscode", thread_source="user")
        if base:
            data["history_base"] = base
        return dict(type="session_meta", payload=data)

    def activate(self, p):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE threads SET rollout_path=?", (str(p),))

    def test_chain_respects_physical_id_byte_prefix_cumulative_count_and_event_order(self):
        self.assertEqual(
            [x["text"] for x in history.history(self.b)],
            ["出发点 🐉", "前文", "逐次修正", "逐次修正", "中段结论", "末段要求", "末段答复"],
        )
        from workbench.effective_history import EffectiveHistory

        branch = EffectiveHistory(self.b)
        self.assertEqual(len(list(branch.events())), len(self.a + self.b1 + self.c))

    def test_compressed_parent_uses_uncompressed_bytes_and_does_not_read_invalid_tail(self):
        import zstandard

        data = encode(self.b1) + b'{"unreadable":'
        Path(str(self.mid) + ".zst").write_bytes(zstandard.ZstdCompressor().compress(data))
        self.mid.unlink()
        self.assertIn("中段结论", "\n".join(x["text"] for x in history.history(self.b)))

    def test_automation_inherited_from_parent_and_delegated_instructions_are_private(self):
        self.b1[1:1] = [
            message("assistant", "自动执行回执"),
            message("user", "<codex_delegation>内部任务</codex_delegation>"),
            message("assistant", "代办回执"),
        ]
        self.rebuild(self.a + [message("user", "Automation: 例行检查")])
        text = "\n".join(x["text"] for x in history.history(self.b))
        self.assertNotRegex(text, "例行检查|回执|内部任务|codex_delegation")
        self.assertIn("中段结论", text)

    def test_parent_with_different_account_or_redirect_is_not_a_valid_source(self):
        a = [self.meta()] + self.a[1:]
        a[0]["payload"]["creator_account_id"] = "other"
        self.rebuild(a)
        with self.assertRaisesRegex(RuntimeError, "历史不完整"):
            history.history(self.b)
        self.rebuild(self.a)
        (self.home / "external").hardlink_to(self.p)
        with self.assertRaisesRegex(RuntimeError, "历史不完整"):
            history.history(self.b)

    def rebuild(self, a):
        b = [self.meta(edge(ID, a))] + self.b1[1:]
        self.p.write_bytes(encode(a))
        self.mid.write_bytes(encode(b))
        self.leaf.write_bytes(encode([self.meta(edge(MID, b, len(a)))] + self.c[1:]))
