"""Skills: reusable know-how for multi-step jobs, written as Markdown files (like Claude's SKILL.md).

    ---
    name: Morning Briefing
    description: One line saying when to use it
    triggers: [good morning, brief me, start my day]
    tools: [daily_briefing, weather, list_tasks]
    ---
    Step-by-step instructions for the model…

Built-in skills ship in jarvis/skills/. The owner's own live in <Second Brain>/skills/ (edit them in Obsidian;
the same name overrides a built-in). When a request contains one of a skill's trigger phrases, that skill's
steps go into the system prompt and its tools come into scope for that request. The cloud model also sees a
one-line catalogue of every skill and can load one itself with use_skill.

Security: skills are instructions, so only the owner writes them. JARVIS's own brain_write can't reach
skills/ (see brain.WRITABLE), which means a poisoned web page can never plant a skill.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .config import settings

BUILTIN_DIR = Path(__file__).parent / "skills"
FRONT = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.S)
MAX_BODY = 3000  # characters: keeps an active skill well inside the cloud's per-minute token budget


@dataclass
class Skill:
    name: str
    description: str
    triggers: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    body: str = ""
    path: Path | None = None
    builtin: bool = True


def _list(v: str) -> list[str]:
    v = v.strip()
    if v.startswith("[") and v.endswith("]"):
        v = v[1:-1]
    return [x.strip().strip("\"'").strip() for x in v.split(",") if x.strip().strip("\"'").strip()]


def parse(text: str, path: Path | None = None, builtin: bool = True) -> Skill | None:
    m = FRONT.match(text.lstrip("﻿"))
    if not m:
        return None
    meta: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.startswith((" ", "\t", "#")):
            k, v = line.split(":", 1)
            meta[k.strip().lower()] = v.strip()
    name = meta.get("name", "").strip("\"'") or (path.stem.replace("-", " ").title() if path else "")
    if not name:
        return None
    return Skill(name=name, description=meta.get("description", "").strip("\"'"),
                 triggers=[t.lower() for t in _list(meta.get("triggers", ""))], tools=_list(meta.get("tools", "")),
                 body=text[m.end():].strip()[:MAX_BODY], path=path, builtin=builtin)


def user_dir() -> Path | None:
    d = Path(settings.brain_dir) / "skills"
    return d if d.is_dir() else None


_cache: dict = {"key": None, "skills": {}}


def load() -> dict[str, Skill]:
    """name.lower() -> Skill. Re-read only when a skill file is added, removed or edited."""
    files = [(p, True) for p in sorted(BUILTIN_DIR.glob("*.md"))]
    if (u := user_dir()) is not None:
        files += [(p, False) for p in sorted(u.glob("*.md")) if p.stem.lower() != "readme"]
    key = tuple((str(p), p.stat().st_mtime_ns) for p, _ in files)
    if key == _cache["key"]:
        return _cache["skills"]
    out: dict[str, Skill] = {}
    for p, builtin in files:  # user files come last, so they override built-ins of the same name
        try:
            s = parse(p.read_text(encoding="utf-8", errors="replace"), p, builtin)
        except OSError:
            continue
        if s:
            out[s.name.lower()] = s
    _cache.update(key=key, skills=out)
    return out


def get(name: str) -> Skill | None:
    skills, n = load(), name.strip().lower().replace("-", " ").replace("_", " ")
    if n in skills:
        return skills[n]
    for s in skills.values():
        if s.path and s.path.stem.lower().replace("-", " ") == n:
            return s
    return next((s for k, s in skills.items() if n and (n in k or k in n)), None)


def match(text: str) -> Skill | None:
    """The skill whose trigger phrase appears in the request (the longest, most specific phrase wins)."""
    low = " " + re.sub(r"\s+", " ", text.lower()) + " "
    best, best_len = None, 0
    for s in load().values():
        for t in s.triggers:
            if len(t) > best_len and re.search(rf"(?<![\w]){re.escape(t)}(?![\w])", low):
                best, best_len = s, len(t)
    return best


def catalogue() -> str:
    return "\n".join(f"- {s.name}: {s.description}" for s in load().values())


def prompt_block(skill: Skill) -> str:
    return (f"ACTIVE SKILL — {skill.name}. This request matches a skill the owner relies on; follow its steps "
            f"(adapt sensibly if a step doesn't apply):\n{skill.body}")
