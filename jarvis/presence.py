"""Always-on presence: tray icon, global hotkeys, launch at login, and window show/hide.

The window layer (pywebview) registers its show/hide functions here; the tray, hotkeys and the
wake word call them without knowing which window technology is in use.
"""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path
from typing import Callable

from .config import ROOT, settings

# ------------------------------------------------------------------ window bridge
_show: Callable[[], None] | None = None
_hide: Callable[[], None] | None = None
_visible = True


def register_window(show: Callable[[], None], hide: Callable[[], None]) -> None:
    global _show, _hide
    _show, _hide = show, hide


def show_window() -> None:
    global _visible
    if _show:
        _show()
        _visible = True


def hide_window() -> None:
    global _visible
    if _hide:
        _hide()
        _visible = False


def mark_hidden() -> None:
    """The window was created hidden (started into the tray)."""
    global _visible
    _visible = False


def window_visible() -> bool:
    """True when a visible window is showing the UI (or when no window layer registered, e.g. --server)."""
    return _visible or _show is None


def toggle_window() -> None:
    hide_window() if _visible else show_window()


# ------------------------------------------------------------------ Windows identity (taskbar + title bar icon)
def set_app_identity() -> None:
    """Own taskbar entry + icon instead of being grouped under Python. Call before any window exists."""
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


def apply_window_icon(title: str = "J.A.R.V.I.S.", tries: int = 40) -> None:
    """Give the native window the JARVIS icon (pywebview can't on Windows). Runs in a background thread."""
    import ctypes
    import time

    if not ICO.exists():
        return
    u32 = ctypes.windll.user32
    u32.LoadImageW.restype = ctypes.c_void_p
    big = u32.LoadImageW(None, str(ICO), 1, 256, 256, 0x10)    # IMAGE_ICON, LR_LOADFROMFILE
    small = u32.LoadImageW(None, str(ICO), 1, 32, 32, 0x10)
    for _ in range(tries):
        hwnd = u32.FindWindowW(None, title)
        if hwnd:
            _stamp_window_identity(hwnd)
            u32.SendMessageW(hwnd, 0x0080, 1, ctypes.c_void_p(big))    # WM_SETICON, ICON_BIG
            u32.SendMessageW(hwnd, 0x0080, 0, ctypes.c_void_p(small))  # ICON_SMALL
            return
        time.sleep(0.25)


def _stamp_window_identity(hwnd: int) -> None:
    """The taskbar groups and draws a button by the window's App User Model ID. Without one, Windows uses
    the running program (pythonw.exe), so the button showed Python's icon. These properties make the
    button JARVIS's own: our ID, our icon, and a relaunch command so pinning to the taskbar works."""
    try:
        from win32com.propsys import propsys, pscon

        store = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
        val = propsys.PROPVARIANTType
        store.SetValue(pscon.PKEY_AppUserModel_ID, val(APP_ID))
        store.SetValue(pscon.PKEY_AppUserModel_RelaunchCommand, val(f'"{_pythonw()}" -m jarvis'))
        store.SetValue(pscon.PKEY_AppUserModel_RelaunchDisplayNameResource, val("JARVIS"))
        store.SetValue(pscon.PKEY_AppUserModel_RelaunchIconResource, val(f"{ICO},0"))
        store.Commit()
    except Exception as e:  # noqa: BLE001 - cosmetic; never block startup
        print("window identity:", e)


# ------------------------------------------------------------------ shortcuts (Start Menu, Desktop)
START_MENU = Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs"


def _pythonw() -> Path:
    p = Path(sys.executable).with_name("pythonw.exe")
    return p if p.exists() else Path(sys.executable)


def make_shortcut(path: Path, args: str = "-m jarvis") -> None:
    """A Windows shortcut (.lnk) with the JARVIS icon AND an explicit App User Model ID.

    The ID matters: without it Windows derives the app's identity from the target program (a Python
    launcher), folds JARVIS in with Python, and leaves it out of Start → All apps (search still found it).
    """
    import pythoncom
    from win32com.propsys import propsys, pscon
    from win32com.shell import shell

    pythoncom.CoInitialize()
    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
    link.SetPath(str(_pythonw()))
    link.SetArguments(args)
    link.SetWorkingDirectory(str(ROOT))
    link.SetIconLocation(str(ICO), 0)
    link.SetDescription("JARVIS — personal AI assistant")
    store = link.QueryInterface(propsys.IID_IPropertyStore)
    store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(APP_ID))
    store.Commit()
    path.unlink(missing_ok=True)
    link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(path), 0)


def install(desktop: bool = True) -> list[str]:
    """Start Menu (+ Desktop) shortcuts and launch-at-login. Safe to run again."""
    made = []
    for p in [START_MENU / "JARVIS.lnk"] + ([Path.home() / "Desktop" / "JARVIS.lnk"] if desktop else []):
        p.parent.mkdir(parents=True, exist_ok=True)
        make_shortcut(p)
        made.append(str(p))
    set_autostart(True)
    made.append(str(STARTUP_FILE))
    return made


def uninstall() -> None:
    for p in (START_MENU / "JARVIS.lnk", Path.home() / "Desktop" / "JARVIS.lnk"):
        p.unlink(missing_ok=True)
    set_autostart(False)


# ------------------------------------------------------------------ launch at login
STARTUP_DIR = Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs\Startup"
STARTUP_FILE = STARTUP_DIR / "JARVIS.vbs"


def autostart_enabled() -> bool:
    return STARTUP_FILE.exists()


def set_autostart(on: bool) -> bool:
    """A tiny VBScript in the Startup folder starts JARVIS silently (no console) into the tray."""
    if not on:
        STARTUP_FILE.unlink(missing_ok=True)
        return False
    exe = _pythonw()
    STARTUP_DIR.mkdir(parents=True, exist_ok=True)
    STARTUP_FILE.write_text(
        'Set sh = CreateObject("WScript.Shell")\r\n'
        f'sh.CurrentDirectory = "{ROOT}"\r\n'
        f'sh.Run """{exe}"" -m jarvis --tray", 0, False\r\n',
        encoding="utf-8",
    )
    return True


# ------------------------------------------------------------------ global hotkeys
_hotkeys_ok = False


def start_hotkeys(on_talk: Callable[[], None]) -> str:
    """Returns a status string. Works from any app, even with JARVIS hidden in the tray."""
    global _hotkeys_ok
    try:
        import keyboard

        keyboard.add_hotkey(settings.hotkey_talk, on_talk, suppress=False)
        keyboard.add_hotkey(settings.hotkey_toggle, toggle_window, suppress=False)
        _hotkeys_ok = True
        return f"{settings.hotkey_talk} talk · {settings.hotkey_toggle} show/hide"
    except Exception as e:  # noqa: BLE001
        return f"hotkeys unavailable: {e}"


# ------------------------------------------------------------------ tray icon
_tray = None


ICON_DIR = ROOT / "jarvis" / "ui" / "icons"
ICO = ICON_DIR / "jarvis.ico"
APP_ID = "JARVIS.PersonalAssistant"


def _icon_image():
    from PIL import Image, ImageDraw, ImageFilter

    if (ICON_DIR / "icon-64.png").exists():
        return Image.open(ICON_DIR / "icon-64.png")
    s = 64
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    glow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((10, 10, 54, 54), fill=(95, 215, 255, 150))
    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(5)))
    d = ImageDraw.Draw(img)
    d.ellipse((14, 14, 50, 50), outline=(95, 215, 255, 255), width=3)
    d.ellipse((25, 25, 39, 39), fill=(225, 248, 255, 255))
    return img


def start_tray(actions: dict[str, Callable], state: Callable[[], dict]) -> None:
    """actions: talk, toggle_wake, toggle_voice, quit. state(): {'wake': bool, 'voice': bool}."""
    global _tray
    try:
        import pystray
    except ImportError:
        return
    item = pystray.MenuItem
    menu = pystray.Menu(
        item("Open J.A.R.V.I.S.", lambda: show_window(), default=True),
        item(f"Talk  ({settings.hotkey_talk})", lambda: actions["talk"]()),
        pystray.Menu.SEPARATOR,
        item('Listen for "Hey JARVIS"', lambda: actions["toggle_wake"](), checked=lambda _: state()["wake"]),
        item("Spoken replies", lambda: actions["toggle_voice"](), checked=lambda _: state()["voice"]),
        item("Launch at login", lambda: set_autostart(not autostart_enabled()), checked=lambda _: autostart_enabled()),
        pystray.Menu.SEPARATOR,
        item("Quit", lambda: actions["quit"]()),
    )
    _tray = pystray.Icon("jarvis", _icon_image(), "J.A.R.V.I.S.", menu)
    _tray.run_detached()


def notify(title: str, body: str) -> bool:
    """Tray balloon / toast. Returns False when no tray is running."""
    if _tray is None:
        return False
    try:
        _tray.notify(body, title)
        return True
    except Exception:
        return False


def stop_tray() -> None:
    if _tray is not None:
        threading.Thread(target=_tray.stop, daemon=True).start()
