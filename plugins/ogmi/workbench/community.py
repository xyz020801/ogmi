"""Explicit thread bindings. No global scanning or activity observers."""

import sqlite3
import time
from pathlib import Path
from contextlib import closing

from .store import Store
from .text import THREAD, keypath, moment, normal, one


def windows(home):
    return Store(home).rows(
        "SELECT s.external,s.folder,s.project,s.title,p.title AS label FROM sessions s "
        "JOIN projects p ON p.id=s.project WHERE s.present AND p.enabled AND NOT s.hidden "
        "AND s.provider='codex' ORDER BY s.updated DESC"
    )


def bind(home, thread, folder, title=""):
    if not THREAD.fullmatch(thread):
        raise RuntimeError("请在目标 Codex 窗口内打开 OGMi。")
    folder = Path(folder).resolve(strict=True)
    if not folder.is_dir() or folder.drive.startswith("\\\\"):
        raise RuntimeError("请选择本地目录。")
    s = Store(home)
    ref = "codex:" + thread
    existing = s.rows("SELECT folder,project FROM sessions WHERE ref=?", (ref,))
    if existing:
        if keypath(existing[0]["folder"]) != keypath(folder):
            raise RuntimeError("原窗口目录已变化，未重新绑定。")
        s.write("UPDATE sessions SET present=1,updated=? WHERE ref=?", (time.time(), ref))
        return existing[0]["project"]
    pid = s.add_project(folder, folder.name or "Local")
    with s.db(immediate=True) as db:
        db.execute(
            "INSERT INTO sessions(ref,external,project,folder,title,present,warning,provider,cursor,updated,status)"
            " VALUES(?,?,?,?,?,1,'','codex','{}',?,'unknown')",
            (ref, thread, pid, str(folder), one(title, 75) or "Codex · " + thread[:8], time.time()),
        )
    return pid


def current(home):
    """An explicit hotkey press may resolve this one focused thread, never a guessed recent one."""
    from .directory import current_route

    root = Path.home() / ".codex"
    thread = current_route(root)
    if not thread:
        return None
    try:
        state = max(root.glob("state_*.sqlite"), key=lambda f: f.stat().st_mtime_ns)
        with closing(sqlite3.connect(state.as_uri() + "?mode=ro", uri=True, timeout=0.5)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            rows = db.execute(
                "SELECT cwd,title FROM threads WHERE id=? AND archived=0 "
                "AND source NOT LIKE '%subagent%' LIMIT 2",
                (thread,),
            ).fetchall()
        if len(rows) != 1 or current_route(root) != thread:
            return None
        folder, title = rows[0]
        folder = Path(normal(folder))
        if (
            not folder.is_absolute()
            or folder.drive.startswith("\\\\")
            or folder.resolve(strict=True) != folder
        ):
            return None
        bind(home, thread, folder, title or "")
        return thread, folder
    except (ValueError, RuntimeError, OSError, sqlite3.Error):
        return None


def receive(home, thread, workspace):
    store = Store(home)
    folder = keypath(Path(workspace).resolve())
    with store.db(immediate=True) as db:
        session = db.execute("SELECT folder FROM sessions WHERE ref=?", ("codex:" + thread,)).fetchone()
        if session and keypath(session[0]) != folder:
            raise RuntimeError("当前项目与交接来源不一致。")
        item = db.execute(
            """SELECT id,text,at FROM deliveries WHERE ref=? AND consumed=0 AND (owner=? OR owner IS NULL)
                        ORDER BY id LIMIT 1""",
            ("codex:" + thread, folder),
        ).fetchone()
        if not item:
            raise RuntimeError("当前对话没有待取回的 OGMi 交接。")
        db.execute("UPDATE deliveries SET consumed=1 WHERE id=?", (item["id"],))
        pending = db.execute(
            "SELECT count(*) FROM deliveries WHERE ref=? AND consumed=0 AND (owner=? OR owner IS NULL)",
            ("codex:" + thread, folder),
        ).fetchone()[0]
        return {
            "answer": item["text"],
            "source": "Gemini",
            "received": moment(item["at"]),
            "remaining": pending,
        }
