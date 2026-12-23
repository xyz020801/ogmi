"""Local Codex skill CLI and independent Windows shortcut entry point."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from agy import find_agy
from bridge import Bridge, HOME, MAX_CHARS
from workbench import community, consult, materials

HERE = Path(__file__).resolve().parent


def _pythonw(home):
    venv = HERE.parents[1] / ".venv"
    if not (venv / "Scripts/pythonw.exe").is_file():
        marker = home / "bubble-venv.txt"
        if not marker.is_file():
            raise RuntimeError("未安装气泡环境，请运行 OGMi Community 下的 install.ps1。")
        venv = Path(marker.read_text(encoding="utf-8-sig").strip())
    exe = venv / "Scripts/pythonw.exe"
    if not exe.is_absolute() or not exe.is_file():
        raise RuntimeError("气泡的 Python 环境已移动，请重新运行 install.ps1。")
    return str(exe)


def _open(b, home, action="window", focus=""):
    # Pythonw has no console. Signal actual Qt window readiness before reporting success.
    import tempfile

    if Path(home).resolve() != Path(HOME).resolve():
        raise RuntimeError("不能在独立测试目录启动个人桌面窗口。")
    home.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=home, prefix="open-") as d:
        ready = Path(d) / "ready"
        proc = subprocess.Popen(
            [
                _pythonw(home),
                "-E",
                "-s",
                "-B",
                "-X",
                "utf8",
                str(HERE / "ogmi.py"),
                action,
                *(["--mode", b.mode] if b is not None and action == "window" else []),
                "--ready",
                str(ready),
            ]
            + (["--focus", focus] if focus else []),
            cwd=b.workspace if b else HERE,
            env=dict(os.environ, CODEX_THREAD_ID=b.thread) if b is not None and b.thread else None,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        limit = time.monotonic() + 15
        while time.monotonic() < limit:
            if ready.exists() and (value := ready.read_text(encoding="utf-8")):
                if value in ("opened", "shown", "deferred"):
                    if b is None:
                        return {"window": value, "entry": action}
                    return {"window": value, "project": b.label, "thread": b.thread}
                raise RuntimeError(value)
            if proc.poll() is not None:
                break
            time.sleep(0.1)
        raise RuntimeError("未收到窗口的启动回执，请检查本机图形环境。")


def _window(b, ready, collapsed=False, focus=""):
    from PySide6.QtCore import QTimer, QLockFile, Qt
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from bubble import QApplication, Bubble
    from workbench.team_window import ProgressWindow

    if focus and not re.fullmatch(r"team-[0-9a-f]{32}", focus):
        raise ValueError("只能打开本窗的协作轮次。")
    run = focus.removeprefix("team-")

    app = QApplication.instance() or QApplication([])
    name = "ogmi-community-" + b.pair
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.UserAccessOption)
    # Windows can host several servers with a common pipe name. Use a per-pair
    # owner lock before listening so re-opening always finds the original window.
    lock = QLockFile(str(b.folder / "window.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        if run:
            progress = ProgressWindow(b, None)
            try:
                status = progress.show(run)
                if ready:
                    ready.write_text(status, encoding="utf-8")
                # If a legacy bubble has no progress listener, this process owns only the dialog.
                return app.exec() if progress.dialog is not None else 0
            finally:
                progress.close()
        client = QLocalSocket()
        client.connectToServer(name)
        if not client.waitForConnected(1200) or not client.waitForReadyRead(2000):
            raise RuntimeError("该气泡正在启动，请稍后再试。")
        if ready:
            ready.write_text("shown", encoding="utf-8")
        return 0

    if not server.listen(name):
        raise RuntimeError("无法在本机启动气泡通信。")
    bubble = Bubble(b)
    bubble.closed.connect(app.quit, Qt.QueuedConnection)
    # Bubble switches to its private research DB. The pair's team listener must
    # still use the same pipe key as an external "team start" sender.
    progress = ProgressWindow(getattr(b, "commission", None) or b, bubble)

    def show_existing():
        peer = server.nextPendingConnection()
        target = app.activeModalWidget()
        if target is None:
            bubble.expand()
            bubble.show()
            target = bubble
        target.raise_()
        target.activateWindow()
        peer.write(b"shown")
        peer.disconnectFromServer()
        peer.deleteLater()

    server.newConnection.connect(show_existing)
    if collapsed and not run:
        bubble.collapse()
    bubble.show()
    try:
        status = progress.show(run) if run else "shown"
        if ready:

            def notify():
                if ready.parent.exists():
                    ready.write_text("deferred" if status == "deferred" else "opened", encoding="utf-8")

            QTimer.singleShot(0, notify)
        return app.exec()
    finally:
        progress.close()


def _question():
    text = sys.stdin.read(MAX_CHARS + 3).removesuffix("\n").removesuffix("\r")
    if not text.strip() or len(text) > MAX_CHARS:
        raise ValueError("请输入 1 到 32,000 个字符。")
    return text


def _dispatch_error(bridge, error):
    metrics = bridge.metrics if bridge is not None else {}
    if metrics.get("dispatch_state") or metrics.get("init") is not None or metrics.get("first") is not None:
        return f"Gemini 请求失败或中断。{error} 请查看本轮回执，未自动重发。"
    return f"Gemini 未发起。{error} 请在原对话核对配对与材料，未自动重发。"


def main(argv=None, *, home=HOME, workspace=None, command=None):
    parser = argparse.ArgumentParser(description="OGMi Community · Codex + Gemini")
    parser.add_argument(
        "action",
        choices=(
            "open",
            "window",
            "desktop",
            "desk",
            "workbench",
            "team",
            "receive",
            "ask",
            "latest",
            "reset",
            "status",
        ),
    )
    parser.add_argument("operation", nargs="?")
    parser.add_argument("--run", help="本窗口的协作标识")
    parser.add_argument("--lead", choices=("astra", "neon", "user"), default="astra")
    parser.add_argument("--informed", action="store_true", help="已看过对方观点或已有倾向")
    parser.add_argument("--user-confirmed", action="store_true", help="用户明确表态后记录决定")
    parser.add_argument("--revision", help="上一页返回的版本标识")
    parser.add_argument("--ready", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--focus", default="", help=argparse.SUPPRESS)
    parser.add_argument("--collapsed", action="store_true")
    parser.add_argument("--mode", choices=tuple(consult.MODES), help="默认深度审查 Neon High，可选 quick")
    parser.add_argument("--tray", action="store_true")
    args = parser.parse_args(argv)
    if args.action != "team" and (args.operation or args.run or args.informed or args.user_confirmed):
        parser.error("协作参数只用于 team")
    args.mode = args.mode or consult.DEFAULT_MODE
    ready = args.ready
    if ready and (
        args.action not in ("window", "desk", "quick")
        or ready.name != "ready"
        or ready.parent.resolve().parent != home.resolve()
        or not ready.parent.name.startswith("open-")
        or ready.exists()
        or ready.is_symlink()
    ):
        parser.error("无效的窗口回执路径")
    b = None
    try:
        action = args.action
        if action in ("desktop", "desk"):
            from workbench.desktop import run

            return run(home, ready=ready, tray_only=args.tray)
        if action == "workbench":
            print(json.dumps(_open(None, home, "desk"), ensure_ascii=False))
            return 0
        thread = os.environ.get("CODEX_THREAD_ID", "")
        from workbench.review_files import codex_origin

        workspace = codex_origin(home, thread, workspace or Path.cwd())
        community.bind(home, thread, workspace)
        gui = action == "window"
        b = Bridge(
            workspace or Path.cwd(), thread, home=home, command=command, source="bubble" if gui else "codex"
        )
        b.select_mode(args.mode)
        if gui:
            return _window(b, ready, args.collapsed, args.focus)
        if action == "team":
            from workbench.team import Team, dispatch

            team = Team(b)
            needs_body = args.operation in (
                "start",
                "own",
                "critique",
                "repair-review",
                "repair",
                "recall",
                "accept",
                "replace",
                "reopen",
            ) or (args.operation == "merge" and args.run and team.state(args.run)["lead"] == "astra")
            body = sys.stdin.read(MAX_CHARS + 1).strip() if needs_body else ""
            if len(body) > MAX_CHARS:
                raise ValueError("正文过长。")
            result = dispatch(team, args, body)
            if args.operation == "start" and result.pop("new_round", False):
                # The round must already be committed: the UI re-reads it through its own connection.
                try:
                    shown = _open(b, home, focus="team-" + result["run"])
                    result["progress_window"] = shown["window"]
                except (RuntimeError, OSError, ValueError, ImportError, subprocess.SubprocessError):
                    result.update(
                        progress_window="unavailable",
                        warning="本轮已建立，未能自动打开协作进度。可在本窗按 Ctrl + Alt + G 查看，无需重新发起。",
                    )
        elif action == "open":
            result = _open(b, home)
        elif action == "receive":
            result = community.receive(home, thread, workspace)
        elif action == "latest":
            result = b.latest()
        elif action == "reset":
            b.reset()
            result = {"reset": True}
        elif action == "ask":
            from workbench.codex_notice import Notice

            text = _question()
            started = time.monotonic()
            notice = Notice(b, text, lambda: _open(b, home))
            try:
                answer = b.ask(text, notice=notice)
            finally:
                notice.close()
            receipt = materials.description(b.metrics)
            if progress := materials.progress(b.metrics):
                receipt += "  ·  " + progress
            result = {
                **notice.outcome,
                "dispatch_state": "completed",
                "conversation": b.conversation,
                "delivery": receipt,
                "model": b.model,
                "source": "Gemini",
                "mode": b.mode,
                "metrics": b.metrics,
                "elapsed": round(time.monotonic() - started, 3),
                "answer": answer,
            }
        else:
            pending = b.codex_pending()
            result = {
                "community": True,
                "dispatch_state": (
                    pending["metrics"].get("dispatch_state", "preparing") if pending else "idle"
                ),
                "dispatch_id": pending["id"] if pending else None,
                "model": b.model,
                "agy": bool(find_agy()) if not command else "fixture",
                "turns": len(b.history()),
                "live_check": False,
            }
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (RuntimeError, OSError, ImportError, ValueError) as error:
        message = "本地文件或环境不可用，请运行 doctor.ps1。" if isinstance(error, OSError) else str(error)
        if args.action == "ask":
            message = _dispatch_error(b, message)
        if ready and ready.parent.exists():
            ready.write_text(message, encoding="utf-8")
        elif sys.stderr is not None:
            print(message, file=sys.stderr)
        elif os.name == "nt":
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, "OGMi", 16)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
