"""Deliver one operator-approved text over a private Codex stdio session."""

from contextlib import suppress
import json
from pathlib import Path
import queue
import re
import subprocess
import threading
import time

from agy import _env
from codex_source import _final_text, _rollout, latest_codex, lines
from . import __version__
from .native_source import local_file
from .codex_cli import executable
from .text import THREAD, keypath


def _check(result, thread, folder, *, first=False):
    row = result["thread"]
    if row["id"] != thread or keypath(row["cwd"]) != keypath(folder):
        raise RuntimeError("Codex 目标窗口或目录不匹配，本次未发送。")
    busy = any(
        obj.get(k)
        for obj in (result, row)
        for k in ("queuedMessages", "pendingMessages", "queuedTurns", "activeTurnId", "pendingInput")
    ) or any(item.get("status") == "inProgress" for item in row.get("turns") or ())
    status = row["status"]["type"]
    if busy or not (status == "idle" or (first and status == "notLoaded")):
        raise RuntimeError("Codex 原窗正在工作或有其他待处理消息，本次未发送。")


def _exchange(proc, thread, folder, prompt, stop):
    # The owner watches the deadline independently, including during a blocked write.
    def send(method, serial=None, **kwargs):
        if stop.is_set():
            raise RuntimeError("已停止等待，未自动重发。")
        packet = dict(method=method, params=kwargs)
        if serial:
            packet["id"] = serial
        proc.stdin.write(json.dumps(packet, ensure_ascii=False).encode("utf8") + b"\n")
        proc.stdin.flush()

    send("initialize", 1, clientInfo=dict(name="ogmi", title="OGMi", version=__version__))
    awaiting = 1
    started = turn = None
    for line in proc.stdout:
        if stop.is_set():
            break
        msg = json.loads(line)
        if "method" in msg and "id" in msg:
            raise RuntimeError("原窗口需要授权或补充输入，请在 Codex 核对。未代为批准。")
        if "id" in msg:
            if msg["id"] != awaiting or "error" in msg:
                raise RuntimeError("Codex 没有返回匹配的原窗回执，请检查原窗。未自动重发。")
            result = msg["result"]
            if awaiting == 1:
                send("initialized")
                send("thread/read", 2, threadId=thread, includeTurns=False)
            elif awaiting == 2:
                _check(result, thread, folder, first=True)
                send("thread/resume", 3, threadId=thread, excludeTurns=True)
            elif awaiting == 3:
                _check(result, thread, folder)
                # A restored thread may immediately consume a pre-existing queued message.
                if stop.wait(0.2):
                    break
                send("thread/read", 4, threadId=thread, includeTurns=False)
            elif awaiting == 4:
                _check(result, thread, folder)
                send(
                    "turn/start",
                    5,
                    threadId=thread,
                    input=[dict(type="text", text=prompt, text_elements=[])],
                )
            else:
                turn = result["turn"]["id"]
                if not turn or (started and started != turn):
                    raise RuntimeError("Codex 回合标识不一致，请核对原窗，未自动重发。")
            awaiting = awaiting + 1 if awaiting < 5 else None
            continue
        if msg.get("method") not in ("turn/started", "turn/completed"):
            continue
        params = msg["params"]
        if params.get("threadId") != thread:
            continue
        if awaiting and awaiting < 5:
            raise RuntimeError("Codex 原窗已有其他回合，本次未发送。")
        record = params["turn"]
        if msg["method"] == "turn/started":
            started = record["id"]
            if turn and turn != started:
                raise RuntimeError("Codex 原窗已进入其他回合。未自动重发。")
        elif turn and record["id"] == turn:
            if record["status"] == "completed":
                return "Codex 原窗本轮已结束，等待核对原稿和终稿。"
            raise RuntimeError("Codex 原窗未正常完成本轮，请核对权限或中断提示。未自动重发。")
    raise RuntimeError("未收到 Codex 本轮的完整回执。请检查原窗，未自动重发。")


def submit(thread, folder, prompt, *, cancel=None, timeout=420):
    """Only the selected existing thread may receive the prompt. Never enqueue or retry."""
    if not isinstance(thread, str) or not THREAD.fullmatch(thread):
        raise RuntimeError("未锁定完整的 Codex 窗口 ID，未提交。")
    if not isinstance(folder, (str, Path)) or not Path(folder).is_absolute() or not Path(folder).is_dir():
        raise RuntimeError("请核对 Codex 工作目录，未提交。")
    if (
        not isinstance(prompt, str)
        or len(prompt) > 160000
        or "\x00" in prompt
        or not re.match(r"OGMi 双窗互看 \[OGMi-[0-9a-f]{24}\]\r?\n", prompt)
    ):
        raise RuntimeError("OGMi 原稿标记或长度不正确，本次未发送。")
    if timeout <= 0 or (cancel is not None and cancel.is_set()):
        raise RuntimeError("已停止，本次未提交。")
    deadline = time.monotonic() + min(420, timeout)
    cli = executable()
    if time.monotonic() >= deadline or (cancel is not None and cancel.is_set()):
        raise RuntimeError("连接前已超时或停止，未提交。")
    try:
        proc = subprocess.Popen(
            [cli, "app-server", "--stdio"],
            cwd=folder,
            env=_env(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except PermissionError:
        raise RuntimeError("系统拒绝启动 Codex CLI。请核对程序和目录的访问权限，未提交。") from None
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        raise RuntimeError("已找到 Codex CLI，但启动失败。请核对安装和原窗目录，未提交。") from None

    done = queue.SimpleQueue()
    stop = threading.Event()

    def exchange():
        try:
            done.put(_exchange(proc, thread, folder, prompt, stop))
        except RuntimeError as error:
            done.put(error)
        except Exception:
            done.put(RuntimeError("Codex 原窗通信中断，请核对原窗。未自动重发。"))

    finished = False
    try:
        if cancel is not None and cancel.is_set():
            raise RuntimeError("已停止，本次未提交。")
        threading.Thread(target=exchange, daemon=True).start()
        while time.monotonic() < deadline:
            if cancel is not None and cancel.is_set():
                raise RuntimeError("已停止等待，先前提交的内容无法撤回。未自动重发。")
            try:
                result = done.get(timeout=max(0, min(0.2, deadline - time.monotonic())))
            except queue.Empty:
                continue
            finished = True
            if isinstance(result, RuntimeError):
                raise result
            return result
        raise RuntimeError("等待 Codex 原窗超时，请核对原窗。未自动重发。")
    finally:
        stop.set()
        # No daemon restart and no interruption by thread ID. We own this pipe only.
        with suppress(OSError, subprocess.SubprocessError):
            if finished:
                proc.stdin.close()
            else:
                proc.terminate()
        with suppress(OSError, subprocess.SubprocessError):
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=2)
        with suppress(OSError, ValueError):
            proc.stdout.close()


def receipt(bridge, marker, expected=None):
    """Accept a completed reply only if the *same turn* received this request."""
    if not isinstance(marker, str) or not re.fullmatch(r"OGMi-[0-9a-f]{24}", marker):
        raise RuntimeError("Codex 取阅标记无效。")
    try:
        current = latest_codex(
            bridge.workspace, bridge.thread, sessions=bridge.sessions, roots=bridge.roots, current=True
        )
        path = _rollout(bridge.sessions, bridge.thread, bridge.workspace)
        stamp = local_file(path)
        question = ""
        with lines(path) as stream:
            for step, line in enumerate(stream):
                row = json.loads(line)
                p = row["payload"]
                if row["type"] == "event_msg":
                    if p["type"] in ("task_started", "turn_aborted", "task_complete"):
                        question = ""
                    elif p["type"] == "user_message":
                        question = p.get("message") or ""
                elif row["type"] == "response_item" and p.get("type") == "message":
                    if p.get("role") == "user":
                        question = "\n".join(
                            x["text"] for x in p["content"] if x.get("type") == "input_text"
                        )
                    elif str(step) == current["step"]:
                        text = question.replace("\r\n", "\n").strip()
                        first = f"OGMi 双窗互看 [{marker}]"
                        matches = text.partition("\n")[0] == first
                        if expected is not None:
                            wanted = expected.replace("\r\n", "\n").strip()
                            matches = wanted.startswith(first + "\n") and wanted in text
                        if (
                            matches
                            and p.get("role") == "assistant"
                            and p.get("phase") == "final_answer"
                            and _final_text(p) == current["text"]
                            and stamp == local_file(path)
                        ):
                            return current
                        return None
    except (OSError, KeyError, ValueError, RuntimeError, TypeError, AttributeError, RecursionError):
        # A busy writer, partial data, or stale thread can never acknowledge the request.
        return None
    return None
