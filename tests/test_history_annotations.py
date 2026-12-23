"""Synthetic Codex selection wrappers. Never read live rollouts."""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "ogmi"))
from workbench import window_history
from workbench.window_history import _request, export_text


def annotated(items, question=""):
    data = items if isinstance(items, str) else json.dumps(items, ensure_ascii=False)
    return (
        "\n# Response annotations:\nInternal instructions to mark selections.\n"
        f"<response-annotations>\n{data}\n</response-annotations>\n\n## My request:\n{question}"
    )


def visible(text):
    value = _request([dict(type="input_text", text=text)])
    return export_text(value, Path.cwd()) if value else value


class Annotations(unittest.TestCase):
    def test_count_visible_annotation_messages_once_each(self):
        messages = [
            annotated([{"text": "选中内容"}, {"text": "第二处选中内容", "comment": "需复核"}]),
            annotated([{"comment": "有一处疑问"}], "请看此处"),
            annotated([{"id": "internal-only"}], "普通问题"),
            annotated("broken JSON", "普通问题"),
            "本条没有引用",
        ]
        self.assertEqual(
            [window_history.has_annotation(visible(m)) for m in messages], [True, True, False, False, False]
        )

    def test_selection_with_source_offsets_and_separate_question(self):
        for with_content in (False, True):
            offsets = {"startOffset": 15, "endOffset": 615}
            source = dict(
                **offsets, bodyOffsets=offsets, messageId="msg_DO_NOT_EXPORT", turnId="turn_hidden"
            )
            if with_content:
                source["contentOffsets"] = offsets
            selection = "先核对边界。\n" * 400 + "这句来自之前的回复。"
            question = "这段判断还成立吗？\n请指出依据。"
            item = dict(id="annotation_DO_NOT_EXPORT", text=selection, source=source)
            with self.subTest(with_content=with_content):
                value = visible(annotated([item], question))
                self.assertIn(selection, value)
                self.assertIn(question, value)
                self.assertIn("选段", value)
                self.assertIn("用户原问题", value)
                for private in (
                    "Internal instructions",
                    "response-annotations",
                    "DO_NOT_EXPORT",
                    "turn_hidden",
                    "Offset",
                ):
                    self.assertNotIn(private, value)

    def test_comments_stay_paired_with_their_selections_even_without_extra_question(self):
        items = [dict(text="旧判断甲", comment="甲要复核"), dict(text="旧判断乙", comment="乙已过时")]
        value = visible(annotated(items))
        self.assertEqual(value.count("用户批注"), 2)
        self.assertNotIn("用户原问题", value)
        pairs = ["旧判断甲", "甲要复核", "旧判断乙", "乙已过时"]
        self.assertTrue(all(a in value for a in pairs))
        self.assertEqual([value.index(x) for x in pairs], sorted(value.index(x) for x in pairs))

    def test_private_tail_in_one_field_cannot_erase_later_comments_or_user_question(self):
        items = [
            dict(
                text="选段正文\n<oai-mem-citation>private-tail</oai-mem-citation>",
                comment="重看此处 password=private-pass",
            ),
            dict(
                text="代码位置 C:/example/private-root/source.py，需验证",
                comment="意见二\n<environment_context>private-env</environment_context>",
            ),
        ]
        value = visible(annotated(items, "仍需回答。 token=" + repr("private-key")))
        for expected in ("选段正文", "重看此处", "需验证", "意见二", "仍需回答"):
            self.assertIn(expected, value)
        for private in ("private-", "oai-mem-citation", "environment_context"):
            self.assertNotIn(private, value)

    def test_request_marker_in_json_is_quoted_and_never_splits_the_wrapper(self):
        row = dict(text="引用 ## My request: 这行格式", comment="保留这一处", id="hidden-source-id")
        value = visible(annotated([row], "只解释这处。"))
        self.assertIn("引用 ## My request: 这行格式", value)
        self.assertIn("保留这一处", value)
        self.assertIn("只解释这处。", value)
        self.assertNotIn("hidden-source-id", value)
        self.assertNotIn("</response-annotations>", value)

    def test_malformed_metadata_is_not_forwarded_or_mistaken_for_user_text(self):
        for items in (
            '[{"text":"private-broken"',
            {"text": "private-top-level"},
            [None, {"text": ["private-list"]}],
        ):
            with self.subTest(items=items):
                self.assertEqual(visible(annotated(items, "保留要求")), "保留要求")
        self.assertEqual(visible(annotated([], "Automation: 定时检查")), None)
        self.assertEqual(visible(annotated([dict(text="人工选段")], "<subagent_notification>内部")), "")
        self.assertEqual(visible("普通纠正内容"), "普通纠正内容")

    def test_generated_annotation_directives_are_not_visible_content(self):
        answer = (
            '第一点 :codex-annotation{index="1" id="private-id"}，第二点 :codex-annotation{index="2"}。'
        )
        value = export_text(answer, Path.cwd())
        self.assertIn("第一点", value)
        self.assertIn("第二点", value)
        self.assertNotIn("codex-annotation", value)
        self.assertNotIn("private-id", value)
