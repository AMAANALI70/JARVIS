"""The Second Brain: an Obsidian vault the AI maintains (Andrej Karpathy's "LLM Wiki" pattern).

Layers (see the vault's AGENTS.md for the full schema):
  raw/      immutable sources: read, never edited
  wiki/     AI-maintained, interlinked pages (projects, components, decisions, concepts, tools, sessions…)
  handoff/  "Continue Here": where work stands, so any model can pick up where the last one stopped
  jarvis/   JARVIS's own memory, regenerated from its database (facts, tasks, notes, daily log)
  index.md  catalogue of every page (read first); log.md  append-only timeline

Graph = pages (nodes) + [[wikilinks]] (edges). Writes are sandboxed to wiki/, handoff/ and jarvis/.
"""
from __future__ import annotations

import hashlib
import re
import threading
from datetime import datetime
from pathlib import Path

from .config import settings

LOCK = threading.Lock()
WRITABLE = ("wiki", "handoff", "jarvis")
TYPE_ORDER = ["hub", "project", "component", "decision", "concept", "tool", "lesson", "session", "person", "note"]
TYPE_TITLES = {"hub": "Hubs", "project": "Projects", "component": "JARVIS components", "decision": "Decisions",
               "concept": "Concepts", "tool": "Tools & services", "lesson": "Lessons & gotchas",
               "session": "Work sessions", "person": "People", "note": "Notes"}


def root() -> Path | None:
    p = settings.brain_dir
    return p if p and p.exists() else None


# ------------------------------------------------------------------ pages
FRONT = re.compile(r"^---\n(.*?)\n---\n?", re.S)


def frontmatter(text: str) -> dict:
    m = FRONT.match(text)
    meta: dict = {}
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip().strip('"')
    return meta


def page(title: str, kind: str, summary: str, body: str, tags: list[str] | None = None,
         links: list[str] | None = None, updated: str | None = None) -> str:
    """Markdown with YAML frontmatter (Obsidian Properties / Dataview friendly) and a 'Related' link footer."""
    tags = tags or []
    fm = [f'title: "{title}"', f"type: {kind}", f'summary: "{summary}"',
          f"updated: {updated or datetime.now():%Y-%m-%d}" if not updated else f"updated: {updated}"]
    if tags:
        fm.append("tags: [" + ", ".join(tags) + "]")
    out = "---\n" + "\n".join(fm) + "\n---\n\n" + f"# {title}\n\n> {summary}\n\n" + body.strip() + "\n"
    if links:
        out += "\n## Related\n" + "\n".join(f"- [[{l}]]" for l in links) + "\n"
    return out


def safe_path(rel: str) -> Path:
    """Resolve a vault-relative page path, refusing anything outside the writable layers."""
    base = root()
    if base is None:
        raise RuntimeError("The Second Brain vault isn't set up (BRAIN_DIR).")
    rel = rel.replace("\\", "/").strip("/")
    if not rel.endswith(".md"):
        rel += ".md"
    p = (base / rel).resolve()
    if base.resolve() not in p.parents:
        raise PermissionError("That path is outside the Second Brain.")
    top = p.relative_to(base.resolve()).parts[0]
    if top not in WRITABLE:
        raise PermissionError(f"Only {', '.join(WRITABLE)}/ can be written; raw/ sources are immutable.")
    return p


def find_page(name: str) -> Path | None:
    """A page by title or file name (what a [[wikilink]] would resolve to)."""
    base = root()
    if base is None:
        return None
    want = name.strip().removesuffix(".md").lower()
    for p in base.rglob("*.md"):
        if ".obsidian" in p.parts:
            continue
        if p.stem.lower() == want or str(p.relative_to(base)).replace("\\", "/").removesuffix(".md").lower() == want:
            return p
    return None


# ------------------------------------------------------------------ index + log
def rebuild_index() -> int:
    """index.md = every wiki/handoff page, grouped by type, one line each: [[link]] — summary."""
    base = root()
    if base is None:
        return 0
    groups: dict[str, list[tuple[str, str]]] = {}
    for p in sorted(base.rglob("*.md")):
        rel = p.relative_to(base)
        if rel.parts[0] not in ("wiki", "handoff") or ".obsidian" in rel.parts:
            continue
        meta = frontmatter(p.read_text(encoding="utf-8", errors="replace"))
        kind = meta.get("type", "note")
        groups.setdefault(kind, []).append((p.stem, meta.get("summary", "")))
    lines = ["---", 'title: "Index"', "type: index", f"updated: {datetime.now():%Y-%m-%d}", "---", "",
             "# Index", "", "> Catalogue of every page. AIs: read this first, then open the pages you need.", "",
             "Start with [[Continue Here]] for the current state of work, and [[Overview]] for the big picture.", ""]
    n = 0
    for kind in TYPE_ORDER + sorted(set(groups) - set(TYPE_ORDER)):
        if kind not in groups:
            continue
        lines.append(f"## {TYPE_TITLES.get(kind, kind.title())}")
        for stem, summary in sorted(groups[kind], key=lambda x: x[0].lower()):
            lines.append(f"- [[{stem}]] — {summary}" if summary else f"- [[{stem}]]")
            n += 1
        lines.append("")
    # Everything outside wiki/ too, so no file floats unconnected in the graph.
    lines += ["## Vault", "- [[AGENTS]] — the schema: how any AI should read and maintain this vault",
              "- [[log]] — append-only timeline of every change",
              "- [[JARVIS Memory]] — facts JARVIS has learned (mirrored from its database)",
              "- [[Tasks and Reminders]] — JARVIS's open tasks and reminders (mirrored)", ""]
    def rel_links(folder: str, newest_first: bool = False, limit: int = 0) -> list[str]:
        files = sorted((base / folder).rglob("*.md"), key=lambda p: p.name, reverse=newest_first) if (base / folder).is_dir() else []
        return [f"- [[{p.relative_to(base).with_suffix('').as_posix()}|{p.stem}]]" for p in (files[:limit] if limit else files)]
    for title, entries in (("Raw sources (immutable)", rel_links("raw")),
                           ("JARVIS notes", rel_links("jarvis/notes")),
                           ("Skills (playbooks JARVIS follows; only you edit these)", rel_links("skills")),
                           ("Recent JARVIS daily logs", rel_links("jarvis/daily", newest_first=True, limit=14))):
        if entries:
            lines += [f"## {title}", *entries, ""]
    (base / "index.md").write_text("\n".join(lines), encoding="utf-8")
    return n


def log(op: str, what: str, detail: str = "") -> None:
    """Append to log.md: '## [YYYY-MM-DD] op | what' (grep-able, per Karpathy's convention)."""
    base = root()
    if base is None:
        return
    entry = f"\n## [{datetime.now():%Y-%m-%d}] {op} | {what}\n" + (f"{detail.strip()}\n" if detail else "")
    with LOCK, open(base / "log.md", "a", encoding="utf-8") as f:
        f.write(entry)


# ------------------------------------------------------------------ search / read / write
def search(query: str, limit: int = 8) -> list[dict]:
    """Rank pages by how many query words they contain (titles count triple). Small vaults need no vectors."""
    base = root()
    if base is None:
        return []
    words = [w for w in re.findall(r"[a-z0-9][a-z0-9+#.-]+", query.lower()) if len(w) > 2]
    hits = []
    for p in base.rglob("*.md"):
        if ".obsidian" in p.parts:
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        low, title = text.lower(), p.stem.lower()
        score = sum(low.count(w) + 3 * title.count(w) for w in words)
        if score:
            i = min((low.find(w) for w in words if w in low), default=0)
            snippet = re.sub(r"\s+", " ", text[max(0, i - 80): i + 220]).strip()
            hits.append({"page": p.stem, "path": str(p.relative_to(base)).replace("\\", "/"), "score": score,
                         "summary": frontmatter(text).get("summary", ""), "snippet": snippet})
    return sorted(hits, key=lambda h: -h["score"])[:limit]


def read(name: str, max_chars: int = 6000) -> str:
    p = find_page(name)
    if p is None:
        return f"No page called “{name}” in the Second Brain. Try brain_search."
    return p.read_text(encoding="utf-8", errors="replace")[:max_chars]


def write(rel: str, content: str, mode: str = "append", title: str = "", kind: str = "note",
          summary: str = "", links: list[str] | None = None) -> str:
    """Create, append to, or replace a page inside the writable layers; keep index.md and log.md current."""
    p = safe_path(rel)
    with LOCK:
        existed = p.exists()
        p.parent.mkdir(parents=True, exist_ok=True)
        if not existed or mode == "replace":
            text = content if content.lstrip().startswith("---") else page(
                title or p.stem, kind, summary or content.strip().split("\n")[0][:140], content, links=links)
            p.write_text(text, encoding="utf-8")
        else:
            with open(p, "a", encoding="utf-8") as f:
                f.write(("\n" if not content.startswith("\n") else "") + content.rstrip() + "\n")
    rebuild_index()
    log("update" if existed else "create", p.stem, f"{'appended to' if existed and mode != 'replace' else 'wrote'} "
        f"`{p.relative_to(root().resolve()).as_posix()}`")
    return f"{'Updated' if existed else 'Created'} [[{p.stem}]] in the Second Brain."


def lint() -> dict:
    """Karpathy's 'lint' health check: links to pages that don't exist, and pages nothing links to."""
    base = root()
    if base is None:
        return {}
    pages = {p.stem.lower(): p for p in base.rglob("*.md") if ".obsidian" not in p.parts}
    inbound: dict[str, int] = {k: 0 for k in pages}
    unresolved: dict[str, list[str]] = {}
    edges = 0
    for stem, p in pages.items():
        text = re.sub(r"```.*?```|`[^`\n]*`", "", p.read_text(encoding="utf-8", errors="replace"), flags=re.S)
        for target in re.findall(r"\[\[([^\]|#]+)", text):  # links inside code aren't links (Obsidian agrees)
            t = target.strip().lower().removesuffix(".md").split("/")[-1]
            edges += 1
            if t in pages:
                if t != stem:
                    inbound[t] += 1
            else:
                unresolved.setdefault(target.strip(), []).append(p.stem)
    skip = {"index", "log", "agents", "claude", "readme", "continue here"}
    orphans = sorted(pages[k].stem for k, n in inbound.items() if n == 0 and k not in skip and "raw" not in pages[k].parts)
    return {"pages": len(pages), "links": edges, "unresolved": unresolved, "orphans": orphans}


# ------------------------------------------------------------------ JARVIS memory -> vault
_last_sync = {"hash": ""}


def sync_memory(force: bool = False) -> bool:
    """Mirror JARVIS's database (facts, tasks, reminders, notes) into jarvis/ as linked pages.
    Regenerated only when something changed. Returns True if it wrote."""
    base = root()
    if base is None:
        return False
    from .memory import store

    facts, tasks, rems, notes = store.facts(500), store.tasks(include_done=True), store.pending_reminders(), store.search_notes("")
    digest = hashlib.sha256(repr((facts, tasks, rems, notes)).encode()).hexdigest()
    if digest == _last_sync["hash"] and not force:
        return False
    _last_sync["hash"] = digest
    d = base / "jarvis"
    (d / "notes").mkdir(parents=True, exist_ok=True)
    gen = "*Generated from JARVIS's memory database. Edits here are overwritten; change memory by talking to JARVIS.*\n\n"

    by_cat: dict[str, list] = {}
    for f in facts:
        by_cat.setdefault(f["category"], []).append(f)
    body = gen + "\n".join(
        f"## {cat.title()}\n" + "\n".join(f"- {f['fact']} `#{f['id']}`" for f in items) + "\n"
        for cat, items in sorted(by_cat.items())) if facts else gen + "_Nothing remembered yet._"
    (d / "JARVIS Memory.md").write_text(page("JARVIS Memory", "hub", "Long-term facts JARVIS has learned about the owner and their work.",
                                             body, tags=["jarvis", "memory"], links=["JARVIS", "Owner", "Memory Store"]), encoding="utf-8")

    open_t = [t for t in tasks if not t["done"]]
    done_t = [t for t in tasks if t["done"]][:30]
    body = gen + "## Open\n" + ("\n".join(f"- [ ] {t['title']}" + (f" (due {t['due']})" if t["due"] else "") + f" — {t['priority']}"
                                          for t in open_t) or "_Nothing open._") + "\n\n## Done (recent)\n" + \
        ("\n".join(f"- [x] {t['title']}" for t in done_t) or "_None yet._") + "\n\n## Upcoming reminders\n" + \
        ("\n".join(f"- {r['due'].replace('T', ' ')} — {r['text']}" for r in rems) or "_None._") + "\n"
    (d / "Tasks and Reminders.md").write_text(page("Tasks and Reminders", "hub", "JARVIS's to-do list and pending reminders.",
                                                   body, tags=["jarvis", "tasks"], links=["JARVIS", "Owner"]), encoding="utf-8")

    for n in notes:
        safe = re.sub(r'[\\/:*?"<>|#^\[\]]', "-", n["title"]).strip()[:80] or f"note {n['id']}"
        (d / "notes" / f"{safe}.md").write_text(page(safe, "note", n["body"].split("\n")[0][:140], gen + n["body"],
                                                     tags=["jarvis", "note"] + [t.strip() for t in (n["tags"] or "").split(",") if t.strip()],
                                                     links=["JARVIS Memory"], updated=n["created"][:10]), encoding="utf-8")
    return True


def log_exchange(user: str, reply: str) -> None:
    """A daily log of what was asked and answered (jarvis/daily/YYYY-MM-DD.md): the trail a new model
    reads to continue where the last one left off."""
    base = root()
    if base is None:
        return
    day = datetime.now()
    p = base / "jarvis" / "daily" / f"{day:%Y-%m-%d}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    first = re.sub(r"\s+", " ", reply).strip()
    entry = f"- **{day:%H:%M}** {user.strip()[:300]}\n  - → {first[:300]}{'…' if len(first) > 300 else ''}\n"
    new_day = not p.exists()
    with LOCK:
        text = p.read_text(encoding="utf-8") if not new_day else page(
            f"{day:%Y-%m-%d}", "session", f"What was asked of JARVIS on {day:%d %B %Y}.", "## Conversation\n",
            tags=["jarvis", "daily"], links=["JARVIS", "Continue Here"])
        cut = text.rfind("\n## Related")  # keep the conversation above the Related links
        text = (text[:cut].rstrip() + "\n" + entry + text[cut:]) if cut != -1 else text.rstrip() + "\n" + entry
        p.write_text(text, encoding="utf-8")
    if new_day:
        rebuild_index()  # so the new day shows up under "Recent JARVIS daily logs"
