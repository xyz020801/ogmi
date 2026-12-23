"""Shared consent checks and identifiers for the community edition."""

from datetime import datetime
import hashlib
import json
from .text import CN, SECRET, PRIVATE


def identifier(*fields):
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def stamp():
    return datetime.now(CN).isoformat(timespec="seconds")


def safe(text):
    if not isinstance(text, str) or not text.strip() or "\x00" in text:
        raise RuntimeError("请保留至少一段可见正文。")
    if SECRET.search(text) or PRIVATE.search(text):
        raise RuntimeError("检测到疑似凭据或私有元数据，请删改后重新预览。")
    return text
