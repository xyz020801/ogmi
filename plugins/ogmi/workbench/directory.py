"""Local Codex Desktop identity. Read structured metadata only, never prompts or global history."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3

from .text import THREAD, keypath, normal


def _db(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.4)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def settings(home, keys):
    """Owner-scoped rows must agree. A stale route is never replaced by a recent timestamp."""
    path = Path(home) / ".codex-global-state.sqlite"
    if not path.is_file():
        return {}
    with closing(_db(path)) as db:
        data = {}
        for key, value in db.execute(
            "SELECT key,value FROM settings WHERE key IN (" + ",".join("?" for _ in keys) + ")", keys
        ):
            parsed = json.loads(value)
            if key in data and parsed != data[key]:
                raise ValueError("无法确定当前 Codex 账号")
            data[key] = parsed
        return data


def side_parent(home, thread, folder=None):
    """A restored tab can still mention a deleted, promoted, or reattached side chat."""
    try:
        latest = max(Path(home).glob("state_*.sqlite"), key=lambda p: p.stat().st_mtime)
        with closing(_db(latest)) as db:
            row = db.execute(
                "SELECT attached_thread_parent_id,cwd,rollout_path FROM threads WHERE id=? AND archived=0",
                (thread,),
            ).fetchone()
        if not row or not row[0]:
            return None
        if folder is not None:
            # A warm workbench entry may outlive this side chat's working directory or rollout.
            path = Path(normal(row["rollout_path"]).removesuffix(".zst"))
            if (
                keypath(row["cwd"]) != keypath(folder)
                or not path.is_relative_to(Path(home) / "sessions")
                or path.suffix != ".jsonl"
                or not path.stem.split("_", 1)[0].endswith("-" + thread)
            ):
                return None
            actual = path if path.is_file() else Path(str(path) + ".zst")
            if actual.resolve(strict=True) != actual or not actual.is_file():
                return None
        return row[0]
    except (sqlite3.Error, ValueError, OSError, RuntimeError, TypeError):
        return None


def current_route(home):
    try:
        route = settings(home, ["desktop-last-route-v1"]).get("desktop-last-route-v1", {})
        match = re.fullmatch(r"/local/([a-f0-9-]+)(?:[/?#].*)?", route.get("route", ""), re.I)
        if match and THREAD.fullmatch(match[1]):
            main = match[1]
            key = "thread-tab-routes-v1:" + main
            layout = settings(home, [key]).get(key) or {}
            topology = layout.get("topology") or {}
            right = topology.get("right") or {}
            if topology.get("focusArea") == "right" and right.get("open"):
                active = right.get("activeTabId")
                tabs = [t for t in layout.get("routes", []) if t.get("tabId") == active]
                if not active or len(tabs) != 1:
                    return ""
                tab = tabs[0]
                if tab.get("kind") != "local-side-chat":
                    # A focused document may belong to the main thread. An unknown chat never does.
                    return "" if "chat" in str(tab.get("kind")) or active.startswith("sidechat:") else main
                params = tab.get("params") or {}
                side = params.get("conversationId", "")
                if (
                    params.get("attached") is True
                    and params.get("hostId") == "local"
                    and params.get("sourceConversationId") == main
                    and THREAD.fullmatch(side)
                    and side != main
                    and (not active.startswith("sidechat:") or active == "sidechat:" + side)
                    and side_parent(home, side) == main
                ):
                    return side
                return ""
            return main
    except (sqlite3.Error, ValueError, OSError, TypeError, AttributeError):
        pass
    return ""
