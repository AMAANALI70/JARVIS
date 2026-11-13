"""File-system tools. Destructive operations require confirmation; deletes go to the Recycle Bin."""
from __future__ import annotations

import fnmatch
import os
import shutil
from datetime import datetime
from pathlib import Path

from ..security import is_secret_path, risky_write
from .registry import S, registry

HOME = Path.home()
CATEGORIES = {
    "Images": {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".heic", ".ico"},
    "Documents": {".pdf", ".doc", ".docx", ".txt", ".rtf", ".odt", ".md", ".ppt", ".pptx", ".xls", ".xlsx", ".csv"},
    "Audio": {".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a"},
    "Video": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "Installers": {".exe", ".msi"},
    "Code": {".py", ".js", ".ts", ".html", ".css", ".java", ".c", ".cpp", ".cs", ".json", ".ipynb", ".go", ".rs"},
}
SHORTCUTS = {
    "desktop": HOME / "Desktop",
    "documents": HOME / "Documents",
    "downloads": HOME / "Downloads",
    "pictures": HOME / "Pictures",
    "music": HOME / "Music",
    "videos": HOME / "Videos",
    "home": HOME,
}


def resolve(path: str) -> Path:
    """Accept absolute paths, ~, %ENV% vars and names like 'desktop' or 'downloads/foo'."""
    path = os.path.expandvars(os.path.expanduser(path.strip().strip('"')))
    first, _, rest = path.replace("\\", "/").partition("/")
    if first.lower() in SHORTCUTS and not Path(path).is_absolute():
        return SHORTCUTS[first.lower()] / rest
    return Path(path).resolve()


def _size(n: int) -> str:
    if n < 1024:
        return f"{n} bytes"
    n /= 1024
    for unit in ("KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f}TB"


@registry.tool(
    "list_directory",
    "List files and folders in a directory. Accepts shortcuts like 'desktop', 'downloads', 'documents'.",
    {"path": S("Directory path"), "pattern": S("Optional glob, e.g. '*.py'")},
    ["path"],
    category="files",
)
def list_directory(path: str, pattern: str = "*") -> dict:
    p = resolve(path)
    if not p.is_dir():
        return {"error": f"Not a directory: {p}"}
    items = []
    for e in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:300]:
        if not fnmatch.fnmatch(e.name, pattern):
            continue
        try:
            st = e.stat()
        except OSError:
            continue
        items.append(
            {
                "name": e.name + ("/" if e.is_dir() else ""),
                "size": "" if e.is_dir() else _size(st.st_size),
                "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
            }
        )
    return {"path": str(p), "count": len(items), "items": items}


@registry.tool(
    "read_file",
    "Read a text file (code, notes, logs). Returns up to max_chars characters, with line numbers.",
    {"path": S("File path"), "start_line": S("First line (1-based)", "integer"), "max_lines": S("Lines to read", "integer")},
    ["path"],
    category="files",
)
def read_file(path: str, start_line: int = 1, max_lines: int = 400) -> str:
    p = resolve(path)
    if is_secret_path(p):
        return "ERROR: that file holds secrets (keys, passwords or tokens); JARVIS never reads those."
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    start = max(start_line, 1)
    chunk = lines[start - 1 : start - 1 + max_lines]
    body = "\n".join(f"{i:>5}  {l}" for i, l in enumerate(chunk, start))
    return f"{p} ({len(lines)} lines)\n{body}"


def _write_risk(args: dict) -> str:
    try:
        p = resolve(args.get("path", ""))
        return "confirm" if p.exists() or risky_write(p) else "safe"
    except Exception:
        return "confirm"


def _dest_risk(args: dict) -> str:
    try:
        dst = resolve(args.get("destination") or args.get("path", ""))
        src = resolve(args["source"]) if args.get("source") else None
        if src and dst.is_dir():
            dst = dst / src.name
        return "confirm" if risky_write(dst) or (src and risky_write(src)) else "safe"
    except Exception:
        return "confirm"


@registry.tool(
    "write_file",
    "Create a text file, or overwrite / append to an existing one (overwriting asks the user first).",
    {"path": S("File path"), "content": S("Text content"), "append": S("Append instead of overwrite", "boolean")},
    ["path", "content"],
    risk_fn=_write_risk,
    category="files",
)
def write_file(path: str, content: str, append: bool = False) -> str:
    p = resolve(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a" if append else "w", encoding="utf-8") as f:
        f.write(content)
    return f"{'Appended to' if append else 'Wrote'} {p} ({len(content)} chars)."


@registry.tool(
    "create_folder",
    "Create a folder (and parents).",
    {"path": S("Folder path")},
    ["path"],
    risk_fn=_dest_risk,
    category="files",
)
def create_folder(path: str) -> str:
    p = resolve(path)
    p.mkdir(parents=True, exist_ok=True)
    return f"Folder ready: {p}"


@registry.tool(
    "move_or_rename",
    "Move or rename a file or folder.",
    {"source": S("Source path"), "destination": S("Destination path or folder")},
    ["source", "destination"],
    risk="confirm",
    category="files",
)
def move_or_rename(source: str, destination: str) -> str:
    src, dst = resolve(source), resolve(destination)
    if dst.is_dir():
        dst = dst / src.name
    if dst.exists():
        return f"Refusing to overwrite existing {dst}."
    shutil.move(str(src), str(dst))
    return f"Moved {src} -> {dst}"


@registry.tool(
    "copy_path",
    "Copy a file or folder.",
    {"source": S("Source path"), "destination": S("Destination path or folder")},
    ["source", "destination"],
    risk_fn=_dest_risk,
    category="files",
)
def copy_path(source: str, destination: str) -> str:
    src, dst = resolve(source), resolve(destination)
    if dst.is_dir():
        dst = dst / src.name
    if dst.exists():
        return f"Refusing to overwrite existing {dst}."
    (shutil.copytree if src.is_dir() else shutil.copy2)(str(src), str(dst))
    return f"Copied {src} -> {dst}"


@registry.tool(
    "delete_to_recycle_bin",
    "Send a file or folder to the Recycle Bin (recoverable).",
    {"path": S("Path to delete")},
    ["path"],
    risk="confirm",
    category="files",
)
def delete_to_recycle_bin(path: str) -> str:
    from send2trash import send2trash

    p = resolve(path)
    if not p.exists():
        return f"Not found: {p}"
    send2trash(str(p))
    return f"Moved {p} to the Recycle Bin."


@registry.tool(
    "search_files",
    "Search for files by name pattern under a folder (recursive). Optionally search file contents for text.",
    {
        "root": S("Folder to search"),
        "pattern": S("Filename glob, e.g. '*.pdf' or '*report*'"),
        "contains": S("Optional text that must appear inside the file"),
    },
    ["root", "pattern"],
    category="files",
)
def search_files(root: str, pattern: str, contains: str = "") -> list[str]:
    base = resolve(root)
    skip = {"node_modules", ".git", ".venv", "venv", "__pycache__", "AppData"}
    hits: list[str] = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in skip and not d.startswith(".")]
        for fn in filenames:
            if fnmatch.fnmatch(fn.lower(), pattern.lower()):
                fp = Path(dirpath) / fn
                if contains:
                    if is_secret_path(fp):
                        continue  # no probing secrets by content
                    try:
                        if fp.stat().st_size > 5_000_000 or contains.lower() not in fp.read_text(
                            encoding="utf-8", errors="ignore"
                        ).lower():
                            continue
                    except OSError:
                        continue
                hits.append(str(fp))
                if len(hits) >= 100:
                    return hits
    return hits


@registry.tool(
    "organize_folder",
    "Organize a folder's loose files into sub-folders by type (Images, Documents, Video, Code...). "
    "Set dry_run=true first to preview the plan.",
    {"path": S("Folder to organize"), "dry_run": S("Only show what would move", "boolean")},
    ["path"],
    risk_fn=lambda a: "safe" if a.get("dry_run") else "confirm",
    category="files",
)
def organize_folder(path: str, dry_run: bool = False) -> dict:
    base = resolve(path)
    plan: dict[str, list[str]] = {}
    for f in base.iterdir():
        if not f.is_file():
            continue
        cat = next((c for c, exts in CATEGORIES.items() if f.suffix.lower() in exts), "Other")
        plan.setdefault(cat, []).append(f.name)
    if not dry_run:
        for cat, names in plan.items():
            (base / cat).mkdir(exist_ok=True)
            for n in names:
                target = base / cat / n
                if not target.exists():
                    shutil.move(str(base / n), str(target))
    return {"folder": str(base), "dry_run": dry_run, "plan": {k: len(v) for k, v in plan.items()}, "files": plan}
