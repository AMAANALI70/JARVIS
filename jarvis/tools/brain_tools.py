"""Tools for the Second Brain (Obsidian vault, Karpathy LLM-Wiki pattern). See jarvis/brain.py."""
from __future__ import annotations

import re

from .. import brain
from .registry import S, registry

# Never let a secret into the vault (it's plain text that other AI models will read).
SECRET_LIKE = re.compile(r"gsk_[A-Za-z0-9]{16,}|sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{16,}|AIza[0-9A-Za-z_-]{20,}|"
                         r"BEGIN [A-Z ]*PRIVATE KEY|\b(?:password|passwd|api[_ -]?key|secret|token)\s*[:=]\s*\S{6,}", re.I)


@registry.tool(
    "brain_search",
    "Search the owner's Second Brain (Obsidian knowledge base: projects, decisions, lessons, past sessions, "
    "JARVIS memory). Use it whenever the owner refers to past work, decisions, 'what did we…', or a project.",
    {"query": S("What to look for")},
    ["query"],
    category="brain",
)
def brain_search(query: str) -> list[dict] | str:
    if brain.root() is None:
        return "The Second Brain vault isn't set up."
    hits = brain.search(query)
    return hits or f"Nothing in the Second Brain about “{query}”."


@registry.tool(
    "brain_read",
    "Read one page of the Second Brain by its title (e.g. 'Continue Here', 'JARVIS', 'Echo Guard', 'index').",
    {"page": S("Page title")},
    ["page"],
    category="brain",
)
def brain_read(page: str) -> str:
    return brain.read(page)


def _write_risk(args: dict) -> str:
    return "confirm" if args.get("mode") == "replace" else "safe"


@registry.tool(
    "brain_write",
    "File knowledge into the Second Brain as an Obsidian page: decisions, findings, research answers worth "
    "keeping, project updates. Use [[Page Title]] links to connect it to existing pages. Paths go under "
    "wiki/<projects|components|decisions|concepts|tools|lessons|sessions>/ or handoff/. mode: append (default) "
    "adds to a page or creates it; replace rewrites it (asks the owner).",
    {"path": S("Vault-relative path, e.g. 'wiki/decisions/Use Groq for research'"),
     "content": S("Markdown body. Link related pages with [[Page Title]]."),
     "summary": S("One-sentence summary (for the index)"),
     "kind": S("Page type", enum=["project", "component", "decision", "concept", "tool", "lesson", "session", "note"]),
     "mode": S("append or replace", enum=["append", "replace"])},
    ["path", "content"],
    risk_fn=_write_risk,
    category="brain",
)
def brain_write(path: str, content: str, summary: str = "", kind: str = "note", mode: str = "append") -> str:
    if SECRET_LIKE.search(content):
        return "ERROR: that looks like a key or password. Secrets never go into the Second Brain."
    try:
        links = sorted(set(re.findall(r"\[\[([^\]|#]+)", content)))[:12]
        return brain.write(path, content, mode=mode, kind=kind, summary=summary, links=None if links else ["JARVIS"])
    except (PermissionError, RuntimeError) as e:
        return f"ERROR: {e}"
