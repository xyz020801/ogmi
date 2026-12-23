"""Explicit, thread-bound image selection. Never resolve a path from message text."""

import base64
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import re
import stat
import tempfile
from urllib.parse import unquote, urlsplit

from PIL import Image, ImageOps

from .effective_history import EffectiveHistory
from .window_history import _request

MAX_COUNT = 6
MAX_FILE = 16 * 1024 * 1024
MAX_PIXELS = 24_000_000
MAX_TOTAL = 32 * 1024 * 1024
_FORMATS = {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "webp": "WEBP"}
_CLIPBOARD = re.compile(
    r"codex-clipboard-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.(?:png|jpe?g|webp)", re.I
)


def check_batch(images):
    if len(images) > MAX_COUNT or sum(map(len, images.values())) > MAX_TOTAL:
        raise RuntimeError("每次最多附带 6 张图，合计最多 32 MiB。请减少选择。")


def _file(path, clipboard):
    # Check lexical boundaries before even probing existence. Never open UNC paths,
    # streams, hard links or redirected attachments.
    path = Path(path)
    ext = path.suffix.lower()[1:]
    if (
        not path.is_absolute()
        or path.anchor.startswith(("//", "\\\\"))
        or any(":" in p or p == ".." for p in path.parts[1:])
        or ext not in _FORMATS
        or (
            clipboard
            and (path.parent != Path(tempfile.gettempdir()) or not _CLIPBOARD.fullmatch(path.name))
        )
    ):
        raise RuntimeError("图片不在允许的附件范围。请重新选择本地图片。")
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or path.resolve(strict=True) != path
    ):
        raise RuntimeError("图片路径包含链接或重定向。请重新选择本地图片。")
    if info.st_size > MAX_FILE:
        raise RuntimeError("单张图片最多 16 MiB。")
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise RuntimeError("图片来源发生变化，请重新预览。")
        raw = stream.read(MAX_FILE + 1)
    if len(raw) != info.st_size:
        raise RuntimeError("图片内容发生变化，请重新预览。")
    return raw, _FORMATS[ext]


def _attachment(part):
    url = part.get("image_url") or part.get("path")
    if isinstance(url, dict):
        url = url.get("url")
    if not isinstance(url, str) or not url:
        raise RuntimeError("原图不可用，请重新选择本地图片。")
    if url.startswith("data:"):
        header, _, body = url.partition(",")
        match = re.fullmatch(r"data:image/(png|jpe?g|webp);base64", header, re.I)
        if not match:
            raise RuntimeError("只支持 PNG、JPEG、WebP 静态图。")
        if len(body) > ((MAX_FILE + 2) // 3) * 4:
            raise RuntimeError("单张图片最多 16 MiB。")
        return base64.b64decode(body, validate=True), _FORMATS[match[1].lower()]
    if url.startswith("file:"):
        parts = urlsplit(url)
        if parts.netloc or parts.query or parts.fragment:
            raise ValueError
        url = re.sub(r"^/(?=[a-zA-Z]:/)", "", unquote(parts.path))
    return _file(url, clipboard=True)


def _inspect(raw, fmt, preview):
    if len(raw) > MAX_FILE:
        raise RuntimeError("单张图片最多 16 MiB。")
    # Pillow accepts extra trailing bytes. Do not forward unrelated bytes with an image.
    if (
        (fmt == "PNG" and not raw.endswith(b"\x00\x00\x00\x00IEND\xaeB\x60\x82"))
        or (fmt == "JPEG" and not raw.endswith(b"\xff\xd9"))
        or (fmt == "WEBP" and int.from_bytes(raw[4:8], "little") + 8 != len(raw))
    ):
        raise ValueError
    with Image.open(BytesIO(raw), formats=[fmt]) as image:
        if image.width * image.height > MAX_PIXELS or getattr(image, "is_animated", False):
            raise RuntimeError("仅支持 2400 万像素以内的静态图。")
        image.verify()
    with Image.open(BytesIO(raw), formats=[fmt]) as image:
        image.load()
        width, height = image.size
        out = BytesIO()
        if preview:
            image.thumbnail((180, 132))
            thumb = ImageOps.exif_transpose(image).convert("RGBA")
            thumb.info.clear()
            thumb.save(out, "PNG")
    return dict(width=width, height=height, size=len(raw), thumbnail=out.getvalue())


_INVALID = (OSError, ValueError, TypeError, SyntaxError, OverflowError, Image.DecompressionBombError)


def _scan(bridge, wanted=None):
    branch = EffectiveHistory(bridge)
    # Appending to the active file is fine. Replacing a segment, changing branch,
    # changing order or editing an attachment invalidates the selected IDs.
    scope = [(str(s.path), s.revision[:2]) for s in branch.segments]
    rows = []
    for ordinal, event in enumerate(branch.events()):
        payload = event["payload"]
        if (
            event["type"] != "response_item"
            or payload.get("type") != "message"
            or payload.get("status", "completed") != "completed"
            or payload.get("role") != "user"
        ):
            continue
        parts = payload.get("content", [])
        attachments = [p for p in parts if isinstance(p, dict) and p.get("type") == "input_image"]
        if not attachments:
            continue
        texts = [p for p in parts if isinstance(p, dict) and p.get("type") in ("input_text", "output_text")]
        if texts and not _request(texts):
            raw_text = "\n".join(p["text"] for p in texts).strip()
            header, marker, question = raw_text.partition("## My request:")
            if raw_text and not (
                header.startswith("# Files mentioned by the user:") and marker and not question.strip()
            ):
                continue
        for index, part in enumerate(attachments, 1):
            identity = sha256(repr((scope, ordinal, index)).encode())
            row = dict(index=index, thumbnail=b"", at=event.get("timestamp", ""), error="")
            label = f"附件 {len(rows) + 1}"
            try:
                raw, fmt = _attachment(part)
                identity.update(raw)
                if wanted is None or identity.hexdigest() in wanted:
                    row.update(_inspect(raw, fmt, wanted is None))
                    label += f" · {fmt} · {row['width']} × {row['height']}"
                    if wanted is not None:
                        row.update(raw=raw, ext=fmt.lower().replace("jpeg", "jpg"))
            except _INVALID:
                row["error"] = "原图已丢失、损坏或格式不符，请重新选择图片。"
            except RuntimeError as error:
                row["error"] = str(error)
            row.update(id=identity.hexdigest(), label=label)
            rows.append(row)
    return rows


def candidates(bridge):
    """Return local previews only after verifying the entire active branch."""
    return _scan(bridge)


def pick(bridge, ids):
    """Return the selected originals in preview order. Reject stale or missing selections."""
    if not ids:
        return {}
    if len(ids) > MAX_COUNT or len(set(ids)) != len(ids):
        raise RuntimeError("请选择最多 6 张不同的原图。")
    selected = {r["id"]: r for r in _scan(bridge, set(ids)) if r["id"] in ids}
    files = {}
    for i, key in enumerate(ids, 1):
        if key not in selected:
            raise RuntimeError("原图或所属窗口已变化，请重新预览。")
        row = selected[key]
        if row["error"]:
            raise RuntimeError(row["error"])
        files[f"images/image-{i:03}.{row['ext']}"] = row["raw"]
    check_batch(files)
    return files


def pick_paths(paths):
    """Only for explicit local file picker results, never for paths found in text."""
    files = {}
    for i, path in enumerate(paths, 1):
        try:
            raw, fmt = _file(path, clipboard=False)
            _inspect(raw, fmt, False)
        except _INVALID:
            raise RuntimeError("所选原图不可用或格式不符，请重新选择。") from None
        files[f"images/local-{i:03}.{fmt.lower().replace('jpeg', 'jpg')}"] = raw
        check_batch(files)
    return files
