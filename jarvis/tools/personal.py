"""Personal assistance: long-term memory, notes, tasks, reminders."""
from __future__ import annotations

from datetime import datetime, timedelta

from ..memory import store
from .registry import S, registry


@registry.tool(
    "remember",
    "Save an important long-term fact about the user, their preferences, projects (with paths), "
    "people, or unfinished work. Use proactively when the user shares something worth keeping.",
    {"fact": S("The fact, written as a standalone sentence"),
     "category": S("Category", enum=["preference", "project", "person", "personal", "work", "unfinished", "general"])},
    ["fact"],
    category="memory",
)
def remember(fact: str, category: str = "general") -> str:
    return f"Remembered (#{store.add_fact(fact, category)}): {fact}"


@registry.tool(
    "recall",
    "Search long-term memory facts and past conversations for a topic.",
    {"query": S("What to look for")},
    ["query"],
    category="memory",
)
def recall(query: str) -> dict:
    return {"facts": store.search_facts(query), "past_messages": store.search_messages(query, 8)}


@registry.tool(
    "forget",
    "Delete a long-term memory fact by id.",
    {"fact_id": S("Fact id", "integer")},
    ["fact_id"],
    risk="confirm",
    category="memory",
)
def forget(fact_id: int) -> str:
    return "Forgotten." if store.delete_fact(fact_id) else f"No fact #{fact_id}."


@registry.tool(
    "add_note",
    "Save a note.",
    {"title": S("Short title"), "body": S("Note content"), "tags": S("Comma-separated tags")},
    ["title", "body"],
    category="personal",
)
def add_note(title: str, body: str, tags: str = "") -> str:
    return f"Note #{store.add_note(title, body, tags)} saved."


@registry.tool(
    "search_notes",
    "Search notes (empty query lists recent notes).",
    {"query": S("Search text")},
    category="personal",
)
def search_notes(query: str = "") -> list[dict]:
    return store.search_notes(query)


@registry.tool(
    "add_task",
    "Add a to-do task.",
    {"title": S("Task"), "due": S("Optional due date/time, ISO format YYYY-MM-DDTHH:MM"),
     "priority": S("Priority", enum=["low", "normal", "high"])},
    ["title"],
    category="personal",
)
def add_task(title: str, due: str = "", priority: str = "normal") -> str:
    return f"Task #{store.add_task(title, due or None, priority)} added."


@registry.tool(
    "list_tasks",
    "List to-do tasks.",
    {"include_done": S("Include completed tasks", "boolean")},
    category="personal",
)
def list_tasks(include_done: bool = False) -> list[dict]:
    return store.tasks(include_done)


@registry.tool(
    "complete_task",
    "Mark a task done.",
    {"task_id": S("Task id", "integer")},
    ["task_id"],
    category="personal",
)
def complete_task(task_id: int) -> str:
    return "Done." if store.complete_task(task_id) else f"No task #{task_id}."


@registry.tool(
    "set_reminder",
    "Set a reminder. Give either in_minutes (relative) or at (absolute ISO datetime YYYY-MM-DDTHH:MM).",
    {"text": S("What to remind about"), "in_minutes": S("Minutes from now", "number"),
     "at": S("Absolute local time, ISO format")},
    ["text"],
    category="personal",
)
def set_reminder(text: str, in_minutes: float = 0, at: str = "") -> str:
    if at:
        due = datetime.fromisoformat(at)
    elif in_minutes:
        due = datetime.now() + timedelta(minutes=float(in_minutes))
    else:
        return "ERROR: give in_minutes or at."
    rid = store.add_reminder(text, due.isoformat(timespec="seconds"))
    return f"Reminder #{rid} set for {due:%A %H:%M} — {text}"


@registry.tool("list_reminders", "List upcoming reminders.", category="personal")
def list_reminders() -> list[dict]:
    return store.pending_reminders()


@registry.tool(
    "daily_briefing",
    "Get today's overview: time, open tasks, upcoming reminders, unfinished work from memory.",
    category="personal",
)
def daily_briefing() -> dict:
    return {
        "now": datetime.now().strftime("%A %d %B %Y, %H:%M"),
        "open_tasks": store.tasks(),
        "upcoming_reminders": store.pending_reminders()[:10],
        "unfinished_work": [f for f in store.facts() if f["category"] == "unfinished"],
    }
