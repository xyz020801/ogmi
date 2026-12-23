"""Project a verified AGY event to a short, public activity label, never raw tool data."""

from pathlib import Path
import re

from .review_files import PRIVATE
from .text import outbound


_TOOLS = {
    "grep_search": "搜索项目",
    "codebase_search": "搜索项目",
    "find_by_name": "查找文件",
    "list_dir": "列出目录",
    "read_url": "读取网页",
    "read_url_content": "读取网页",
    "search_web": "搜索网页",
}
_PRIVATE = re.compile(
    r"(?i)密码|口令|密钥|私钥|(?:^|[._-])(?:auth|cookies?|private|keys?|bearer|id_ed25519)(?:[._-]|$)"
    r"|\.(?:pem|key|pfx|p12|crt|dpapi|kdbx|sqlite3?|db)$"
)
_ACTIVE = ("ACTIVE", "RUNNING", "IN_PROGRESS", "STARTED")
_FAILED = ("FAILED", "ERROR", "DENIED", "CANCELED", "CANCELLED", "REJECTED", "ABORTED")
_UNCONFIRMED = "读取结果未确认"


def _title(path, root, materials):
    """Never follow or probe a path from a tool event. Display only a safe basename."""
    if not path or ".." in path.parts:
        return ""
    alias = materials.get(path)
    if alias == "index.md":
        return "对话目录"
    if alias:
        group = re.fullmatch(
            r"(history/users|history/latest|history/full|initial|facts/executions|discussion/gemini|project/item|remote/item|listing/files)(?:-(\d{1,6}))?(?:-(\d{1,6}))?\.md",
            alias,
        )
        if group:
            title = {
                "history/users": "用户要求和纠偏",
                "history/latest": "最近问答",
                "history/full": "有效问答",
                "initial": "已封存的初判",
                "facts/executions": "实验记录",
                "discussion/gemini": "本话题讨论",
                "project/item": "项目与实验材料",
                "remote/item": "远端证据",
                "listing/files": "材料清单",
            }[group[1]]
            return title + "".join(" · " + i for i in group.groups()[1:] if i)
    if alias and (part := re.fullmatch(r"part-0*([1-9]\d{0,5})\.md", alias)):
        return "第 " + part[1] + " 卷"
    if not root or not path.is_absolute() or not path.is_relative_to(root):
        return ""
    rel = path.relative_to(root)
    if not rel.parts or any(
        name.startswith(".")
        or name.endswith((" ", "."))
        or not re.fullmatch(r"[\w .()+（）【】,-]+", name)
        or PRIVATE.search(name)
        or _PRIVATE.search(name)
        or outbound(name) != name
        for name in rel.parts
    ):
        return ""
    return rel.name if len(rel.name) <= 60 else rel.name[:40] + "…" + rel.name[-19:]


def _tool(step, read_path, root, materials):
    info = step.get("tool_info")
    info = info if isinstance(info, dict) else {}
    state = step.get("state")
    name = step.get("tool_name") or info.get("name")
    name = name if isinstance(name, str) else ""
    read = name in ("read_file", "view_file")
    action = _TOOLS.get(name, "工具调用")
    for record in (step, info):
        if record.get("error") is not None or record.get("status") in _FAILED or state in _FAILED:
            return "读取失败" if read else action + "失败"
    if state == "DONE":
        if not read:
            return action + "完成"
        if read_path is None:
            return _UNCONFIRMED
        title = _title(read_path, root, materials)
        return "收到文件片段" + (" · " + title if title else "")
    if state not in _ACTIVE:
        return ""
    if not read:
        return "正在调用工具" if action == "工具调用" else "正在" + action
    params = info.get("parameters")
    if isinstance(params, dict) and info.get("name") in (None, name):
        raw = params.get("Path" if name == "read_file" else "AbsolutePath")
        if isinstance(raw, str) and (title := _title(Path(raw), root, materials)):
            return "正在读取 " + title
    return "正在读取文件"


class Activity:
    def __init__(self, callback, root, materials):
        self.callback = callback
        self.root = Path(root) if root else None
        # The independent volume receipt collector removes each match on first read.
        self.materials = dict(materials or {})
        self.steps = {}
        self.last = None

    def report(self, kind, step, read_path):
        index = step.get("step_index")
        index = index if isinstance(index, (int, str)) else None
        phase = step.get("step_type")
        if kind == "init":
            key, label, ended = ("init", None), "CLI 已就绪", True
        elif kind != "step_update":
            return
        elif phase == "agent_response":
            # The consumer coalesces repeated labels but needs a live timestamp for each chunk.
            delta = step.get("text_delta")
            if isinstance(delta, str) and delta:
                self.last = None
                self.callback("正在生成正文")
            return
        elif phase == "thinking" and step.get("state") in (*_ACTIVE, None):
            key, label, ended = (phase, index), "Gemini 正在分析", False
        elif phase == "tool":
            key = (phase, index)
            label = _tool(step, read_path, self.root, self.materials)
            ended = step.get("state") not in _ACTIVE
        else:
            return
        if not label or self.last == (key, label):
            return
        if index is not None or kind == "init":
            prior, terminal = self.steps.get(key, ("", False))
            # DONE can precede its tool_info. Only a substantiated read may upgrade it.
            if prior == label or (terminal and not (prior == _UNCONFIRMED and read_path)):
                return
            if len(self.steps) >= 512:
                self.steps.pop(next(iter(self.steps)))
            self.steps[key] = label, ended
        self.last = key, label
        self.callback(label)
