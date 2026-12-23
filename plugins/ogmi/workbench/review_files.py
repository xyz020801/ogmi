"""Prioritize handoffs and relevant code from the explicitly paired working directory."""

from pathlib import Path
import re
import stat

from .text import keypath

LANGUAGES = frozenset(
    ".py .pyi .js .ts .tsx .jsx .mjs .cjs .vue .svelte .css .scss .less .html .cpp .cc .h .hpp .c .cu .cs .kt .swift .java .go .rs .rb .dart .php .qml .proto .scala .lua .sql .sh .ps1 .m .mm .r .jl".split()
)
IGNORED = frozenset(
    "node_modules build vendor third_party third-party coverage dist target output outputs tests-output data datasets dataset cache __pycache__ site-packages venv env logs models-cache checkpoints downloads fixtures bin obj backups backup generated external packages-cache migrations".split()
)
PRIVATE = re.compile(
    r"(?i)(?:credentials?|password|passwd|private[_-]?key|api[_-]?key|secret|\.min\.|(?:^|[_.-])(?:config|settings|tokens?|local|bundle)(?:[_.-]|$)|^id_rsa|^auth\.|^conftest\.)"
)
MAX_FILE, MAX_BYTES, MAX_FILES = 768 * 1024, 28 * 1024 * 1024, 1600


def _file(root, rel):
    p = root / rel
    if (
        not rel
        or not p.is_relative_to(root)
        or ".." in p.parts
        or p.is_symlink()
        or not p.is_file()
        or p.resolve() != p
    ):
        raise ValueError
    st = p.stat()
    if (
        st.st_size > MAX_FILE
        or st.st_nlink != 1
        or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError
    with p.open("rb") as f:
        raw = f.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE or b"\0" in raw:
        raise ValueError
    text = raw.decode("utf-8-sig")
    if "-----BEGIN " in text and "PRIVATE KEY-----" in text:
        raise ValueError
    # File bytes are used only for local change detection. Only the handoff excerpt is exported and redacted.
    return raw if text.strip() else b""


def eligible(rel):
    p = Path(rel)
    if p.is_absolute() or p.drive or not p.parts or p.suffix.lower() not in LANGUAGES:
        return False
    return not any(
        x.startswith(".") or ":" in x or x.casefold() in IGNORED or PRIVATE.search(x) for x in p.parts
    )


def project_directory(folder):
    root = Path(folder).resolve()
    return not (
        root == Path.home()
        or root == Path(root.anchor)
        or root in Path.home().parents
        or root == Path.home() / "Documents"
    )


def review_folder(store, session):
    """The Codex folder remains the identity. A separate per-window choice is local to code review."""
    source = session["folder"]
    override = store.setting("review_folder:" + session["ref"])
    if not override or not source:
        return source
    if override["owner"] != keypath(source) or override["project"] != session["project"]:
        return source
    return override["path"]


def codex_origin(home, thread, workspace):
    """A plugin invoked at the explicitly selected directory still owns the original pair."""
    from .store import Store
    from .text import THREAD

    if not THREAD.fullmatch(thread) or not (Path(home) / "workbench.sqlite3").is_file():
        return workspace
    store = Store(home)
    rows = store.rows(
        "SELECT s.ref,s.project,s.folder FROM sessions s JOIN projects p ON s.project=p.id "
        "WHERE s.ref=? AND p.enabled=1 AND s.present AND NOT s.hidden AND COALESCE(s.warning,'')=''",
        ("codex:" + thread,),
    )
    if rows and rows[0]["folder"]:
        source = rows[0]["folder"]
        chosen = review_folder(store, rows[0])
        if chosen != source and keypath(Path(workspace).resolve()) == keypath(chosen):
            checked_folder(chosen)
            path = Path(source)
            if path.resolve(strict=True) != path or not path.is_dir():
                raise RuntimeError("原始 Codex 工作目录已变，请在工作台核对。")
            return path
    return workspace


def checked_folder(folder):
    try:
        path = Path(folder)
        location = path.resolve(strict=True)
    except (TypeError, OSError, RuntimeError):
        raise RuntimeError("本窗口的代码目录不可用，请重新选择。") from None
    home = Path.home()
    worktrees = home / ".codex" / "worktrees"
    checkout = location.is_relative_to(worktrees) and len(location.relative_to(worktrees).parts) >= 2
    if (
        not path.is_absolute()
        or path.drive.startswith("\\\\")
        or location != path
        or not location.is_dir()
        or not project_directory(location)
        or (location.is_relative_to(home / ".codex") and not checkout)
        or any(
            location.is_relative_to(home / private)
            for private in (
                ".gemini",
                ".ogmi-codex",
                ".ogmi-community",
                ".aws",
                ".azure",
                ".config",
                ".ssh",
            )
        )
    ):
        raise RuntimeError("请选择具体的项目子目录，不能使用用户目录、磁盘根目录或应用的私有数据目录。")
    return str(location)


def choose_folder(store, session, folder):
    """Persist an explicit choice without changing the Codex index or widening any cloud grants."""
    current = store.thread(session["ref"])
    if (
        not current["present"]
        or current["hidden"]
        or current["project"] != session["project"]
        or not current["folder"]
        or keypath(current["folder"]) != keypath(session["folder"])
    ):
        raise RuntimeError("该窗口的项目归属已变化，请重新打开。")
    value = (
        None
        if folder is None
        else {
            "owner": keypath(current["folder"]),
            "project": current["project"],
            "path": checked_folder(folder),
        }
    )
    store.save("review_folder:" + current["ref"], value)
    return review_folder(store, current)
