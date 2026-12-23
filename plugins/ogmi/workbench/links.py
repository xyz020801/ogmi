"""Only explicit navigation. No simulated keyboard input or writes to provider state."""

import os
import subprocess
import sys
from pathlib import Path

from .text import THREAD, keypath


def jump(thread):
    if not THREAD.fullmatch(thread):
        return False
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    return QDesktopServices.openUrl(QUrl("codex://threads/" + thread))


def launch(action, *, folder=None, thread=None, collapsed=False):
    if action not in ("desk", "desktop", "window", "quick"):
        raise ValueError("入口不可用。")
    root = Path(__file__).resolve().parents[1]
    exe = Path(sys.executable).with_name("pythonw.exe")
    args = [
        str(exe if exe.is_file() else sys.executable),
        "-E",
        "-s",
        "-B",
        "-X",
        "utf8",
        str(root / "ogmi.py"),
        action,
    ]
    env = os.environ.copy()
    if action == "window":
        if not folder or not THREAD.fullmatch(thread or ""):
            raise ValueError("没有指定完整的对话。")
        env["CODEX_THREAD_ID"] = thread
    elif action == "desk" and thread and THREAD.fullmatch(thread):
        args.extend(["--focus", thread])
    if collapsed:
        args.append("--collapsed")
    return subprocess.Popen(
        args,
        env=env,
        cwd=folder or root,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def deliver(home, thread, answer, folder=None):
    import time

    from .store import Store

    if not THREAD.fullmatch(thread):
        raise ValueError("未绑定 Codex 对话。")
    store = Store(home)
    owner = keypath(Path(folder).resolve()) if folder else None
    store.write(
        "INSERT INTO deliveries (ref,text,at,owner) VALUES (?,?,?,?)",
        ("codex:" + thread, answer, time.time(), owner),
    )
    return jump(thread)
