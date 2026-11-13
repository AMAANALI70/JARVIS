"""Launch J.A.R.V.I.S.: backend server + native window + tray, hotkeys and wake word.

    python -m jarvis            # window + tray (closing the window hides it to the tray)
    python -m jarvis --tray     # start hidden in the tray (used by "Launch at login")
    python -m jarvis --server   # backend only (open http://127.0.0.1:8765 yourself)
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from .config import DATA_DIR

# Started without a console (pythonw / at login): there is no stdout/stderr, and the first print or
# log line would crash the app silently. Send everything to a log file instead.
if sys.stdout is None or sys.stderr is None:
    _log = open(DATA_DIR / "jarvis.log", "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stdout or _log
    sys.stderr = sys.stderr or _log

import httpx  # noqa: E402
import uvicorn  # noqa: E402

from . import presence  # noqa: E402
from .config import settings  # noqa: E402

URL = f"http://{settings.host}:{settings.port}"


def run_server() -> None:
    uvicorn.run("jarvis.server:app", host=settings.host, port=settings.port, log_level="warning")


def already_running() -> bool:
    try:
        return httpx.get(URL + "/api/ping", timeout=1.5).status_code == 200
    except httpx.HTTPError:
        return False


def show_existing() -> None:
    try:
        httpx.post(URL + "/api/show", headers={"x-jarvis-local": "1"}, timeout=3)
    except httpx.HTTPError:
        pass


def wait_ready(timeout: float = 25) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if already_running():
            return True
        time.sleep(0.3)
    return False


def browser_app_window() -> bool:
    candidates = [
        shutil.which("chrome"), shutil.which("msedge"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ]
    for exe in filter(None, candidates):
        if Path(exe).exists():
            subprocess.Popen([exe, f"--app={URL}", "--window-size=1400,880"])
            return True
    return False


def start_presence(quit_fn) -> None:
    """Tray icon + global hotkeys, wired to the running hub."""
    from .server import hub

    hub.hotkeys = presence.start_hotkeys(hub.talk_from_anywhere)

    def toggle_voice():
        hub.voice_reply = not hub.voice_reply
        hub.emit_threadsafe("state", hub.state())

    def toggle_wake():
        hub.set_wake(not hub.wake.enabled)
        hub.emit_threadsafe("state", hub.state())

    presence.start_tray(
        {"talk": hub.talk_from_anywhere, "toggle_wake": toggle_wake, "toggle_voice": toggle_voice, "quit": quit_fn},
        lambda: {"wake": hub.wake.enabled, "voice": hub.voice_reply},
    )


def main() -> None:
    if "--install" in sys.argv:      # Start Menu + Desktop shortcuts, launch at login
        for p in presence.install(desktop="--no-desktop" not in sys.argv):
            print("created", p)
        return
    if "--uninstall" in sys.argv:
        presence.uninstall()
        print("Shortcuts and launch-at-login removed (your memory in data/ is kept).")
        return
    if "--server" in sys.argv:
        run_server()
        return
    presence.set_app_identity()
    start_hidden = "--tray" in sys.argv
    if already_running():  # one JARVIS at a time: just bring the existing one forward
        print("J.A.R.V.I.S. is already running.")
        if not start_hidden:
            show_existing()
        return

    threading.Thread(target=run_server, daemon=True).start()
    if not wait_ready():
        print("J.A.R.V.I.S. backend failed to start.")
        sys.exit(1)
    print(f"J.A.R.V.I.S. online at {URL}")

    quitting = threading.Event()

    def quit_app():
        quitting.set()
        presence.stop_tray()
        try:
            import webview

            for w in list(webview.windows):
                w.destroy()
        except Exception:
            pass
        time.sleep(0.3)
        os._exit(0)

    try:
        import webview

        window = webview.create_window(
            "J.A.R.V.I.S.", URL, width=1400, height=880, min_size=(980, 640),
            background_color="#06080b", hidden=start_hidden,
        )

        def on_closing():
            # The close button hides to the tray; Quit lives in the tray menu.
            if quitting.is_set():
                return True
            presence.hide_window()
            return False

        window.events.closing += on_closing
        presence.register_window(
            show=lambda: (window.show(), window.restore()),
            hide=lambda: window.hide(),
        )
        if start_hidden:
            presence.mark_hidden()
        start_presence(quit_app)
        threading.Thread(target=presence.apply_window_icon, daemon=True).start()
        webview.start()
    except Exception as e:  # noqa: BLE001
        print(f"Native window unavailable ({e}); using browser app window.")
        presence.register_window(show=browser_app_window, hide=lambda: None)
        start_presence(quit_app)
        if not start_hidden and not browser_app_window():
            import webbrowser

            webbrowser.open(URL)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
