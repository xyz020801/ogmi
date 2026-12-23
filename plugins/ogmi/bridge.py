"""One AGY conversation and scoped read access per working directory and Codex thread."""

from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
from workbench import consult, materials

from agy import ask_agy
from codex_source import latest_codex


HOME = Path.home() / ".ogmi-community"
MAX_CHARS = 32000


class Bridge:
    def __init__(self, workspace, thread, *, source="bubble", home=HOME, command=None, timeout=None):
        self.home = Path(home)
        self.sessions = Path.home() / ".codex" / "sessions"
        path = Path(workspace).resolve(strict=True)
        if not path.is_dir():
            raise RuntimeError("工作目录不可用。")
        self.label = path.name or str(path)
        self.title = ""
        from workbench.review_files import project_directory

        self.loose = not project_directory(path)
        self.roots = ()
        self.has_index = False
        self.index = None
        self.project = None
        self.workspace = str(path)
        self.thread = thread
        if thread and (self.home / "workbench.sqlite3").is_file():
            from workbench.store import Store
            from workbench.text import keypath

            index = Store(self.home)
            rows = index.rows(
                "SELECT s.project,s.title,s.folder,p.title AS label,l.external AS binding,s.cursor FROM sessions s "
                "JOIN projects p ON s.project=p.id LEFT JOIN project_links l ON l.project=p.id "
                "WHERE s.ref=? AND p.enabled=1 AND s.present AND NOT s.hidden",
                ("codex:" + thread,),
            )
            if rows and keypath(rows[0]["folder"]) == keypath(path):
                self.has_index = True
                self.index = index
                self.project = rows[0]["project"]
                self.roots = tuple(json.loads(rows[0]["cursor"] or "{}").get("multi", ()))
                self.label = rows[0]["label"]
                self.title = rows[0]["title"]
                self.loose = self.loose or rows[0]["binding"] == "scratch"
        self.source = source
        self.command = command
        self.timeout = 180 if timeout is None else timeout
        self._limit = timeout
        self.mode = consult.DEFAULT_MODE
        self.metrics = {}
        self.model = consult.model_for(self.mode)
        key = json.dumps([os.path.normcase(self.workspace), self.thread])
        self.pair = hashlib.sha256(key.encode()).hexdigest()
        self.folder = Path(home) / "pairs" / self.pair
        self.cwd = self.folder / "empty"
        self.cwd.mkdir(parents=True, exist_ok=True)
        self.db = self.folder / "chat.sqlite3"
        self.commission = None
        self._initialize()

    def enter_private(self):
        """Keep the pair for display and notifications, never for a manual turn's session."""
        if self.commission is not None:
            return
        from copy import copy

        self.commission = copy(self)
        self.commission.source = "codex"
        self.metrics = {}
        self.source = "bubble"
        self.db = self.folder / "research.sqlite3"
        self.cwd = self.folder / "research-empty"
        self.cwd.mkdir(exist_ok=True)
        self._initialize()

    def _initialize(self):
        with self._connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS turns (id INTEGER PRIMARY KEY, topic INTEGER, "
                "conversation TEXT, question TEXT, answer TEXT, source TEXT, time TEXT, model TEXT)"
            )
            db.execute("CREATE TABLE IF NOT EXISTS topics (id INTEGER PRIMARY KEY)")
            db.execute("CREATE TABLE IF NOT EXISTS anchors (topic INTEGER PRIMARY KEY, marker TEXT)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS turn_metrics (turn_id INTEGER PRIMARY KEY,mode TEXT,metrics TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS unfinished (id INTEGER PRIMARY KEY,topic INTEGER,after_turn INTEGER,"
                "question TEXT,answer TEXT,source TEXT,time TEXT,model TEXT,mode TEXT,metrics TEXT,reason TEXT)"
            )

    def exclude_private_session(self, cid):
        if self.commission is not None:
            with closing(sqlite3.connect(self.home / "research-private.sqlite3", timeout=2)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS blocked (cid TEXT PRIMARY KEY)")
                db.execute("INSERT OR IGNORE INTO blocked VALUES(?)", (cid,))

    def select_mode(self, mode):
        self.model = consult.model_for(mode)
        self.mode = mode

    def code_target(self):
        folder = self.review_folder()
        return dict(folder=folder, **consult.target(self, folder))

    def codex_pending(self):
        from workbench.codex_notice import pending

        return pending(self.commission or self)

    def bubble_rows(self):
        """Unfinished output is local display data, never a successful turn or handoff."""
        with self._connect() as db:
            topic = self._topic(db)
            rows = db.execute(
                """
              SELECT t.id AS ordering,0 AS incomplete,t.question,t.answer,t.source,t.time,t.model,
                     m.mode,m.metrics,'' AS reason FROM turns t LEFT JOIN turn_metrics m ON m.turn_id=t.id
                     WHERE t.topic=?
              UNION ALL SELECT after_turn,id,question,answer,source,time,model,mode,metrics,reason
                     FROM unfinished WHERE topic=? ORDER BY ordering,incomplete""",
                (topic, topic),
            )
            visible = [dict(r, metrics=json.loads(r["metrics"] or "{}")) for r in rows]
        if self.commission:
            # Only the local viewer combines feeds. No merged row goes to a model.
            previous = self.commission.bubble_rows()
            visible = sorted(previous + visible, key=lambda item: item["time"])
        return visible

    @contextmanager
    def _connect(self, write=False):
        try:
            with closing(sqlite3.connect(self.db, timeout=0.15, isolation_level=None)) as db:
                db.row_factory = sqlite3.Row
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
                if write:
                    db.commit()
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc) or "busy" in str(exc):
                raise RuntimeError("这段对话正在等待 Gemini，请等它答完或先停止。") from None
            raise RuntimeError("无法访问本地 OGMi 记录，请检查目录权限和磁盘空间。") from None
        except sqlite3.DatabaseError:
            raise RuntimeError("本地对话记录异常，已保留原文件。") from None

    @staticmethod
    def _topic(db):
        return db.execute("SELECT COALESCE(MAX(id),0) FROM topics").fetchone()[0]

    def history(self):
        with self._connect() as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT question,answer,source,time,model FROM turns WHERE topic=? ORDER BY id",
                    (self._topic(db),),
                )
            ]

    def latest(self):
        # Do not hand off an older reply if a newer turn is in flight.
        with self._connect(write=True) as db:
            row = db.execute(
                "SELECT question,answer,source,time,model FROM turns WHERE topic=? ORDER BY id DESC LIMIT 1",
                (self._topic(db),),
            ).fetchone()
            if not row:
                raise RuntimeError("当前配对还没有 Gemini 的完整回复。")
            return dict(row)

    def reset(self):
        with self._connect(write=True) as db:
            db.execute("INSERT INTO topics DEFAULT VALUES")

    def refresh_identity(self):
        """Follow display names, never rebind an open bubble to another project or folder."""
        from workbench.text import keypath

        if not self.has_index:
            return None
        rows = self.index.rows(
            "SELECT s.ref,s.project,s.folder,s.title,p.title AS label FROM sessions s "
            "JOIN projects p ON s.project=p.id WHERE s.ref=? AND p.enabled=1 AND s.present AND NOT s.hidden",
            ("codex:" + self.thread,),
        )
        if (
            not rows
            or rows[0]["project"] != self.project
            or keypath(rows[0]["folder"]) != keypath(self.workspace)
        ):
            raise RuntimeError("Codex 目录或项目归属已变，请从当前窗口重新打开。")
        self.label, self.title = rows[0]["label"], rows[0]["title"]
        return rows[0]

    def review_folder(self):
        from workbench.review_files import review_folder

        row = self.refresh_identity()
        return review_folder(self.index, row) if row else self.workspace

    def set_review_folder(self, folder):
        from workbench.review_files import choose_folder

        if not self.has_index:
            raise RuntimeError("请先从已同步的 Codex 对话打开。")
        with self._connect(write=True):
            self.review_folder()
            return choose_folder(self.index, self.index.thread("codex:" + self.thread), folder)

    def cli_title(self):
        from workbench.text import one, outbound

        if not self.has_index:
            return ""
        return (
            one(outbound(self.label, 65), 65)
            + " / "
            + one(outbound(self.title or self.thread[:8], 150), 150)
        )

    def route_info(self):

        with self._connect() as db:
            topic = self._topic(db)
            row = db.execute(
                "SELECT conversation,time FROM turns WHERE topic=? ORDER BY id DESC LIMIT 1", (topic,)
            ).fetchone()
        cid = row["conversation"] if row else ""
        if self.commission and not cid:
            previous = self.commission.route_info()
            if previous["conversation"]:
                return dict(previous, archived=True, topic=topic)
        folder = self.review_folder()
        return dict(
            window=self.title,
            codex_folder=self.workspace,
            review_folder=folder,
            cli_title="" if cid else self.cli_title(),
            conversation=cid,
            agy_project="",
            last_answer=row["time"] if row else "",
            topic=topic,
        )

    def latest_codex(self):
        if not self.thread:
            raise RuntimeError("独立气泡没有绑定 Codex 对话，请从所需的 Codex 对话打开。")
        from workbench.window_history import export_text

        text = latest_codex(self.workspace, self.thread, sessions=self.sessions, roots=self.roots)
        return export_text(text, Path(self.workspace)) if text else ""

    def prepare(self, *, scope="auto", recent=3, include_code=None, **options):
        # Immediate send refreshes state in ask(). Only an interactive preview needs it twice.
        return self.preview(
            show_state=False, scope=scope, recent=recent, include_code=include_code, **options
        )

    def preview(
        self,
        include_diff=False,
        include_code=None,
        *,
        mode=None,
        show_state=True,
        scope="auto",
        recent=3,
        question="",
        progress=None,
        remote=False,
    ):
        from workbench.research import prepare

        if scope not in materials.RESEARCH or remote or include_diff:
            raise ValueError("请选择智能选择、独立盲审或先盲审再对照。仅支持本地材料。")
        with self._connect() as db:
            topic = self._topic(db)
        return prepare(
            self, topic, scope, question, mode or self.mode, include_code is True, False, progress
        )

    def ask(self, text, on_delta=None, cancel=None, *, context=None, notice=None):
        started = time.monotonic()
        mode = (context or {}).get("mode", self.mode)
        self.select_mode(mode)
        self.metrics = {"_started": started, "tools": 0, "first": None}
        reading = materials.Reading(self.metrics)
        partial = []

        def activity(label):
            # Replace the entire snapshot: a Qt timer may read it on the UI thread.
            now = time.monotonic()
            items = self.metrics.get("_activity", {}).get("items", [])
            if not items or items[-1][1] != label:
                items = items[-4:] + [[int(now - started), label[:72]]]
            self.metrics["_activity"] = {"last": now, "items": items}
            if notice:
                notice.update()

        def collect(chunk):
            reading.observe(chunk)
            if notice:
                notice.update()
            if self.metrics["first"] is None:
                self.metrics["first"] = round(time.monotonic() - started, 3)
            partial.append(chunk)
            if on_delta:
                on_delta(chunk)

        if not isinstance(text, str) or not text.strip() or len(text) > MAX_CHARS:
            raise RuntimeError("请输入 1 到 32,000 个字符。")
        from workbench.native import safe

        safe(text)
        self.metrics.update(scope="none", question_chars=len(text), material_chars=0)
        # Reserve this pair before launching a process. Other pairs and readers stay available.
        with self._connect(write=True) as db:
            topic = self._topic(db)
            from workbench import research, research_evidence

            limit = self.timeout if self._limit is not None or mode == "quick" else consult.DEEP_LIMIT
            self.metrics.update(prompt_chars=len(text), limit=limit, read_sources=False)
            if context is not None:
                if (
                    not self.thread
                    or context.get("pair") != self.pair
                    or context.get("topic") != topic
                    or context.get("project") != self.project
                    or context.get("review_folder") != self.review_folder()
                    or context.get("scope") not in materials.RESEARCH
                    or not context.get("pack")
                    or context.get("read_sources")
                    or context.get("confirmed") is not True
                    or context.get("approved_question") != text
                    or context.get("approved_signature") != research.signature(context)
                ):
                    raise RuntimeError("问题、范围或材料未确认，请重新预览。")
                research_evidence.verify_files(context)
                self.metrics.update(scope=context["scope"])
            if notice:
                notice.start(topic)
            try:
                if context:
                    cid, answer = research.run(
                        self, db, topic, text, context, ask_agy, limit, collect, activity, cancel, notice
                    )
                else:
                    import tempfile

                    with tempfile.TemporaryDirectory(prefix="ogmi-question-") as temp:
                        cid, answer = ask_agy(
                            command=self.command,
                            cwd=Path(temp),
                            read_sources=False,
                            conversation=None,
                            new_project=True,
                            question=text,
                            model=self.model,
                            timeout=limit,
                            on_delta=collect,
                            on_activity=activity,
                            on_session=self.exclude_private_session,
                            on_state=notice.update if notice else None,
                            cancel=cancel,
                            metrics=self.metrics,
                        )
                answer = reading.finish(answer)
                if cancel and cancel.is_set():
                    raise RuntimeError("已停止等待 Gemini。")
            except Exception as exc:
                self._finish_metrics(False)
                if isinstance(exc, RuntimeError) and partial and ("超时" in str(exc) or "停止" in str(exc)):
                    reason = "超时" if "超时" in str(exc) else "已停止"
                    db.execute(
                        "INSERT INTO unfinished(topic,after_turn,question,answer,source,time,model,mode,metrics,reason) "
                        "VALUES(?,(SELECT COALESCE(MAX(id),0) FROM turns WHERE topic=?),?,?,?,?,?,?,?,?)",
                        (
                            topic,
                            topic,
                            text,
                            "".join(partial),
                            self.source,
                            datetime.now().astimezone().isoformat(timespec="seconds"),
                            self.model,
                            mode,
                            json.dumps(self.metrics),
                            reason,
                        ),
                    )
                    db.commit()
                    raise RuntimeError(f"{reason} · 已保留未完成的正文，可复制。未自动重发。") from None
                raise
            self._finish_metrics()
            turn = db.execute(
                "INSERT INTO turns(topic,conversation,question,answer,source,time,model) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    topic,
                    cid,
                    text,
                    answer,
                    self.source,
                    datetime.now().astimezone().isoformat(timespec="seconds"),
                    self.model,
                ),
            )
            db.execute(
                "INSERT INTO turn_metrics VALUES(?,?,?)", (turn.lastrowid, mode, json.dumps(self.metrics))
            )
            self.conversation = cid
            return answer

    def _finish_metrics(self, success=True):
        # File activity is strictly in-flight, never part of a persisted or CLI receipt.
        self.metrics.pop("_activity", None)
        if success or self.metrics.get("dispatch_state"):
            self.metrics["dispatch_state"] = "completed" if success else "failed"
        start = self.metrics.pop("_started")
        self.metrics["total"] = round(time.monotonic() - start, 3)
