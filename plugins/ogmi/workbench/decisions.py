"""Read each project decision from its original round. Never place it on a cloud queue."""

from contextlib import closing
from pathlib import Path
import re
import sqlite3
from .native import identifier, stamp
from .native_source import local_file
from .team import bounded, database, decode, encode, scope
from .text import keypath, one

STATUS = {"accept": "用户已采纳", "reopen": "待重议", "replace": "用户已改定"}
ACTIONS = {"source", "recall", "quote", "choices", *STATUS}


def score(query, text):
    """Exact names first. Also match Chinese topic words inside a question."""
    query = query.strip().casefold()
    if not query:
        return 1
    if query in text:
        return 100
    if re.fullmatch(
        r"(?:上次|当时|之前|为啥|为什么|怎么|没有|没|不|选了?|采用了?|第?[二三两一123](?:种|个|条|套|项)|方案|备选|决定|原因|[，,？?。 ]|的|是|什么|哪)+",
        query,
    ):
        return 1
    parts = re.findall(r"[a-z0-9_.-]+|[\u3400-\u9fff]+", query)
    tokens = {
        s
        for part in parts
        for s in ([part] if part.isascii() else [part[i : i + 2] for i in range(len(part) - 1)])
    }
    return sum(
        1
        for x in tokens
        if x in text
        and x
        not in {
            "为什",
            "什么",
            "上次",
            "之前",
            "方案",
            "为什么",
            "决定",
            "没有",
            "怎么",
            "当时",
            "第二",
            "是否",
        }
    )


class Decisions:
    def __init__(self, home, project, bridge=None):
        self.home = Path(home)
        self.project = project
        self.bridge = bridge

    @classmethod
    def for_team(cls, t):
        return cls(t.home, scope(t.b)[1], t.b)

    def _allowed(self):
        if not self.project or (self.bridge and scope(self.bridge)[1] != self.project):
            return {}
        path = self.home / "workbench.sqlite3"
        local_file(path)
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
                rows = db.execute(
                    """SELECT s.external,s.folder,s.title,p.title,l.external
                    FROM sessions s JOIN projects p ON s.project=p.id
                    LEFT JOIN project_links l ON l.project=p.id
                    WHERE p.id=? AND p.enabled AND s.present AND NOT s.hidden AND s.provider='codex'
                      AND s.ref='codex:'||s.external AND COALESCE(s.warning,'')=''
                      AND COALESCE(l.external,'')!='scratch'""",
                    (self.project,),
                )
                return {
                    tid: (identifier(self.project, keypath(folder), binding or ""), name, title)
                    for tid, folder, name, title, binding in rows
                    if folder
                }
        except sqlite3.Error:
            raise RuntimeError("无法确认项目来源。") from None

    def _rows(self, db, run=None):
        allowed = self._allowed()
        if not allowed:
            return
        for row in db.execute(
            """SELECT * FROM rounds WHERE project=? AND (? IS NULL OR run=?)
                ORDER BY updated DESC,rowid DESC""",
            (self.project, run, run),
        ):
            source = allowed.get(row["thread"])
            if not source or source[0] != row["owner"]:
                continue
            doc = decode(row["doc"])
            if doc["private"] or not doc.get("plan") or not doc["opened"]:
                continue
            events = doc.get("events", [])
            if any(e["thread"] and e["thread"] not in allowed for e in events):
                continue
            yield row, doc, source

    @staticmethod
    def _present(row, doc, source, detail=False):
        events = doc.get("events", [])
        plan = doc["plan"]
        last = events[-1] if events else {}
        kind = last.get("kind")
        adopted = next((e for e in reversed(events) if e["kind"] == "replace"), None)
        value = adopted or plan
        data = dict(
            run=row["run"],
            thread=row["thread"],
            source=source[1],
            project_title=source[2],
            created=row["created"],
            updated=last.get("at", doc.get("final_at", row["created"])),
            topic=one(doc["brief"], 130),
            status=STATUS.get(kind, "AI 建议"),
            current="" if kind == "reopen" else value["decision"],
            why=last.get("why") if kind == "reopen" else value["why"],
            alternatives=plan["alternatives"],
            pending=plan["pending"],
            leader=doc["lead"],
            revision=identifier(row["run"], events, plan),
        )
        if detail:
            data.update(
                original=plan,
                brief=doc["brief"],
                events=events,
                astra=doc["astra"],
                neon=doc["neon"],
                at=doc.get("consultation", {}).get("at"),
                informed=doc["informed"],
                repaired=doc.get("repaired", False),
            )
            if doc.get("review_required") and doc.get("_astra_review") and doc.get("_neon_review"):
                data.update(
                    astra_review=doc["_astra_review"],
                    neon_review=doc["_neon_review"],
                    review_repaired=doc.get("review_repaired", False),
                )
        return data

    def search(self, query="", limit=12):
        if not self.project or not (self.home / "team.sqlite3").exists():
            return []
        ranked = []
        with database(self.home) as db:
            for row, doc, source in self._rows(db):
                summary = self._present(row, doc, source)
                fields = [
                    source[1],
                    doc["brief"],
                    doc["plan"]["decision"],
                    doc["plan"]["why"],
                    *doc["plan"]["alternatives"],
                    *doc["plan"]["pending"],
                ]
                for event in doc.get("events", []):
                    fields.extend([event.get("decision", ""), event.get("why", "")])
                relevance = score(query, "\n".join(fields).casefold())
                if relevance:
                    ranked.append((relevance, summary["updated"], summary))
        return [r[2] for r in sorted(ranked, key=lambda x: x[:2], reverse=True)[:limit]]

    def _find(self, db, run):
        if run:
            match = next(self._rows(db, run), None)
            if match:
                return match
        raise RuntimeError("本项目没有可核实的这条记录，来源可能已收起、归档或移出。")

    def detail(self, run):
        with database(self.home) as db:
            return self._present(*self._find(db, run), detail=True)

    @staticmethod
    def _quote(record):
        if record["status"] not in (STATUS["accept"], STATUS["replace"]) or not record["current"]:
            raise RuntimeError("只有用户已经明确确认且仍然有效的决定可以引用。")
        return {
            "decision": record["current"],
            "source": {k: record[k] for k in ("thread", "run", "revision")},
        }

    def choices(self):
        return [
            self._quote(r)
            for r in self.search("", 100)
            if r["status"] in (STATUS["accept"], STATUS["replace"])
        ]

    def quote(self, run, revision):
        with database(self.home) as db:
            record = self._present(*self._find(db, run))
            if revision != record["revision"]:
                raise RuntimeError("决定版本已变化，请重新预览。")
            return self._quote(record)

    def change(self, run, revision, kind, value):
        if kind not in STATUS:
            raise RuntimeError("未知决定操作。")
        with database(self.home) as db:
            row, doc, source = self._find(db, run)
            before = self._present(row, doc, source)
            if revision != before["revision"]:
                raise RuntimeError("决定已有更新，请重读后再操作。")
            if doc.get("flight"):
                raise RuntimeError("本轮仍在执行。请先暂停本轮。")
            event = dict(thread=self.bridge.thread if self.bridge else "", at=stamp(), kind=kind)
            if kind == "replace":
                if not isinstance(value, dict) or set(value) != {"decision", "why"}:
                    raise RuntimeError("请同时写明新决定和改变原因。")
                event.update(decision=bounded(value["decision"], 2000), why=bounded(value["why"], 2000))
            else:
                if kind == "accept" and doc.get("events"):
                    raise RuntimeError("请直接记录新的决定和原因。")
                event["why"] = bounded(value, 2000)
            doc.setdefault("events", []).append(event)
            db.execute("UPDATE rounds SET doc=?,updated=? WHERE run=?", (encode(doc), event["at"], run))
            return self._present(row, doc, source, True)


def command(team, args, body):
    catalog = Decisions.for_team(team)
    if args.operation == "choices":
        return catalog.choices()
    if args.operation == "quote":
        return catalog.quote(args.run, args.revision)
    if args.operation == "recall":
        return catalog.search(body, 5)
    if args.operation == "source":
        return catalog.detail(args.run)
    if not args.user_confirmed:
        raise RuntimeError("仅在用户明确采纳、重议或改变决定时才可记录。")
    return catalog.change(
        args.run, args.revision, args.operation, decode(body) if args.operation == "replace" else body
    )
