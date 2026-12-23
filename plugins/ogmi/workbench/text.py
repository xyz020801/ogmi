"""Minimize text at ingestion and again at export boundaries."""

from __future__ import annotations

import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

CN = timezone(timedelta(hours=8))
THREAD = re.compile(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}\Z")
SECRET = re.compile(
    r"(?i)(?:sk-[\w-]{8,}|github_pat_[\w-]{16,}|AIza[\w-]{35}|xox[baprs]-[\w-]{10,}|gh[pousr]_[\w-]{8,}|AKIA[A-Z0-9]{12,}|Bearer\s+[\w./+=-]+)"
    r"|(?:api[_-]?key|(?:authorization|auth[_-]?token)|password|passwd|access[_-]?token|refresh[_-]?token|secret|密钥|口令|密码)"
    r"""["']?\s*[:=：]\s*["']?[^\s"',;]+"""
    r"|(?:cookie|set-cookie)\s*[:=][^\r\n]+|\bBasic\s+[a-z0-9+/=]{10,}"
    r"|\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}"
    r"""|\btoken["']?\s*[:=：]\s*["']?[a-z0-9._/+=-]{6,}"""
    r"|(?:https?|ssh|postgres(?:ql)?|mysql|mongodb|ftp)://[^\s/@]*:[^\s/@]+@[^\s]+"
)
PRIVATE = re.compile(
    r"(?is)<oai-mem-citation>.*|<environment_context>.*?</environment_context>|"
    r"<system-reminder>.*?</system-reminder>|<INSTRUCTIONS>.*?</INSTRUCTIONS>|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*"
)
PATHS = re.compile(
    r"(?im)(?:\b[a-z]:[\\/]|\\\\|/(?:home|data|users|mnt|tmp)/)[^\n]+|"
    r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b|\b(?:\d{1,3}\.){3}\d{1,3}\b|"
    r"https?://\S+|```.*?```",
    re.S,
)
UUID = re.compile(r"(?i)\b[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\b")


def normal(value):
    name = os.fspath(value)
    if name.startswith("\\\\?\\UNC\\"):
        return "\\\\" + name[8:]
    return name.removeprefix("\\\\?\\")


def location(value):
    return str(Path(normal(value)).expanduser().resolve())


def keypath(value):
    return os.path.normcase(os.path.normpath(normal(value)))


def clean(value, limit=3000):
    if not isinstance(value, str):
        return ""
    value = PRIVATE.sub("", value).strip().replace("\x00", "")
    value = SECRET.sub("〔凭据已隐藏〕", value)
    return value if len(value) <= limit else value[: limit - 1] + "…"


def outbound(text, limit=2400):
    safe = clean(text, 50000)
    safe = UUID.sub("〔ID〕", PATHS.sub("〔已省略〕", safe))
    safe = re.sub(r"(?i)\b[A-Za-z0-9+/=_-]{32,}\b", "〔标识已隐藏〕", safe)
    return clean(safe, limit)


def one(value, limit=120):
    return clean(" ".join(clean(value, 5000).split()), limit)


def readable(value, limit=155):
    """Never let a code fence, table or diagram become the summary of a project."""
    text = re.sub(r"(?s)(?:```|~~~).*?(?:```|~~~|$)", " ", value or "")
    text = re.sub(r"(?i)\[([^\]\n]{1,150})\]\([^\n]*?\)", r"\1", text)
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if (
            not line
            or re.search(r"[\u2500-\u257f]", line)
            or line.count("|") >= 2
            or line.startswith(("# Files mentioned", "# Response annotations", "# Selected text"))
        ):
            continue
        line = re.sub(r"^\s*(?:#{1,6}|[*+>-]|\d+[\.、])\s+", "", line)
        line = re.sub(r"\*\*|__|`|<[^>]+>", "", line)
        line = re.sub(r"(?:[a-zA-Z]:[/\\]|https?://)\S+", "", line)
        if line.strip() and line.strip() not in ("My request:", "---", "***"):
            lines.append(line.strip())
    text = "  ".join(lines)
    if len(text) > limit:
        good = max(text.rfind(s, 0, limit) for s in "。！？")
        if good >= limit * 0.36:
            text = text[: good + 1]
    return one(text, limit)


def progress_only(card, limit=155):
    """Avoid repeating the action and blocker in all three sections."""
    raw = readable(card.get("recent", ""), max(450, limit))
    items = re.split(r"(?<=[。！？])", raw)
    keep = [
        x
        for x in items
        if x.strip()
        and not re.match(r"\s*(?:下一步|接下来|建议先|后续需要|还需(?:要)?验证|尚未验证|待确认|仍需)", x)
    ]
    return readable("".join(keep) or raw, limit)


def human(value):
    value = value.strip()
    if value.startswith(
        (
            "# AGENTS.md instructions",
            "<environment_context>",
            "<subagent_notification>",
            "<turn_aborted>",
            "<send_user_message_question_reply>",
            "<user_instructions>",
        )
    ):
        return ""
    if value.startswith("# Response annotations:"):
        value = value.partition("## My request:")[2]
    return clean(value, 1800)


def stamp(raw=None):
    if isinstance(raw, (int, float)):
        return raw / 1000 if raw > 10**11 else raw
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):
        return 0


def local(at=None):
    return datetime.fromtimestamp(time.time() if at is None else at, CN)


def moment(at):
    return local(at).strftime("%m/%d %H:%M") if at else "暂无时间"


def elapsed(at, now=None):
    if not at:
        return "暂无时间"
    age = int((time.time() if now is None else now) - at)
    if age < 0:
        return moment(at)
    for seconds, label in [(86400, "天"), (3600, "小时"), (60, "分钟")]:
        if age >= seconds:
            return f"{age // seconds} {label}前"
    return "刚刚"
