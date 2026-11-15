"""Desktop control: launching apps, managing windows, keyboard input, screenshots."""
from __future__ import annotations

import difflib
import os
import re
import shutil
import subprocess
import time
import webbrowser
from datetime import datetime
from pathlib import Path

from ..config import DATA_DIR
from .registry import S, registry

KNOWN_APPS = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "paint": "mspaint.exe",
    "file explorer": "explorer.exe",
    "explorer": "explorer.exe",
    "files": "explorer.exe",
    "cmd": "cmd.exe",
    "command prompt": "cmd.exe",
    "powershell": "powershell.exe",
    "terminal": "wt.exe",
    "task manager": "taskmgr.exe",
    "settings": "ms-settings:",
    "control panel": "control.exe",
    "snipping tool": "snippingtool.exe",
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "vs code": "code",
    "vscode": "code",
    "visual studio code": "code",
    "code": "code",
    "word": "winword",
    "excel": "excel",
    "powerpoint": "powerpnt",
    "outlook": "outlook",
    "spotify": "spotify:",
}

START_MENU_DIRS = [
    Path(os.environ.get("ProgramData", r"C:\ProgramData")) / r"Microsoft\Windows\Start Menu\Programs",
    Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
]


def _start_menu_shortcuts() -> dict[str, Path]:
    found: dict[str, Path] = {}
    for base in START_MENU_DIRS:
        if base.exists():
            for lnk in base.rglob("*.lnk"):
                found.setdefault(lnk.stem.lower(), lnk)
    return found


def _launch(target: str, args: list[str] | None = None) -> None:
    args = args or []
    if target.endswith(":") or (not args and Path(target).suffix.lower() in {".lnk", ".url"}):
        os.startfile(target)  # protocol handlers and shortcuts
        return
    exe = shutil.which(target) or target
    if exe.lower().endswith((".cmd", ".bat")):
        subprocess.Popen(["cmd", "/c", exe, *args], creationflags=subprocess.CREATE_NO_WINDOW)
        return
    try:
        subprocess.Popen([exe, *args], creationflags=subprocess.DETACHED_PROCESS)
    except FileNotFoundError:
        # Let Windows resolve App Paths (chrome, winword, ...) via the shell
        subprocess.Popen(["cmd", "/c", "start", "", target, *args], creationflags=subprocess.CREATE_NO_WINDOW)


_shortcut_cache: tuple[float, dict[str, Path]] = (0.0, {})


def _shortcuts_cached() -> dict[str, Path]:
    global _shortcut_cache
    if time.time() - _shortcut_cache[0] > 300:
        _shortcut_cache = (time.time(), _start_menu_shortcuts())
    return _shortcut_cache[1]


def resolve_app(name: str) -> tuple[str, str | Path | None, float]:
    """Find an app by spoken/typed name. Returns (display name, target, confidence 0-1)."""
    key = re.sub(r"^(the|my)\s+", "", name.lower().strip()).removesuffix(" app").strip()
    if key in KNOWN_APPS:
        return key.title(), KNOWN_APPS[key], 1.0
    shortcuts = _shortcuts_cached()
    if key in shortcuts:
        return shortcuts[key].stem, shortcuts[key], 0.98
    # whole-word containment ("word" -> "Microsoft Word"), preferring the shortest name
    contains = sorted((n for n in shortcuts if re.search(rf"\b{re.escape(key)}\b", n)), key=len)
    if contains:
        n = contains[0]
        return shortcuts[n].stem, shortcuts[n], max(0.8, min(0.95, len(key) / len(n) + 0.45))
    candidates = list(KNOWN_APPS) + list(shortcuts)
    best = max(candidates, key=lambda c: difflib.SequenceMatcher(None, key, c).ratio(), default="")
    score = difflib.SequenceMatcher(None, key, best).ratio() if best else 0.0
    if best in KNOWN_APPS:
        return best.title(), KNOWN_APPS[best], score
    if best:
        return shortcuts[best].stem, shortcuts[best], score
    return name, None, 0.0


def _app_risk(args: dict) -> str:
    """Shells/interpreters, or any app given command-like arguments, need approval."""
    from ..security import SHELLS

    name = (args.get("name") or "").lower().strip()
    extra = (args.get("args") or "").strip()
    if name in SHELLS or Path(name).stem in SHELLS:
        return "confirm"
    if extra and not (re.fullmatch(r"https?://\S+", extra) or Path(os.path.expandvars(os.path.expanduser(extra.strip('"')))).exists()):
        return "confirm"
    return "safe"


@registry.tool(
    "open_app",
    "Open an installed application by name (e.g. 'notepad', 'chrome', 'vs code', 'calculator', "
    "'file explorer', or any Start Menu app). Optionally pass arguments such as a file or folder path.",
    {"name": S("Application name"), "args": S("Optional argument, e.g. a path or URL")},
    ["name"],
    risk_fn=_app_risk,
    category="desktop",
)
def open_app(name: str, args: str = "") -> str:
    extra = [args] if args else []
    label, target, score = resolve_app(name)
    if target is None or score < 0.6:
        if shutil.which(name.strip()):
            _launch(name.strip(), extra)
            return f"Opened {name}."
        return f"Could not find an application called '{name}'."
    if isinstance(target, Path):
        if extra:
            subprocess.Popen(["cmd", "/c", "start", "", str(target), *extra], creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            os.startfile(str(target))
    else:
        _launch(target, extra)
    time.sleep(0.8)
    return f"Opened {label}."


@registry.tool(
    "list_installed_apps",
    "List Start Menu applications, optionally filtered by a search term.",
    {"filter": S("Optional substring to filter by")},
    category="desktop",
)
def list_installed_apps(filter: str = "") -> list[str]:
    names = sorted({p.stem for p in _start_menu_shortcuts().values()})
    return [n for n in names if filter.lower() in n.lower()][:150]


@registry.tool(
    "open_url",
    "Open a URL in the user's browser so THEY can look at it (only when they ask to open/show/go to a site). "
    "Never use this for research or to read a page yourself: that's read_webpage, which works in the background.",
    {"url": S("URL or search query")},
    ["url"],
    category="desktop",
)
def open_url(url: str) -> str:
    if not url.startswith(("http://", "https://")):
        if "." in url and " " not in url:
            url = "https://" + url
        else:
            from urllib.parse import quote_plus

            url = "https://www.google.com/search?q=" + quote_plus(url)
    webbrowser.open(url)
    return f"Opened {url}"


# ---------------------------------------------------------------- windows
def _windows():
    import pygetwindow as gw

    return [w for w in gw.getAllWindows() if w.title.strip() and w.visible]


def _find_window(title: str):
    title_l = title.lower()
    wins = _windows()
    exact = [w for w in wins if title_l in w.title.lower()]
    if exact:
        return exact[0]
    close = difflib.get_close_matches(title_l, [w.title.lower() for w in wins], n=1, cutoff=0.4)
    if close:
        return next(w for w in wins if w.title.lower() == close[0])
    return None


WINDOW_ALIASES = {"vs code": "visual studio code", "vscode": "visual studio code", "code": "visual studio code",
                  "chrome": "google chrome", "edge": "microsoft edge", "explorer": "file explorer",
                  "terminal": "windows powershell", "word": "word", "excel": "excel"}


def find_window_scored(title: str):
    """Best open window for a spoken name -> (window | None, confidence 0-1)."""
    key = re.sub(r"^(the|my)\s+", "", title.lower().strip()).removesuffix(" window").strip()
    key = WINDOW_ALIASES.get(key, key)
    wins = _windows()
    best, best_score = None, 0.0
    for w in wins:
        t = w.title.lower()
        # Titles look like "file.txt - Notepad": match the app part strongly, the whole title too.
        parts = [t] + [p.strip() for p in re.split(r" [-—|] ", t)]
        if any(p == key for p in parts):
            score = 1.0
        elif re.search(rf"\b{re.escape(key)}\b", t):
            score = 0.92
        else:
            score = max(difflib.SequenceMatcher(None, key, p).ratio() for p in parts) * 0.9
        if score > best_score:
            best, best_score = w, score
    return best, best_score


@registry.tool("list_windows","List titles of currently open windows.", category="desktop")
def list_windows() -> list[str]:
    return [w.title for w in _windows()]


def _window_risk(args: dict) -> str:
    return "confirm" if args.get("action") == "close" else "safe"


@registry.tool(
    "window_action",
    "Focus, minimize, maximize, restore or close a window, matched by (partial) title.",
    {
        "title": S("Part of the window title"),
        "action": S("Action", enum=["focus", "minimize", "maximize", "restore", "close"]),
    },
    ["title", "action"],
    risk_fn=_window_risk,
    category="desktop",
)
def window_action(title: str, action: str) -> str:
    w = _find_window(title)
    if not w:
        return f"No window matching '{title}'."
    if action == "focus":
        try:
            if w.isMinimized:
                w.restore()
            w.activate()
        except Exception:
            # Windows blocks focus stealing sometimes; the minimize/restore trick gets around it.
            w.minimize()
            w.restore()
    elif action == "minimize":
        w.minimize()
    elif action == "maximize":
        w.maximize()
    elif action == "restore":
        w.restore()
    elif action == "close":
        w.close()
    time.sleep(0.3)
    return f"{action} -> '{w.title}'"


# ---------------------------------------------------------------- keyboard
def _keys_risk(args: dict) -> str:
    from ..security import DANGEROUS_KEYS

    combo = {k.strip().lower().replace("windows", "win").replace("control", "ctrl") for k in str(args.get("keys", "")).split("+")}
    return "confirm" if any(d <= combo for d in DANGEROUS_KEYS) else "safe"


@registry.tool(
    "type_text",
    "Type text into the currently focused window (optionally focus a window first by title). "
    "Use after opening an app such as Notepad.",
    {
        "text": S("Text to type. Use \\n for new lines."),
        "window_title": S("Optional window to focus before typing"),
    },
    ["text"],
    category="desktop",
)
def type_text(text: str, window_title: str = "") -> str:
    import pyautogui

    if window_title:
        res = window_action(window_title, "focus")
        if res.startswith("No window"):
            return res
        time.sleep(0.5)
    # Paste rather than type key by key: typing raced the window switch and dropped the first character
    # (measured: "Screen tools work" arrived as "creen tools work"). The user's clipboard is put back after.
    if _paste(text.replace("\r\n", "\n").replace("\n", "\r\n")):
        return f"Typed {len(text)} characters."
    pyautogui.write(text.replace("\r\n", "\n"), interval=0.01)  # fallback if the clipboard is busy
    return f"Typed {len(text)} characters."


def _paste(text: str) -> bool:
    import pyautogui
    import win32clipboard as cb

    saved = None
    try:
        cb.OpenClipboard()
        try:
            saved = cb.GetClipboardData(cb.CF_UNICODETEXT) if cb.IsClipboardFormatAvailable(cb.CF_UNICODETEXT) else None
            cb.EmptyClipboard()
            cb.SetClipboardData(cb.CF_UNICODETEXT, text)
        finally:
            cb.CloseClipboard()
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.3)  # let the app read the clipboard before restoring it
        cb.OpenClipboard()
        try:
            cb.EmptyClipboard()
            if saved is not None:
                cb.SetClipboardData(cb.CF_UNICODETEXT, saved)
        finally:
            cb.CloseClipboard()
        return True
    except Exception:  # noqa: BLE001 - clipboard locked by another app
        return False


@registry.tool(
    "press_keys",
    "Press a keyboard shortcut or key, e.g. 'ctrl+s', 'alt+tab', 'enter', 'win+d', 'ctrl+shift+esc'.",
    {"keys": S("Keys joined with +"), "times": S("Repeat count", "integer")},
    ["keys"],
    risk_fn=lambda a: _keys_risk(a),
    category="desktop",
)
def press_keys(keys: str, times: int = 1) -> str:
    import pyautogui

    parts = [k.strip().lower().replace("windows", "win") for k in keys.split("+")]
    for _ in range(max(1, min(times, 50))):
        pyautogui.hotkey(*parts) if len(parts) > 1 else pyautogui.press(parts[0])
        time.sleep(0.05)
    return f"Pressed {keys} x{times}."


@registry.tool(
    "take_screenshot",
    "Capture the screen to a PNG file and return its path.",
    category="desktop",
)
def take_screenshot() -> str:
    import pyautogui

    shots = DATA_DIR / "screenshots"
    shots.mkdir(exist_ok=True)
    path = shots / f"screen_{datetime.now():%Y%m%d_%H%M%S}.png"
    pyautogui.screenshot(str(path))
    return str(path)


@registry.tool(
    "system_status",
    "Get current date/time, CPU, memory, disk and battery status.",
    category="system",
)
def system_status() -> dict:
    import psutil

    batt = psutil.sensors_battery()
    disk = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
    return {
        "time": datetime.now().strftime("%A %d %B %Y, %H:%M"),
        "cpu_percent": psutil.cpu_percent(interval=0.3),
        "memory_percent": psutil.virtual_memory().percent,
        "system_disk_free_gb": round(disk.free / 1e9, 1),
        "battery": f"{batt.percent}% {'charging' if batt.power_plugged else 'on battery'}" if batt else "n/a",
    }
