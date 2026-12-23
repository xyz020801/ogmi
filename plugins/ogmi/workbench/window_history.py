"""Prepare a selection of the paired Codex conversation."""

import json
from pathlib import Path
import re
import stat
import sys
from urllib.parse import unquote

import codex_source as source
from .review_files import IGNORED, PRIVATE, checked_folder
from .text import PATHS, SECRET, UUID, clean, human
from .effective_history import EffectiveHistory, Incomplete


_AUTOMATIC = re.compile(
    r"(?i)^(?:OGMi 双窗互看 \[OGMi-|Automation(?: ID)?:|<(?:automation|plugin|codex_delegation)\b)"
)
_INJECTED = re.compile(r"(?i)^<(?:system|developer|app-context|permissions|skill|tools?|agent_message)\b")
_IMAGES = re.compile(
    r"(?is)<image\b[^>]*>.*?(?:</image>|$)|</?im(?:age|g)\b[^>]*>|"
    r"!\[[^\]\n]*\]\([^\n)]*\)|data:image/[^\s)]+"
)
PRIVATE_NAME = re.compile(r"(?i)(?:private|(?:^|[_.-])keys?(?:[_.-]|$)|密码|凭证|密钥|私密|保密)")
_AUTH = re.compile(
    r"""(?i)\b(?:authorization|token|password|passwd|secret|api[_-]?key|密钥|口令|密码)["']?\s*[:=：]\s*"""
    r"""(?:(?:basic|bearer)\s+)?(?:"[^"\n]*"|'[^'\n]*'|[^\s"',;，。；]+)"""
)
# PATHS also hides fenced blocks and everything after a local path. In a full
# transcript keep the formatting, the code and any limitations after the path.
_PERSONAL = re.compile(
    r"""(?i)(?:https?://[^\s<>"'\x60，。；、）)]+|"""
    r"""(?:(?<![a-z0-9])/?[a-z]:[/\\]|\\\\|/(?:home|data|users|mnt|tmp|var|root)/)"""
    r"""(?:[^\n<>"'\x60，。；、：）):]*[/\\])?[^\s<>"'\x60，。；、：）)\]]*|"""
    r"""\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b|\b(?:\d{1,3}\.){3}\d{1,3}\b)"""
)
_OPAQUE = re.compile(r"\b[A-Za-z0-9+/=_-]{32,}\b")
_SKIP = IGNORED - {"output", "outputs"}
_DOC = re.compile(
    r"(?i)\[(?P<label>[^\[\]\n]*)\]\(<?(?P<link>[^<>)\n]+?\.(?:md|txt))(?:[#?][^)\n>]*)?>?\)"
    r"|[\x60\"「“](?P<quoted>[^\"\n\x60」”]+?\.(?:md|txt))[\x60\"」”]"
    r"|(?<![^\s(\[<，。；、：:])(?P<bare>(?:/?[a-z]:[/\\][^\n<>「」\x60，。；、]*?|"
    r"[^\s\[\]()<>\"\x60「」，。；、：]+?)\.(?:md|txt))(?=$|[\s)\]>#，。；、：])"
)


def _relative(match, root):
    raw = unquote(match["link"] or match["quoted"] or match["bare"]).replace("\\", "/")
    if raw.startswith("//") or "://" in raw or re.search(r"[\x00-\x1f]", raw):
        return ""
    if re.match(r"^/[a-zA-Z]:/", raw):
        raw = raw[1:]
    path = Path(raw)
    if path.anchor and (not path.is_absolute() or not path.is_relative_to(root)):
        return ""
    rel = path.relative_to(root) if path.is_absolute() else path
    if SECRET.search(rel.as_posix()) or UUID.search(rel.as_posix()):
        return ""
    if rel.suffix.lower() not in (".md", ".txt") or any(
        x.startswith(".") or ":" in x or x.lower() in _SKIP or PRIVATE.search(x) or PRIVATE_NAME.search(x)
        for x in rel.parts
    ):
        return ""
    return rel.as_posix()


def _visible_field(text):
    # A private tail on a quoted answer must not swallow the following comment or question.
    text = re.sub(r":codex-annotation\{[^{}\n]*\}", "", text)
    text = clean(_AUTH.sub("〔凭据已隐藏〕", text), sys.maxsize)
    return _IMAGES.sub("", text).strip()


def export_text(text, root):
    # Convert in-project references before redacting the remaining machine paths.
    def document(match):
        rel = _relative(match, root)
        if not rel:
            return "〔文档路径已省略〕"
        if match["link"]:
            label = match["label"]
            if PATHS.search(label):
                label = Path(rel).name
            return f"[{label}]({rel})"
        return f"\x60{rel}\x60" if match["quoted"] or " " in rel else rel

    text = _visible_field(text)
    # A project document path can be longer than an opaque ID. Apply that
    # heuristic only to non-document spans, retaining the actual privacy rules.
    pieces = []
    start = 0
    for match in _DOC.finditer(text):
        pieces.append(_OPAQUE.sub("〔标识已隐藏〕", text[start : match.start()]))
        pieces.append(document(match))
        start = match.end()
    pieces.append(_OPAQUE.sub("〔标识已隐藏〕", text[start:]))
    return _PERSONAL.sub("〔已省略〕", UUID.sub("〔ID〕", "".join(pieces))).strip()


_ANNOTATION_FIELDS = (("text", "选段（引自先前回复）"), ("annotation", "用户批注"))


def has_annotation(text):
    """Count a rendered user message once, even when it includes several selections."""
    return bool(text) and any(text.startswith(f"#### {label} ") for _, label in _ANNOTATION_FIELDS)


def _annotations(header, *, brief=False, user_only=False):
    """Read only selected text and its comment. IDs, offsets and wrapper instructions stay local."""
    match = re.search(r"<response-annotations>(.*)</response-annotations>", header, re.S)
    if not match:
        return []
    try:
        items = json.loads(match[1])
    except (ValueError, RecursionError):
        return []
    if not isinstance(items, list):
        return []
    sections = []
    for number, item in enumerate(items, 1):
        if not isinstance(item, dict):
            continue
        for field, label in _ANNOTATION_FIELDS:
            if user_only and field == "text":
                continue
            raw = item.get(field)
            # Older clients named the same comment "comment". Never duplicate it.
            if field == "annotation" and (not isinstance(raw, str) or not raw.strip()):
                raw = item.get("comment")
            if not isinstance(raw, str):
                continue
            value = _visible_field(raw)
            if value and human(value) and not _INJECTED.match(value) and not _AUTOMATIC.match(value):
                if brief and field == "text" and len(value) > 80:
                    value = value[:80] + "…"
                sections.append(f"#### {label} {number}\n\n{value}")
    return sections


def _request(parts, *, brief=False, user_only=False):
    text = "\n".join(
        part["text"] for part in parts if part.get("type") in ("input_text", "output_text")
    ).strip()
    sections = []
    if text.startswith(("# Files mentioned by the user:", "# Response annotations:", "# Selected text")):
        # Only a real heading separates the request. A quoted selection may mention this literal.
        header, *request = re.split(r"(?m)^## My request:", text, maxsplit=1)
        text = request[0].strip() if request else ""
        if "# Response annotations:" in header:
            sections = _annotations(header, brief=brief, user_only=user_only)
    if _AUTOMATIC.match(text):
        return None
    if text and (not human(text) or _INJECTED.match(text)):
        return ""
    if sections:
        if text:
            sections.append(f"#### 用户原问题\n\n{text}")
        return "\n\n".join(sections)
    return text


def _project(branch, folder, latest):
    rows = []
    final = None
    # A resumed leaf may start with a reply to an inherited automatic request.
    # Only use the fast path after establishing the local user / automation state.
    automatic = None if branch.leaf_only and branch.inherited else False
    for row in branch.events():
        payload = row["payload"]
        if (
            row["type"] != "response_item"
            or payload.get("type") != "message"
            or payload.get("status", "completed") != "completed"
        ):
            continue
        role = payload.get("role")
        if role == "user":
            text = _request(payload["content"])
            if text is None:
                automatic = True
                continue
            if not text:
                continue
            automatic = False
            if latest:
                continue
        elif role == "assistant" and payload.get("phase") == "final_answer" and automatic is False:
            role = "answer"
            parts = [p for p in payload["content"] if p.get("type") not in ("input_image", "output_image")]
            text = source._final_text({**payload, "content": parts})
        else:
            continue
        at = row.get("timestamp") or ""
        if latest:
            if text:
                final = text, at
        elif text := export_text(text, folder):
            rows.append(dict(role=role, text=text, at=at))
    if latest and final and (text := export_text(final[0], folder)):
        rows.append(dict(role="answer", text=text, at=final[1]))
    return rows


def snapshot(bridge, *, latest=False):
    """Return a visible transcript plus the exact source revision used for preview."""
    folder = Path(bridge.review_folder() if hasattr(bridge, "review_folder") else bridge.workspace)
    try:
        branch = EffectiveHistory(bridge, leaf_only=latest)
        rows = _project(branch, folder, latest)
        if latest and not rows and branch.inherited:
            branch = EffectiveHistory(bridge)
            rows = _project(branch, folder, True)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise Incomplete("无法解析问答记录") from None
    if not rows:
        if latest:
            raise RuntimeError("本窗口还没有完整的 Codex 回复。")
        raise RuntimeError("本窗口暂无可带入的用户消息或完整回复。")
    return rows, branch


def history(bridge):
    return snapshot(bridge)[0]


def compose(rows, scope, recent=3):
    """Use a complete reply as the turn boundary, keeping consecutive user corrections together."""
    if not rows or scope not in ("full", "recent", "latest", "plan"):
        raise RuntimeError("请选择有效的窗口对话内容和范围。")
    if any(
        not isinstance(r, dict)
        or r.get("role") not in ("user", "answer")
        or not isinstance(r.get("text"), str)
        for r in rows
    ):
        raise RuntimeError("选中的窗口消息格式异常。")
    stops = [0] + [i + 1 for i, r in enumerate(rows) if r["role"] == "answer"]
    if scope == "latest":
        if not stops[-1]:
            raise RuntimeError("本窗口还没有完整的 Codex 回复。")
        return rows[stops[-1] - 1]["text"]
    if scope == "recent":
        if type(recent) is not int or recent < 1:
            raise RuntimeError("请选择正整数轮次。")
        if stops[-1] < len(rows):
            stops.append(len(rows))
        rows = rows[stops[max(0, len(stops) - recent - 1)] :]
    if scope != "plan":
        return _messages(rows)
    sections = [
        "# 本窗方案复核材料",
        "以下是历史对话。Codex 提案不代表用户已确认，旧答复可能已被后续要求替代。请指出分歧及尚待验证项。",
    ]
    start = stops[-2] if len(stops) > 1 else 0
    if stops[-1]:
        sections.extend(["## 最近一轮问题与完整回复", _messages(rows[start : stops[-1]])])
    if stops[-1] < len(rows):
        sections.extend(["## 用户后续要求（未答）", _messages(rows[stops[-1] :])])
    previous = rows[:start]
    goals = [row for row in previous if row["role"] == "user"]
    if goals:
        sections.extend(["## 历次用户目标与纠偏（按时间顺序）", _messages(goals)])
    excerpts = [row["text"] for row in previous if row["role"] == "answer"]
    if excerpts:
        sections.append("## 早期 Codex 回复摘录（按时间顺序，长回复仅保留首尾）")
        sections.extend(x if len(x) <= 500 else x[:300] + "\n[…中略…]\n" + x[-200:] for x in excerpts)
    return "\n\n".join(sections)


def _messages(rows):
    names = {"user": "用户", "answer": "Codex 终稿"}
    return "\n\n".join(f"### {names[row['role']]}\n\n{row['text']}" for row in rows)


def references(rows, folder):
    """Return existing, explicitly mentioned project documents, without reading their contents."""
    root = Path(checked_folder(folder))
    found = {}
    for row in rows:
        if row.get("role") not in ("user", "answer"):
            continue
        for match in _DOC.finditer(row["text"]):
            rel = _relative(match, root)
            path = root / rel
            if not rel or path in found:
                continue
            try:
                if path.resolve(strict=True) != path:
                    continue
                info = path.stat()
                if (
                    stat.S_ISREG(info.st_mode)
                    and info.st_nlink == 1
                    and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                ):
                    found[path] = rel
            except (OSError, ValueError, RuntimeError):
                continue
    return list(found.values())
