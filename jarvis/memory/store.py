"""Persistent memory: conversations, long-term facts, notes, tasks, reminders (SQLite)."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT,
    meta TEXT,
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL DEFAULT 'general',
    fact TEXT NOT NULL,
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    tags TEXT DEFAULT '',
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    due TEXT,
    priority TEXT DEFAULT 'normal',
    done INTEGER DEFAULT 0,
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    due TEXT NOT NULL,
    fired INTEGER DEFAULT 0,
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    detail TEXT,
    created TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)
        self._db.commit()

    def _q(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return [dict(r) for r in cur.fetchall()]

    def _insert(self, sql: str, args: tuple) -> int:
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return int(cur.lastrowid)

    # ---- conversation -------------------------------------------------
    def add_message(self, session: str, role: str, content: str, meta: dict | None = None) -> None:
        self._insert(
            "INSERT INTO messages(session, role, content, meta, created) VALUES (?,?,?,?,?)",
            (session, role, content, json.dumps(meta) if meta else None, now()),
        )

    def recent_messages(self, limit: int = 20) -> list[dict]:
        rows = self._q(
            "SELECT role, content, created FROM messages WHERE role IN ('user','assistant') "
            "ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        return list(reversed(rows))

    def search_messages(self, query: str, limit: int = 10) -> list[dict]:
        return self._q(
            "SELECT role, content, created FROM messages WHERE content LIKE ? ORDER BY id DESC LIMIT ?",
            (f"%{query}%", limit),
        )

    # ---- long-term facts ------------------------------------------------
    def add_fact(self, fact: str, category: str = "general") -> int:
        return self._insert(
            "INSERT INTO facts(category, fact, created) VALUES (?,?,?)", (category, fact, now())
        )

    def facts(self, limit: int = 80) -> list[dict]:
        return self._q("SELECT id, category, fact FROM facts ORDER BY id DESC LIMIT ?", (limit,))

    def search_facts(self, query: str) -> list[dict]:
        words = [w for w in query.lower().split() if len(w) > 2] or [query.lower()]
        clause = " OR ".join("lower(fact) LIKE ?" for _ in words)
        return self._q(
            f"SELECT id, category, fact FROM facts WHERE {clause} ORDER BY id DESC LIMIT 20",
            tuple(f"%{w}%" for w in words),
        )

    def delete_fact(self, fact_id: int) -> bool:
        before = self._q("SELECT id FROM facts WHERE id=?", (fact_id,))
        self._q("DELETE FROM facts WHERE id=?", (fact_id,))
        return bool(before)

    # ---- notes ----------------------------------------------------------
    def add_note(self, title: str, body: str, tags: str = "") -> int:
        return self._insert(
            "INSERT INTO notes(title, body, tags, created) VALUES (?,?,?,?)", (title, body, tags, now())
        )

    def search_notes(self, query: str = "") -> list[dict]:
        if not query:
            return self._q("SELECT * FROM notes ORDER BY id DESC LIMIT 30")
        like = f"%{query}%"
        return self._q(
            "SELECT * FROM notes WHERE title LIKE ? OR body LIKE ? OR tags LIKE ? ORDER BY id DESC LIMIT 30",
            (like, like, like),
        )

    # ---- tasks ----------------------------------------------------------
    def add_task(self, title: str, due: str | None = None, priority: str = "normal") -> int:
        return self._insert(
            "INSERT INTO tasks(title, due, priority, created) VALUES (?,?,?,?)",
            (title, due, priority, now()),
        )

    def tasks(self, include_done: bool = False) -> list[dict]:
        sql = "SELECT * FROM tasks" + ("" if include_done else " WHERE done=0")
        return self._q(sql + " ORDER BY done, COALESCE(due,'9999'), id")

    def complete_task(self, task_id: int) -> bool:
        found = self._q("SELECT id FROM tasks WHERE id=?", (task_id,))
        self._q("UPDATE tasks SET done=1 WHERE id=?", (task_id,))
        return bool(found)

    # ---- reminders ------------------------------------------------------
    def add_reminder(self, text: str, due: str) -> int:
        return self._insert(
            "INSERT INTO reminders(text, due, created) VALUES (?,?,?)", (text, due, now())
        )

    def pending_reminders(self) -> list[dict]:
        return self._q("SELECT * FROM reminders WHERE fired=0 ORDER BY due")

    def due_reminders(self) -> list[dict]:
        return self._q("SELECT * FROM reminders WHERE fired=0 AND due <= ? ORDER BY due", (now(),))

    def mark_fired(self, reminder_id: int) -> None:
        self._q("UPDATE reminders SET fired=1 WHERE id=?", (reminder_id,))

    # ---- activity log ---------------------------------------------------
    def log(self, kind: str, detail: Any) -> None:
        self._insert(
            "INSERT INTO activity(kind, detail, created) VALUES (?,?,?)",
            (kind, json.dumps(detail, default=str)[:4000], now()),
        )
