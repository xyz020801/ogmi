"""Attachment provenance and opt-in transfer on synthetic Codex branches only."""

import base64
from io import BytesIO
from pathlib import Path
import unittest
from unittest.mock import patch

from PIL import Image
import test_context as fixture
import test_effective_history as branches
from test_window_history import message
from workbench import research_images as images


def raster(color, kind="PNG"):
    output = BytesIO()
    Image.new("RGB", (350, 180), color).save(output, kind)
    return output.getvalue()


def data(raw, fmt="png"):
    return "data:image/" + fmt + ";base64," + base64.b64encode(raw).decode("ascii")


def attachments(*parts, role="user", question="看一下这些图。", **options):
    row = message(role, question, at="2026-12-21T11:00:00Z", **options)
    for img in parts:
        if isinstance(img, bytes):
            img = dict(type="input_image", image_url=data(img))
        row["payload"]["content"].append(img)
    return row


class Images(unittest.TestCase):
    setUp = fixture.Context.setUp
    say = fixture.Context.say

    def add(self, *entries):
        with self.p.open("ab") as f:
            f.write(branches.encode(entries))

    def test_selection_uses_only_approved_original_bytes_and_preserves_order(self):
        red, blue, yellow = raster("red"), raster("blue", "JPEG"), raster("yellow")
        self.add(
            attachments(red, dict(type="input_image", image_url=data(blue, "jpeg"))),
            attachments(yellow, question=""),
        )
        first, second, third = images.candidates(self.b)
        self.assertTrue(all(not r["error"] for r in (first, second, third)))
        self.assertEqual([r["index"] for r in (first, second, third)], [1, 2, 1])
        self.assertEqual((first["width"], first["height"], first["size"]), (350, 180, len(red)))
        self.assertIn("350", first["label"])
        with Image.open(BytesIO(first["thumbnail"])) as thumb:
            self.assertEqual(thumb.format, "PNG")
            self.assertLess(thumb.width, 350)
        self.assertEqual(images.pick(self.b, []), {})
        self.say("assistant", "并发工作不影响已预览图片。")
        sent = images.pick(self.b, [third["id"], second["id"]])
        self.assertEqual(sent, {"images/image-001.png": yellow, "images/image-002.jpg": blue})
        self.assertNotIn(red, sent.values())
        with self.assertRaises(RuntimeError):
            images.pick(self.b, [first["id"], first["id"]])

    def test_image_only_codex_upload_with_files_wrapper(self):
        sample = raster("red")
        self.add(
            attachments(
                sample, question="# Files mentioned by the user:\nImage attachment: true\n## My request:\n"
            )
        )
        [row] = images.candidates(self.b)
        self.assertEqual(list(images.pick(self.b, [row["id"]]).values()), [sample])

    def test_user_attachments_only_no_text_following_or_hidden_tool_content(self):
        raw = raster("blue")
        uri = data(raw)
        self.add(
            attachments(raw, role="assistant"),
            attachments(raw, role="developer"),
            attachments(raw, status="in_progress"),
            attachments(raw, question="<codex_delegation>自动转发"),
            attachments(raw, question="# AGENTS.md instructions\n秘密"),
            attachments(dict(type="output_image", image_url=uri)),
            attachments(question=f'<image path="C:/private.png">![x]({uri})</image>'),
            dict(type="response_item", payload=dict(type="function_call_output", output=uri)),
        )
        self.assertEqual(images.candidates(self.b), [])

    def test_malformed_or_nonlocal_images_are_visible_failures_not_implicit_text_only(self):
        raw = raster("red")
        sources = (
            "https://invalid.example/secret.png",
            "file://network/secret.png",
            "data:image/png;base64,not-a-png%%",
            data(b"not an image"),
            data(raw, "jpeg"),
            data(raw + b"private note"),
            data(b"<svg/>", "svg"),
        )
        self.add(attachments(*(dict(type="input_image", image_url=s) for s in sources)))
        rows = images.candidates(self.b)
        self.assertEqual(len(rows), len(sources))
        for r in rows:
            self.assertTrue(r["error"])
            self.assertFalse(r["thumbnail"])
            self.assertNotRegex(str(r), "secret.png|invalid.example|private note")
            with self.assertRaises(RuntimeError):
                images.pick(self.b, [r["id"]])

    def test_structured_clipboard_file_is_revalidated_and_never_inferred_from_text(self):
        name = "codex-clipboard-12345678-1234-1234-1234-123456789001.png"
        good, outside = self.home / name, self.project / name
        good.write_bytes(raster("green"))
        outside.write_bytes(raster("blue"))
        self.add(
            attachments(question=f'请读文件 <image path="{good}"></image>'),
            attachments(dict(type="input_image", path=str(good))),
            attachments(dict(type="input_image", image_url=str(outside))),
            attachments(dict(type="input_image", image_url=str(self.project / ".." / name))),
        )
        with patch("tempfile.gettempdir", return_value=str(self.home)):
            valid, *rejected = images.candidates(self.b)
            self.assertEqual(len(rejected), 2)
            self.assertTrue(all(r["error"] for r in rejected))
            chosen = [valid["id"]]
            self.assertEqual(list(images.pick(self.b, chosen).values()), [good.read_bytes()])
            good.write_bytes(raster("red"))
            with self.assertRaisesRegex(RuntimeError, "重新预览"):
                images.pick(self.b, chosen)
            good.unlink()
            good.hardlink_to(outside)
            self.assertTrue(images.candidates(self.b)[0]["error"])

    def test_explicit_picker_validates_local_file_kind_and_no_extra_files(self):
        selected, other = self.project / "设计.png", self.project / "另一个.png"
        raw = raster("navy")
        selected.write_bytes(raw)
        other.write_bytes(raster("blue"))
        self.assertEqual(images.pick_paths([selected]), {"images/local-001.png": raw})
        selected.write_bytes(b"not an image")
        with self.assertRaises(RuntimeError):
            images.pick_paths([selected])
        selected.unlink()
        selected.hardlink_to(other)
        with self.assertRaises(RuntimeError):
            images.pick_paths([other])
        with self.assertRaises(RuntimeError):
            images.pick_paths([Path("relative.png")])

    def test_batch_caps_and_dimensions(self):
        self.add(attachments(raster("red")))
        with patch.object(images, "MAX_PIXELS", 64):
            self.assertTrue(images.candidates(self.b)[0]["error"])
        with self.assertRaises(RuntimeError):
            images.check_batch({str(i): b"abc" for i in range(7)})
        with patch.object(images, "MAX_TOTAL", 4), self.assertRaises(RuntimeError):
            images.check_batch({"1": b"abc", "2": b"abc"})


class ImageBranch(unittest.TestCase):
    setUp = branches.Branches.setUp
    meta = branches.Branches.meta
    say = branches.Branches.say
    activate = branches.Branches.activate

    def test_reject_switched_branch_even_if_same_image_is_inherited(self):
        raw = raster("green")
        self.a.append(attachments(raw))
        self.p.write_bytes(branches.encode(self.a + [attachments(raster("red"))]))
        edge = branches.edge(fixture.ID, self.a)
        self.leaf.write_bytes(branches.encode([self.meta(edge)]))
        self.fork.write_bytes(branches.encode([self.meta(edge), attachments(raster("blue"))]))
        [item] = images.candidates(self.b)
        self.assertEqual(list(images.pick(self.b, [item["id"]]).values()), [raw])
        self.activate(self.fork)
        with self.assertRaisesRegex(RuntimeError, "重新预览"):
            images.pick(self.b, [item["id"]])
