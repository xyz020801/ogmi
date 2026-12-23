"""One explicitly addressed Google Antigravity turn over NDJSON stdin/stdout."""

from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import threading
import time

DEFAULT_MODEL = "gemini-4-neon-high"
SETTINGS = {
    "toolPermission": "request-review",
    "allowNonWorkspaceAccess": False,
    "permissions": {
        "allow": [],
        "deny": [
            "read_file(*)",
            "write_file(*)",
            "command(*)",
            "mcp(*)",
            "read_url(*)",
            "execute_url(*)",
            "download_url(*)",
        ],
    },
}
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,159}\Z")


def find_agy():
    local = Path.home() / "AppData/Local/agy/bin/agy.exe"
    if os.name == "nt" and local.is_file():
        return str(local)
    path = shutil.which("agy")
    if not path or Path(path).resolve().parent == Path.cwd().resolve():
        raise RuntimeError("未找到 agy，请先安装 Google Antigravity CLI。")
    return path


def _env():
    allowed = {
        "SYSTEMROOT",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "HOMEDRIVE",
        "HOMEPATH",
        "PATH",
        "PATHEXT",
        "COMSPEC",
        "TEMP",
        "TMP",
        "HOME",
        "WINDIR",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "ALL_PROXY",
        "LANG",
        "USERNAME",
        "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS",
    }
    return {k: v for k, v in os.environ.items() if k.upper() in allowed}


def _error(diagnostic):
    text = diagnostic.lower()
    if any(
        x in text
        for x in ("unauthenticated", "login", "not logged", "sign in", "unauthorized", "invalid_grant")
    ):
        return RuntimeError("AGY 登录失效，请在终端运行 agy login 后再试。")
    if any(x in text for x in ("quota", "rate limit", "resource_exhausted", "429")):
        return RuntimeError("Google 额度不足或已限流，本次未自动重试。")
    if "model" in text and ("unknown" in text or "not found" in text or "invalid" in text):
        return RuntimeError("指定的 Gemini 模型不可用，请用 agy models 核对模型名。")
    if "trust" in text:
        return RuntimeError("AGY 未信任独立工作目录，请检查 AGY 工作区设置。")
    return RuntimeError("AGY 未成功完成本轮，请检查登录、模型权限和网络。未自动重试。")


def _read(pipe, events, kind):
    try:
        for line in iter(pipe.readline, b""):
            events.put((kind, line))
    finally:
        events.put((kind, None))


def _read_path(step, *, completed_image=False):
    """An AGY DONE event may still contain a tool error. A read need not cover the whole file."""
    if step.get("step_type") != "tool" or step.get("state") != "DONE":
        return None
    info = step.get("tool_info")
    if not isinstance(info, dict):
        return None
    for record in (step, info):
        if record.get("error") is not None or record.get("status") not in (None, "SUCCESS"):
            return None
    name = step.get("tool_name")
    if name not in ("read_file", "view_file") or info.get("name") != name:
        return None
    params, output = info.get("parameters"), info.get("output")
    if not isinstance(params, dict) or (
        not completed_image and (not isinstance(output, str) or not output.strip())
    ):
        return None
    raw = params.get("Path" if name == "read_file" else "AbsolutePath")
    # Never resolve a tool-supplied path on disk. Match against the absolute paths above.
    return Path(raw) if isinstance(raw, str) else None


def _receive(
    proc,
    expected,
    model,
    on_delta,
    cancel,
    deadline,
    metrics=None,
    materials=None,
    on_read=None,
    source_root=None,
    on_activity=None,
    on_image=None,
    on_state=None,
    on_session=None,
):
    permitted = frozenset(materials or {})
    activity = None
    if on_activity:
        from workbench.cli_activity import Activity

        activity = Activity(on_activity, source_root, materials)
    events = queue.Queue()
    for name, stream in (("out", proc.stdout), ("err", proc.stderr)):
        threading.Thread(target=_read, args=(stream, events, name), daemon=True).start()
    errors = ""
    answer = None
    streams = 2
    cid = expected
    tools_seen = set()
    while streams or proc.poll() is None:
        if cancel and cancel.is_set():
            raise RuntimeError("已停止等待 Gemini，本轮未保存。")
        if time.monotonic() >= deadline:
            raise RuntimeError("等待 Gemini 超时，本轮未保存，也未自动重试。")
        try:
            key, data = events.get(timeout=0.05)
        except queue.Empty:
            continue
        if data is None:
            streams -= 1
            continue
        if key == "err":
            errors = (errors + data.decode("utf-8", "replace"))[-8192:]
            continue
        if not data.strip():
            continue
        try:
            obj = json.loads(data)
            kind = obj["event"]
            item = obj.get(kind, {})
            if not isinstance(item, dict):
                raise ValueError
        except (ValueError, KeyError, TypeError, RecursionError):
            raise RuntimeError("AGY 返回了无法识别的数据，本轮未保存。") from None
        for seen in (obj.get("conversation_id"), item.get("conversation_id")):
            if seen is not None:
                if not isinstance(seen, str) or not _ID.fullmatch(seen) or (cid and cid != seen):
                    raise RuntimeError("AGY 会话标识不一致，已中止，避免串话。")
                cid = seen
        if kind == "init" and item.get("model") and item["model"] != model:
            raise RuntimeError("AGY 返回的模型与所选 Gemini 模型不符。")
        if cid and on_session:
            on_session(cid)
            on_session = None
        if cid and answer is None:
            if (
                metrics is not None
                and kind in ("init", "step_update")
                and metrics.get("dispatch_state") == "sending"
            ):
                metrics["dispatch_state"] = "waiting"
                if on_state:
                    on_state()
            path = _read_path(item) if kind == "step_update" else None
            if kind == "step_update" and item.get("step_type") == "tool" and item.get("state") == "DONE":
                tool = item.get("tool_name")
                info = item.get("tool_info") or {}
                checked = path or _read_path(item, completed_image=True)
                if (
                    not item.get("error")
                    and not info.get("error")
                    and (tool not in ("read_file", "view_file") or checked not in permitted)
                ):
                    raise RuntimeError("AGY 回执报告超出批准范围的工具或文件，已停止并拒收结果。")
            if kind == "step_update" and on_image and materials:
                # AGY 1.6.2 returns no output field for binary images. DONE is not a vision verdict.
                picture = _read_path(item, completed_image=True)
                if picture in materials and picture.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                    on_image(materials.pop(picture))
                    continue
            if path and materials and on_read:
                filename = materials.pop(path, None)
                if filename:
                    on_read(filename)
            if activity:
                try:
                    activity.report(kind, item, path)
                except (OSError, RuntimeError):
                    # Losing the optional viewer must not interrupt the user's response.
                    activity = None
        if metrics is not None:
            if kind == "init":
                metrics["init"] = round(time.monotonic() - metrics["_started"], 3)
            if kind == "step_update" and item.get("step_type") not in (
                None,
                "agent_response",
                "user_input",
                "thinking",
                "checkpoint",
                "planner_response",
                "system_message",
            ):
                index = item.get("step_index")
                tools_seen.add(index if isinstance(index, (int, str)) else None)
                metrics["tools"] = len(tools_seen)
            if kind == "result":
                # A resumed AGY conversation can report a duration spanning older turns.
                metrics["agy"] = round(time.monotonic() - metrics["_started"], 3)
        if kind == "step_update" and item.get("step_type") == "agent_response":
            chunk = item.get("text_delta")
            if isinstance(chunk, str) and chunk and on_delta:
                on_delta(chunk)
        if kind == "result":
            if answer is not None:
                raise RuntimeError("AGY 返回了多个结果，未确认本轮归属。")
            if item.get("status") != "SUCCESS" or item.get("error"):
                raise _error(str(item.get("error", "")))
            answer = item.get("response")
            if not isinstance(answer, str) or not answer.strip() or not item.get("conversation_id"):
                raise RuntimeError("AGY 未给出完整回复或会话标识。")
    if proc.returncode or answer is None:
        raise _error(errors)
    return cid, answer.strip()


def _send(pipe, data):
    try:
        with pipe:
            pipe.write((data + "\n").encode("utf-8"))
    except (OSError, ValueError):
        # The reader checks the child status, final result and diagnostics.
        pass


def ask_agy(
    *,
    command,
    cwd,
    conversation,
    question,
    model,
    timeout,
    on_delta,
    cancel,
    read_sources=False,
    project=None,
    new_project=False,
    metrics=None,
    material_dir=None,
    on_read=None,
    on_activity=None,
    evidence=None,
    on_image=None,
    on_state=None,
    allow_web=False,
    on_session=None,
):
    if cancel and cancel.is_set():
        raise RuntimeError("已停止，本轮未发送。")
    if not re.fullmatch(r"gemini-[a-zA-Z0-9._-]+", model):
        raise RuntimeError("请选择 agy models 列出的 Gemini 模型名。")
    if read_sources or allow_web or project or conversation or material_dir:
        raise RuntimeError("社区版仅允许新会话与已核准材料。")
    materials = None
    policy = SETTINGS
    if evidence is not None:
        if not evidence:
            raise RuntimeError("独立材料要求隔离的临时目录和新会话。")
        root = Path(cwd).resolve(strict=True)
        materials = {}
        for name in evidence:
            file = root / name
            if (
                not file.is_relative_to(root)
                or file.resolve(strict=True) != file
                or not file.is_file()
                or file.stat().st_nlink != 1
            ):
                raise RuntimeError("材料范围变化，未发送。")
            materials[file] = name
        new_project = True
        policy = {
            "toolPermission": "request-review",
            "allowNonWorkspaceAccess": False,
            "permissions": {
                "allow": [],
                "deny": [d for d in SETTINGS["permissions"]["deny"] if d != "read_file(*)"],
            },
        }
    args = [
        *(command or [find_agy()]),
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--mode",
        "plan",
        "--disable-slash-commands",
        "--settings",
        json.dumps(policy, separators=(",", ":")),
        "--model",
        model,
    ]
    args.append("--new-project")
    data = json.dumps({"event": "user", "message": {"content": question}}, ensure_ascii=False)
    deadline = time.monotonic() + timeout
    try:
        proc = subprocess.Popen(
            args,
            cwd=cwd,
            env=_env(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        raise RuntimeError("无法启动 AGY，请检查安装路径与权限。") from None
    with proc:
        writer = threading.Thread(target=_send, args=(proc.stdin, data), daemon=True)
        writer.start()
        try:
            if metrics is not None:
                metrics["dispatch_state"] = "sending"
                if on_state:
                    on_state()
            return _receive(
                proc,
                conversation,
                model,
                on_delta,
                cancel,
                deadline,
                metrics,
                materials,
                on_read,
                source_root=cwd if read_sources else None,
                on_activity=on_activity,
                on_image=on_image,
                on_state=on_state,
                on_session=on_session,
            )
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)
            writer.join(timeout=1)
