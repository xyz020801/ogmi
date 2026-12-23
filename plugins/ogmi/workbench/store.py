"""OGMi's data belongs to the user, independent of any AI provider."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from .text import keypath, location, one

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS projects (
 id TEXT PRIMARY KEY, root TEXT NOT NULL UNIQUE, title TEXT, focus TEXT, enabled INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS project_links (
 project TEXT REFERENCES projects(id) PRIMARY KEY, external TEXT UNIQUE NOT NULL,
 folder TEXT NOT NULL, position INTEGER NOT NULL, recent REAL DEFAULT 0, roots TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
 ref TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id), provider TEXT, external TEXT,
 folder TEXT, title TEXT, updated REAL, status TEXT, warning TEXT, cursor TEXT, present INTEGER,
 unread INTEGER DEFAULT 0, seen REAL DEFAULT 0, topic TEXT DEFAULT '', pinned INTEGER DEFAULT 0,
 hidden INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS knowledge (
 id INTEGER PRIMARY KEY, project TEXT REFERENCES projects(id), thread TEXT REFERENCES sessions(ref),
 kind TEXT, text TEXT, gpt TEXT, gemini TEXT, origin TEXT, created REAL, updated REAL,
 decision TEXT DEFAULT '', basis TEXT DEFAULT '待验证', archived INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS deliveries (
 id INTEGER PRIMARY KEY, ref TEXT, text TEXT, at REAL, consumed INTEGER DEFAULT 0, owner TEXT);
"""


class Store:
    def __init__(self, home):
        self.home = Path(home)
        self.home.mkdir(parents=True, exist_ok=True)
        self.path = self.home / "workbench.sqlite3"
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            if "owner" not in [x[1] for x in db.execute("PRAGMA table_info(deliveries)")]:
                db.execute("ALTER TABLE deliveries ADD COLUMN owner TEXT")
            columns = {x[1] for x in db.execute("PRAGMA table_info(projects)")}
            if "stage" not in columns:
                db.execute(
                    "ALTER TABLE projects ADD COLUMN stage TEXT NOT NULL DEFAULT 'active' CHECK(stage IN ('active','research','idea'))"
                )
            if "touched" not in columns:
                db.execute("ALTER TABLE projects ADD COLUMN touched REAL NOT NULL DEFAULT 0")
            if "linked" not in columns:
                db.execute("ALTER TABLE projects ADD COLUMN linked REAL NOT NULL DEFAULT 0")
            if "parent_ref" not in {x[1] for x in db.execute("PRAGMA table_info(sessions)")}:
                db.execute("ALTER TABLE sessions ADD COLUMN parent_ref TEXT NOT NULL DEFAULT ''")

    @contextmanager
    def db(self, immediate=False):
        with closing(sqlite3.connect(self.path, timeout=3)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            if immediate:
                db.execute("BEGIN IMMEDIATE")
            with db:
                yield db

    def iter_rows(self, query, args=()):
        with self.db() as db:
            for row in db.execute(query, args):
                yield dict(row)

    def rows(self, query, args=()):
        return list(self.iter_rows(query, args))

    def write(self, query, args=()):
        with self.db() as db:
            return db.execute(query, args).lastrowid

    def setting(self, name, default=None):
        result = self.rows("SELECT v FROM kv WHERE k=?", (name,))
        return json.loads(result[0]["v"]) if result else default

    def save(self, name, value):
        self.write("INSERT OR REPLACE INTO kv VALUES(?,?)", (name, json.dumps(value, ensure_ascii=False)))

    def add_project(self, root, title, focus=""):
        folder = location(root)
        if not Path(folder).is_dir():
            raise ValueError("请选择本地项目目录。")
        pid = hashlib.sha256(keypath(folder).encode()).hexdigest()[:20]
        with self.db(immediate=True) as db:
            db.execute(
                "INSERT OR IGNORE INTO projects(id,root,title,focus) VALUES(?,?,?,?)",
                (pid, folder, one(title, 65), one(focus, 180)),
            )
        return pid

    def thread(self, ref):
        row = self.rows("SELECT * FROM sessions WHERE ref=?", (ref,))
        if not row:
            raise ValueError("找不到原对话。")
        return row[0]

    def label(self, ref, *, topic=None, pinned=None, hidden=None):
        self.write(
            """UPDATE sessions SET topic=coalesce(?,topic),pinned=coalesce(?,pinned),
                   hidden=coalesce(?,hidden) WHERE ref=?""",
            (one(topic, 64) if topic is not None else None, pinned, hidden, ref),
        )

    def memory(self, project=None):
        return self.rows(
            """SELECT k.*,p.title AS project_title FROM knowledge k JOIN projects p
            ON k.project=p.id WHERE p.enabled AND (? IS NULL OR k.project=?) AND k.archived=0
            ORDER BY k.updated DESC""",
            (project, project),
        )
