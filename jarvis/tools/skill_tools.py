"""Tools for JARVIS's skills (see jarvis/skills.py): list them, load one, and learn a new one."""
from __future__ import annotations

import re
from datetime import datetime

from .. import skills
from ..config import settings
from .brain_tools import SECRET_LIKE
from .registry import S, registry


@registry.tool("list_skills", "List the skills (step-by-step playbooks) JARVIS knows, with when to use each.",
               category="skills")
def list_skills() -> list[str]:
    return [f"{s.name}{'' if s.builtin else ' (yours)'}: {s.description}" for s in skills.load().values()]


@registry.tool(
    "use_skill",
    "Load a skill's step-by-step instructions by name, then follow them. Use when a request fits a skill "
    "listed in your system prompt that isn't already active.",
    {"name": S("Skill name, e.g. 'Quick Maths'")},
    ["name"],
    category="skills",
)
def use_skill(name: str) -> str:
    s = skills.get(name)
    if not s:
        return f"ERROR: no skill called “{name}”. Known: {', '.join(x.name for x in skills.load().values())}"
    return f"Skill: {s.name}\nTools it uses: {', '.join(s.tools) or 'any'}\n\n{s.body}"


@registry.tool(
    "create_skill",
    "Teach JARVIS a new reusable skill (saved in the owner's Second Brain, skills/ folder, editable in "
    "Obsidian). Use when the owner says 'learn this', 'make this a skill', 'whenever I say X, do Y'. "
    "Always asks the owner to approve.",
    {"name": S("Short skill name, e.g. 'Weekly Review'"), "description": S("One line: when to use it"),
     "triggers": S("Comma-separated phrases that should activate it"),
     "tools": S("Comma-separated tool names the steps use"), "steps": S("Numbered step-by-step instructions")},
    ["name", "description", "triggers", "steps"],
    risk="confirm",  # a skill is a standing instruction: the owner always sees it before it's saved
    category="skills",
)
def create_skill(name: str, description: str, triggers: str, steps: str, tools: str = "") -> str:
    base = settings.brain_dir
    if not base.is_dir():
        return f"ERROR: the Second Brain vault isn't available at {base}."
    if SECRET_LIKE.search(steps) or SECRET_LIKE.search(description):
        return "ERROR: refused, that looks like it contains a key or password. Skills must never hold secrets."
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60]
    if not slug:
        return "ERROR: give the skill a name made of letters or numbers."
    trig = [t.strip().lower() for t in re.split(r"[,\n]", triggers) if len(t.strip()) >= 3]
    if not trig:
        return "ERROR: give at least one trigger phrase (3+ characters)."
    known = [t.strip() for t in tools.split(",") if t.strip() in registry.tools]
    clean = lambda s: re.sub(r"[\r\n]+", " ", s).replace("]", "").replace("[", "").strip()  # noqa: E731
    d = base / "skills"
    d.mkdir(exist_ok=True)
    p = d / f"{slug}.md"
    existed = p.exists()
    p.write_text("---\n"
                 f"name: {clean(name)}\n"
                 f"description: {clean(description)}\n"
                 f"triggers: [{', '.join(clean(t).replace(',', ' ') for t in trig)}]\n"
                 f"tools: [{', '.join(known)}]\n"
                 f"created: {datetime.now():%Y-%m-%d}\n"
                 "---\n" + steps.strip() + "\n", encoding="utf-8")
    try:
        from .. import brain

        brain.log("skill", clean(name), f"{'Updated' if existed else 'Learned'} skill [[skills/{slug}|{clean(name)}]].")
        brain.rebuild_index()
    except Exception:  # noqa: BLE001 - the skill is saved either way
        pass
    return f"{'Updated' if existed else 'Learned'} the skill “{clean(name)}” (triggers: {', '.join(trig)}). Saved to {p}."
