"""Read one explicitly selected Codex desktop thread for a local draft."""

import json
import os
import io
from contextlib import closing, contextmanager
from pathlib import Path
import re
import sqlite3


_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def _resolve(path: Path, *, strict=True) -> Path:
    try:
        return path.resolve(strict=strict)
    except RuntimeError:
        raise RuntimeError("Codex 路径包含循环链接，已取消读取。") from None


def _project(value: str) -> str:
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise RuntimeError("需要明确的 Codex 项目绝对路径。")
    path = str(_resolve(Path(value), strict=False))
    if os.name == "nt":
        if path.upper().startswith("\\\\?\\UNC\\"):
            path = "\\\\" + path[8:]
        else:
            path = path.removeprefix("\\\\?\\")
    return os.path.normcase(path)


@contextmanager
def lines(path):
    with path.open("rb") as stream:
        if path.suffix != ".zst":
            yield stream
            return
        try:
            import zstandard as zstd
        except ImportError:
            raise RuntimeError("缺少 zstandard，请使用 OGMi 的 Python 环境。") from None
        try:
            size = zstd.frame_content_size(stream.read(24))
            if size > 1024**3:
                raise ValueError("记录过大")
            stream.seek(0)
            with io.BufferedReader(zstd.ZstdDecompressor().stream_reader(stream)) as reader:
                yield reader
        except zstd.ZstdError:
            raise RuntimeError("Codex 压缩记录暂时不可读。") from None


def _find(directory: Path, suffix: str, levels=(4, 2, 2)):
    # Path.glob silently skips inaccessible dates. Use scandir so that a
    # second, unreadable source cannot be mistaken for a unique match.
    with os.scandir(directory) as entries:
        for entry in entries:
            if levels:
                if len(entry.name) != levels[0] or not entry.name.isdigit() or not entry.is_dir():
                    continue
            elif not (
                entry.name.startswith("rollout-")
                and entry.name.removesuffix(".zst").endswith(".jsonl")
                and entry.name.removesuffix(".zst")
                .removesuffix(".jsonl")
                .split("_", 1)[0]
                .lower()
                .endswith(suffix[:-6])
            ):
                continue
            path = Path(entry.path)
            if _resolve(path) != path:
                raise RuntimeError("Codex 会话路径包含重定向，已取消读取。")
            if levels:
                yield from _find(path, suffix, levels[1:])
            else:
                yield path


def _indexed_leaf(root, thread, workspace):
    """Only the bound row can authorize a physical branch. Never scan other thread headers."""
    state = max(root.parent.glob("state_*.sqlite"), key=lambda p: p.stat().st_mtime_ns, default=None)
    if state is None:
        return None
    if _resolve(state) != state or root.name != "sessions":
        raise RuntimeError("活动会话索引位置异常。")
    try:
        with closing(sqlite3.connect(state.as_uri() + "?mode=ro", uri=True, timeout=0.35)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            rows = db.execute(
                "SELECT cwd,rollout_path,source FROM threads WHERE id=? AND archived=0 LIMIT 2", (thread,)
            ).fetchall()
    except sqlite3.Error:
        raise RuntimeError("活动会话索引暂不可读。") from None
    if len(rows) != 1 or _project(rows[0][0]) != _project(workspace):
        raise RuntimeError("无法核实此项目的活动窗口。")
    _, path, source = rows[0]
    if not path or re.search("subagent|automation|plugin", str(source), re.I):
        raise RuntimeError("无法核实主窗口的活动记录。")
    from workbench.text import normal

    return Path(normal(path).removesuffix(".zst"))


def _rollout(root: Path, thread: str, workspace=None, *, segments=None) -> Path:
    root = _resolve(root)
    matches = []
    for path in _find(root, "-" + thread + ".jsonl"):
        if not path.is_file():
            raise RuntimeError("Codex 会话文件路径异常，已取消读取。")
        matches.append(path)
    if not matches:
        raise RuntimeError("本机活动会话中找不到该 Codex 线程，请核对线程 ID。")
    if segments is not None:
        # A single surviving ancestor is not necessarily the active leaf.
        segments.extend(matches)
        wanted = _indexed_leaf(root, thread, workspace)
        if wanted is not None:
            active = [p for p in matches if Path(str(p).removesuffix(".zst")) == wanted]
            if len(active) != 1:
                raise RuntimeError("活动分支缺失或存在多份记录。")
            return active[0]
        if len(matches) != 1:
            raise RuntimeError("缺少索引，无法确认当前分支。")
    if len(matches) == 1:
        return matches[0]
    if workspace:
        # Compaction and resumption may leave earlier segments sharing the thread id.
        # Never pick by mtime. Both callers verify the chosen file's header and turn cwd.
        wanted = _indexed_leaf(root, thread, workspace)
        candidates = [p for p in matches if Path(str(p).removesuffix(".zst")) == wanted]
        if len(candidates) == 1:
            return candidates[0]
    raise RuntimeError("同一 Codex 线程有多份记录，无法确定来源。")


def _final_text(payload: dict) -> str:
    parts = payload.get("content")
    if not isinstance(parts, list) or not all(
        isinstance(item, dict) and item.get("type") == "output_text" and isinstance(item.get("text"), str)
        for item in parts
    ):
        raise RuntimeError("Codex 最终回复含无法确认的内容，不能预填。")
    text = "\n".join(item["text"] for item in parts).rstrip()
    if text.endswith("</oai-mem-citation>"):
        text = text.rsplit("<oai-mem-citation>", 1)[0].rstrip()
    if "<oai-mem-citation>" in text or "</oai-mem-citation>" in text:
        raise RuntimeError("Codex 记忆尾注格式不完整，不能预填。")
    return text


class NoFinal(RuntimeError):
    """The thread is not generating, but the last turn has no sharable reply."""


def latest_codex(workspace: str, thread: str, *, sessions: Path | None = None, roots=(), current=False):
    """Return the last complete answer, never raw events or a guessed thread."""
    if not isinstance(thread, str) or not _UUID.fullmatch(thread.lower()):
        raise RuntimeError("请指定完整的 Codex 线程 UUID。")
    thread = thread.lower()
    try:
        project = _project(workspace)
        valid = {_project(r) for r in roots}
        if project not in valid:
            valid = {project}
        root = Path.home() / ".codex" / "sessions" if sessions is None else Path(sessions)
        path = _rollout(root, thread, workspace)
        final = ""
        at = marker = ""
        active = None
        waiting = False
        before = path.stat()
        with lines(path) as stream:
            for number, line in enumerate(stream):
                row = json.loads(line)
                kind, payload = row["type"], row["payload"]
                if not isinstance(payload, dict):
                    raise ValueError
                if current:
                    event = payload.get("type")
                    if kind == "event_msg" and event == "task_started":
                        active = payload.get("turn_id")
                        waiting = True
                        final = ""
                    elif kind == "event_msg" and event == "task_complete":
                        if active and payload.get("turn_id") != active:
                            final = ""
                        waiting = False
                    elif (kind == "event_msg" and event in ("turn_aborted", "user_message")) or (
                        kind == "response_item" and payload.get("role") == "user"
                    ):
                        if kind == "event_msg" and event == "turn_aborted":
                            waiting = False
                        final = ""
                if number == 0 or kind == "session_meta":
                    if kind != "session_meta" or payload.get("id", "").lower() != thread:
                        raise RuntimeError("Codex 线程元数据缺失或 ID 不一致。")
                    if _project(payload.get("cwd")) not in valid:
                        raise RuntimeError("该 Codex 线程不属于当前项目，已取消读取。")
                elif kind == "turn_context" and "cwd" in payload and _project(payload["cwd"]) not in valid:
                    raise RuntimeError("该 Codex 线程切换过项目，不能确定回复来源。")
                elif (
                    kind == "response_item"
                    and payload.get("type") == "message"
                    and payload.get("role") == "assistant"
                    and payload.get("phase") == "final_answer"
                    and payload.get("status", "completed") == "completed"
                ):
                    final = _final_text(payload)
                    at = row.get("timestamp", "")
                    marker = str(number)
        if current:
            after = path.stat()
            if waiting or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise RuntimeError("Codex 本轮仍在生成或同步，稍后会自动重读。")
            if not final:
                raise NoFinal("Codex 本轮尚无可核实的终稿。请确认最近一轮已完整回答。")
            return {"id": thread, "at": at, "step": marker, "text": final}
    except OSError:
        raise RuntimeError("无法读取 Codex 活动会话，请检查本机路径与访问权限。") from None
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise RuntimeError("Codex 会话记录不完整或格式异常，请稍后重试。") from None
    if not final:
        raise RuntimeError("所选 Codex 线程还没有已完成的最终回复。")
    return final
