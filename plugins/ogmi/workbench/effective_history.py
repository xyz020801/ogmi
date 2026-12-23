"""A local, read-only view of the active Codex branch. Never export raw events."""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
import stat

import codex_source as source
from .text import THREAD


class Incomplete(RuntimeError):
    def __init__(self, reason):
        super().__init__(f"本窗历史不完整，{reason}。请核对窗口后重新预览。")


@dataclass(frozen=True)
class Segment:
    path: Path
    fingerprint: bytes
    stop: int
    revision: tuple


def _physical(path, thread):
    base, _, suffix = path.name.removesuffix(".zst").removesuffix(".jsonl").lower().partition("_")
    if not base.endswith("-" + thread) or ("_" in path.name and not THREAD.fullmatch(suffix)):
        return None
    return suffix or thread


def _revision(path):
    info = path.stat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or path.resolve(strict=True) != path
    ):
        raise Incomplete("记录路径异常")
    return info.st_dev, info.st_ino, info.st_size


def _edge(meta):
    base = meta.get("history_base")
    if base is None:
        return None
    if not isinstance(base, dict) or not THREAD.fullmatch(str(base.get("thread_id"))):
        raise Incomplete("父段标识无效")
    count, stop = base.get("end_ordinal_exclusive"), base.get("end_byte_offset")
    if type(count) is not int or type(stop) is not int or min(count, stop) <= 0:
        raise Incomplete("父段截点无效")
    return base["thread_id"].lower(), count, stop


def _prefix(stream, header, stop, expected):
    """Hash only the approved bytes. Count all inherited records, including the header."""
    size = len(header)
    if (stop is not None and stop < size) or (expected is not None and expected <= 0):
        raise Incomplete("父段截点早于继承起点")
    digest = sha256(header)
    count, chunk = header.count(b"\n"), header
    while stop is None or size < stop:
        chunk = stream.read(262144 if stop is None else min(stop - size, 262144))
        if not chunk:
            if stop is not None:
                raise Incomplete("记录已被截断")
            break
        digest.update(chunk)
        if expected is not None:
            count += chunk.count(b"\n")
        size += len(chunk)
    if expected is not None and (not chunk.endswith(b"\n") or count != expected):
        raise Incomplete("父段字节边界与累计记录数不符")
    return digest.digest(), size


class EffectiveHistory:
    """Resolve ancestry by physical ID. A completed iteration also verifies the snapshot."""

    def __init__(self, bridge, *, leaf_only=False, leaf_bytes=None):
        self.bridge = bridge
        self.leaf_only = leaf_only
        try:
            if not isinstance(bridge.thread, str) or not THREAD.fullmatch(bridge.thread):
                raise Incomplete("未绑定 Codex 窗口")
            self.thread = bridge.thread.lower()
            self.project = source._project(bridge.workspace)
            self.roots = {source._project(root) for root in bridge.roots}
            if self.project not in self.roots:
                self.roots = {self.project}
            self.segments = tuple(reversed(self._trace(leaf_bytes)))
        except Incomplete:
            raise
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, RecursionError):
            raise Incomplete("无法核实活动分支、记录来源或文件头") from None

    def _active(self):
        paths = []
        active = source._rollout(
            Path(self.bridge.sessions), self.thread, self.bridge.workspace, segments=paths
        )
        index = {}
        for path in paths:
            index.setdefault(_physical(path, self.thread), []).append(path)
        return active, index

    def _trace(self, leaf_bytes):
        path, index = self._active()
        seen = set()
        origin = None
        child_edge = None
        segments = []
        while True:
            key = _physical(path, self.thread)
            if not key or len(index[key]) != 1 or key in seen:
                raise Incomplete("分段标识重复、无效或继承成环")
            seen.add(key)
            revision = _revision(path)
            stop = child_edge[2] if child_edge else leaf_bytes
            if stop is None and path.suffix != ".zst":
                stop = revision[2]
            with source.lines(path) as stream:
                header = stream.readline(min(stop or 4194304, 4194304))
                row = json.loads(header)
                meta = row["payload"]
                if (
                    row["type"] != "session_meta"
                    or meta["id"].lower() != self.thread
                    or meta.get("session_id", self.thread).lower() != self.thread
                    or source._project(meta["cwd"]) not in self.roots
                    or any(
                        re.search("subagent|automation|plugin", str(meta.get(k, "")), re.I)
                        for k in ("source", "thread_source", "originator")
                    )
                ):
                    raise Incomplete("记录与绑定窗口或项目不符")
                identity = tuple(
                    meta.get(k)
                    for k in ("source", "thread_source", "creator_account_id", "creator_user_id")
                )
                if origin is not None and identity != origin:
                    raise Incomplete("分段来源不一致")
                origin = identity
                edge = _edge(meta)
                if child_edge is None:
                    self.inherited = edge is not None
                expected = None
                if child_edge:
                    # Child counts are cumulative, whereas its byte offset is local to this file.
                    inherited = edge[1] if edge else 0
                    expected = child_edge[1] - inherited
                fingerprint, length = _prefix(stream, header, stop, expected)
                segments.append(Segment(path, fingerprint, length, revision))
            if not edge:
                if key != self.thread and (len(index) > 1 or meta.get("history_mode") == "paginated"):
                    raise Incomplete("分段缺少父段指针")
                break
            if self.leaf_only:
                break
            child_edge = edge
            parents = index.get(edge[0], ())
            if len(parents) != 1:
                raise Incomplete("缺少唯一的同窗父段")
            path = parents[0]
        return segments

    @property
    def history_id(self):
        # Append-only progress must never change a previously approved draft.
        return sha256(
            repr([(str(s.path), s.fingerprint, s.stop, s.revision[:2]) for s in self.segments]).encode()
        ).hexdigest()

    def _unchanged(self):
        active, index = self._active()
        return active == self.segments[-1].path and all(
            index.get(_physical(s.path, self.thread)) == [s.path]
            and _revision(s.path)[:2] == s.revision[:2]
            for s in self.segments
        )

    @classmethod
    def verify(cls, bridge, draft):
        """Recheck the same prefixes and the active pointer, never rebuild edited material."""
        try:
            current = cls(bridge, leaf_only=draft["leaf_only"], leaf_bytes=draft["leaf_bytes"])
            if current.history_id != draft.get("history_id") or not current._unchanged():
                raise Incomplete("分支或历史已变化，未发送")
        except Incomplete:
            raise
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            raise Incomplete("无法确认当前分支，未发送") from None

    def events(self):
        """Yield the validated raw prefixes in recorded order. Callers must exhaust before use."""
        try:
            for segment in self.segments:
                with source.lines(segment.path) as stream:
                    offset = 0
                    digest = sha256()
                    while offset < segment.stop:
                        line = stream.readline(segment.stop - offset)
                        if not line:
                            raise Incomplete("记录已被截断")
                        digest.update(line)
                        row = json.loads(line)
                        kind, data = row["type"], row["payload"]
                        if offset and kind == "session_meta":
                            raise Incomplete("一段内出现多个来源")
                        if (
                            kind == "turn_context"
                            and "cwd" in data
                            and source._project(data["cwd"]) not in self.roots
                        ):
                            raise Incomplete("对话切换过项目")
                        offset += len(line)
                        yield row
                    if digest.digest() != segment.fingerprint:
                        raise Incomplete("读取期间记录已变化")
            if not self._unchanged():
                raise Incomplete("读取期间分支或内容已变化")
        except Incomplete:
            raise
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, RecursionError):
            raise Incomplete("分段不可读或活动记录已变化") from None
