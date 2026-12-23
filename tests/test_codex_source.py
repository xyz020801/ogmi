import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "ogmi"))
from codex_source import latest_codex


THREAD = "00000000-0000-4000-8000-000000000001"
OTHER = "00000000-0000-4000-8000-000000000002"


def answer(text, **options):
    payload = dict(
        type="message",
        role="assistant",
        phase="final_answer",
        status="completed",
        content=[{"type": "output_text", "text": text}],
    )
    payload.update(options)
    return {"type": "response_item", "payload": payload}


class CodexSourceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.project = self.base / "项目 A"
        self.project.mkdir()
        self.sessions = self.base / "sessions"
        self.path = self.sessions / "2026" / "12" / "12" / f"rollout-2026-12-12T10-00-00-{THREAD}.jsonl"
        self.path.parent.mkdir(parents=True)
        self.meta = {"type": "session_meta", "payload": {"id": THREAD, "cwd": str(self.project)}}

    def write(self, *rows):
        self.path.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
        )

    def latest(self, thread=THREAD):
        return latest_codex(str(self.project), thread, sessions=self.sessions)

    def test_latest_complete_assistant_text_only(self):
        self.write(
            self.meta,
            answer("旧结论"),
            answer("新结论\n<oai-mem-citation>\n私有路径\n</oai-mem-citation>\n"),
            answer("用户输入", role="user"),
            answer("进度", phase="commentary"),
            answer("工具", type="function_call_output"),
            answer("未完成", status="in_progress"),
            {"type": "event_msg", "payload": {"type": "task_complete", "last_agent_message": "事件"}},
        )
        self.path.with_name(self.path.name.replace(THREAD, OTHER)).write_text("not json", encoding="utf-8")
        self.assertEqual(self.latest(), "新结论")

    def test_same_normalized_project_and_multiple_text_blocks(self):
        self.meta["payload"]["cwd"] = str(self.project / ".." / self.project.name)
        self.write(
            self.meta,
            answer(
                "",
                content=[
                    {"type": "output_text", "text": "第一段"},
                    {"type": "output_text", "text": "第二段"},
                ],
            ),
        )
        self.assertEqual(self.latest(THREAD.upper()), "第一段\n第二段")

    @unittest.skipUnless(os.name == "nt", "Windows 项目路径")
    def test_windows_extended_path_prefix_and_case(self):
        self.meta["payload"]["cwd"] = "\\\\?\\" + str(self.project).lower()
        self.write(self.meta, answer("确认"))
        self.assertEqual(self.latest(), "确认")

    def test_no_fallback_to_other_projects_thread_or_archive(self):
        self.write(self.meta, answer("不能泄露"))
        for thread in ("", "*", "../" + THREAD, THREAD[:8], OTHER):
            with self.subTest(thread=thread), self.assertRaisesRegex(RuntimeError, "[一-龥]"):
                self.latest(thread)
        for workspace in (str(self.base), str(self.project / "sub"), str(self.project) + "-copy", ""):
            with self.subTest(workspace=workspace), self.assertRaisesRegex(RuntimeError, "[一-龥]"):
                latest_codex(workspace, THREAD, sessions=self.sessions)
        self.path.rename(self.base / self.path.name)
        with self.assertRaisesRegex(RuntimeError, "[一-龥]"):
            self.latest()

    def test_reject_wrong_or_missing_metadata_and_no_final(self):
        for rows in (
            [answer("未验证")],
            [dict(self.meta, payload=dict(self.meta["payload"], id=OTHER)), answer("错线程")],
            [dict(self.meta, payload={"id": THREAD}), answer("无项目")],
            [
                self.meta,
                {"type": "turn_context", "payload": {"cwd": str(self.base)}},
                answer("已切换到其他项目"),
            ],
            [self.meta, answer("中间", phase="commentary")],
            [self.meta, answer("半截", status="incomplete")],
            [self.meta, answer(""), answer("  ")],
            [self.meta, answer("", content=[{"type": "input_text", "text": "问题"}])],
            [self.meta, answer("文字<oai-mem-citation>不完整")],
        ):
            self.write(*rows)
            with self.assertRaisesRegex(RuntimeError, "[一-龥]"):
                self.latest()

    def test_reject_two_rollouts_and_corrupt_tail(self):
        self.write(self.meta, answer("过期"))
        other = self.path.with_name(self.path.name.replace("10-00-00", "11-11-11"))
        other.write_bytes(self.path.read_bytes())
        with self.assertRaisesRegex(RuntimeError, "[一-龥]"):
            self.latest()
        other.unlink()
        with self.path.open("ab") as out:
            out.write(b'{"incomplete":"private')
        with self.assertRaisesRegex(RuntimeError, "[一-龥]") as caught:
            self.latest()
        self.assertNotIn("private", str(caught.exception))

    def test_permission_error_is_actionable_and_redacted(self):
        self.write(self.meta, answer("不能泄露"))
        with patch.object(Path, "open", side_effect=PermissionError("private")):
            with self.assertRaisesRegex(RuntimeError, "[一-龥]") as caught:
                self.latest()
            self.assertNotIn("private", str(caught.exception))

    def test_unreadable_date_partition_prevents_safe_disambiguation(self):
        self.write(self.meta, answer("不能泄露"))
        inaccessible = self.path.parent.with_name("11")
        inaccessible.mkdir()
        scan = os.scandir

        def limited(directory):
            if Path(directory) == inaccessible:
                raise PermissionError("private")
            return scan(directory)

        with patch("os.scandir", side_effect=limited):
            with self.assertRaisesRegex(RuntimeError, "[一-龥]"):
                self.latest()

    def test_refuse_link_outside_session_tree(self):
        self.write(self.meta, answer("不能泄露"))
        day = self.path.parent
        external = day.rename(self.base / "external")
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(external), str(day))
        else:
            day.symlink_to(external, target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError, "[一-龥]"):
            self.latest()


if __name__ == "__main__":
    unittest.main()
