"""Scope and current evidence for a single Gemini request. No polling, project edits or cloud calls."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tomllib

MODES = {"quick": "快速咨询", "deep": "深度审查"}
DEFAULT_MODE = "deep"
DEEP_LIMIT = 420
REMIND = 180
VERSION = re.compile(r"[vV]?\d+(?:\.\d+){1,3}(?:[-+][a-zA-Z0-9.-]{1,35})?")


def model_for(mode):
    if mode not in MODES:
        raise ValueError("请选择快速咨询或深度审查。")
    if mode == "quick":
        return (
            os.environ.get("OGMI_COMMUNITY_GEMINI_QUICK_MODEL")
            or os.environ.get("OGMI_COMMUNITY_GEMINI_MODEL")
            or "gemini-4-neon-low"
        )
    return (
        os.environ.get("OGMI_COMMUNITY_GEMINI_DEEP_MODEL")
        or os.environ.get("OGMI_COMMUNITY_GEMINI_MODEL")
        or "gemini-4-neon-high"
    )


def _metadata(root, relative):
    path = root / relative
    try:
        if not path.is_file() or path.resolve() != path or path.stat().st_size > 262144:
            return ""
        raw = path.read_text(encoding="utf-8-sig")
        version = (tomllib.loads(raw)["project"] if relative.endswith(".toml") else json.loads(raw))[
            "version"
        ]
        if isinstance(version, str) and VERSION.fullmatch(version):
            return version
    except (KeyError, TypeError, ValueError, RuntimeError, OSError):
        pass
    return ""


def target(bridge, folder):
    root = Path(folder)
    ogmi = _metadata(root, "plugins/ogmi/.codex-plugin/plugin.json")
    version = ogmi or _metadata(root, "pyproject.toml") or _metadata(root, "package.json")
    name = bridge.label + " " + bridge.title
    needs_v3 = bool(
        re.search("ogmi", name, re.I) and re.search(r"(?<![a-z0-9])v[\s.-]*3(?!\d)", name, re.I)
    )
    warning = ""
    if needs_v3 and not ogmi.lstrip("vV").startswith("3."):
        warning = (
            f"此窗口需要 OGMi V3，当前目录版本 {version or '未知'}。请在「配对与目录」选择 V3 代码目录。"
        )
    return dict(version=version, ogmi=bool(ogmi), warning=warning)


def suggested(home):
    try:
        root = Path((Path(home) / "bubble-venv.txt").read_text(encoding="utf-8-sig").strip()).parent
        if root.is_absolute() and _metadata(root, "plugins/ogmi/.codex-plugin/plugin.json").startswith(
            "3."
        ):
            return root
    except OSError:
        pass
    return None
