"""FastAPI backend: WebSocket event bus between the UI and the agent, plus background services."""
from __future__ import annotations

import asyncio
import base64
import json
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
import psutil
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
import secrets
import time

from fastapi import Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

import re

from . import presence
from .agent.core import Agent
from .voice import enroll as voice_enroll
from .voice.wake import WakeWord
from .config import settings
from .memory import store
from .tools import registry
from .voice import stt, tts

UI_DIR = Path(__file__).resolve().parent / "ui"
# Ways speech recognition writes "Jarvis" (Jervis, Javis, Djarvis, Jarvis's…); "Travis"/"Harvey"/"Davis" don't match.
WAKE_NAME = re.compile(r"\b(?:d?j|ch)[ae]r?\s?v[aeiy]s|\bjarv", re.I)


PREFS = settings.db_path.parent / "prefs.json"


def _load_prefs() -> dict:
    try:
        return json.loads(PREFS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_pref(key: str, value) -> None:
    prefs[key] = value
    PREFS.write_text(json.dumps(prefs, indent=1), encoding="utf-8")


prefs = _load_prefs()  # small UI-set preferences that override .env defaults


class Hub:
    """Broadcasts events to every connected UI and owns the single agent instance."""

    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.agent = Agent(self.emit_threadsafe)
        self.voice_reply = settings.tts_engine != "off"
        self.listening = False
        self.busy = False
        self.ui_speaking_until = 0.0     # self-expiring: a lost "speech ended" message can't mute forever
        self.enrolling = False
        self.wake_confirmed = self.wake_rejected = 0
        self.wake = WakeWord(self._on_wake, threshold=prefs.get("wake_threshold", settings.wake_threshold),
                             is_muted=self.wake_muted)
        self.hotkeys = ""

    # ------------------------------------------------------------ presence
    def wake_muted(self) -> bool:
        """Checked on every audio frame (not cached), so it can never get stuck."""
        return (self.listening or self.busy or self.enrolling or tts.local_playing()
                or time.time() < self.ui_speaking_until)

    def _sync_wake_mute(self) -> None:  # kept for call sites; muting is now computed live
        pass

    def _on_wake(self) -> None:
        """Runs on the wake-word thread."""
        if self.loop:
            asyncio.run_coroutine_threadsafe(self.listen(after_wake=True), self.loop)

    def talk_from_anywhere(self) -> None:
        """Global hotkey / tray: start listening, bringing JARVIS forward if it was hidden."""
        presence.show_window()
        if self.loop:
            asyncio.run_coroutine_threadsafe(self.listen(), self.loop)

    # ------------------------------------------------------------ voice enrollment
    async def enroll(self, msg: dict, ws: WebSocket) -> None:
        en = voice_enroll
        action = msg.get("action")
        reply = {"type": "enroll", "action": action}
        try:
            if action == "record":
                kind = msg.get("kind", "positive")
                secs = 6.0 if kind == "talk" else 2.4
                self.enrolling = True
                try:
                    audio = await asyncio.to_thread(stt.record_fixed, secs,
                                                    lambda v: self.emit_threadsafe("level", {"v": round(v, 3)}))
                finally:
                    self.enrolling = False
                peak = float(np.abs(audio).max()) if audio.size else 0.0
                if peak < 0.01:
                    reply.update(ok=False, error="I couldn't hear anything. Check the microphone and try again.")
                else:
                    (en.add_positive if kind == "positive" else en.add_negative)(audio)
                    reply.update(ok=True, kind=kind, peak=round(peak, 3))
            elif action == "train":
                info = await asyncio.to_thread(en.train)
                self.wake.reload()
                reply.update(ok=True, info=info)
            elif action == "reset":
                await asyncio.to_thread(en.reset)
                self.wake.reload()
                reply.update(ok=True)
            reply["counts"] = en.counts()
        except Exception as e:  # noqa: BLE001
            reply.update(ok=False, error=str(e))
        await ws.send_text(json.dumps(reply, default=str))
        if action in {"train", "reset"}:
            await asyncio.sleep(0.3)  # let the wake thread pick up the new verifier
            await self.broadcast("state", await asyncio.to_thread(self.state))

    def set_wake(self, on: bool) -> None:
        if on:
            if not self.wake.start():
                self.emit_threadsafe("activity", {"kind": "error", "text": f"Wake word unavailable: {self.wake.error}"})
        else:
            self.wake.stop()

    async def broadcast(self, kind: str, data: dict) -> None:
        msg = json.dumps({"type": kind, **data}, default=str)
        for ws in list(self.clients):
            try:
                await ws.send_text(msg)
            except Exception:
                self.clients.discard(ws)

    def emit_threadsafe(self, kind: str, data: dict) -> None:
        if self.loop:
            asyncio.run_coroutine_threadsafe(self.broadcast(kind, data), self.loop)

    async def say(self, text: str) -> None:
        if not self.voice_reply:
            return
        audio = await tts.speak(text)
        if not audio:
            return
        if self.clients and presence.window_visible():
            await self.broadcast("audio", {"mp3": base64.b64encode(audio).decode()})
        else:  # hidden in the tray (or no window): speak through Windows directly (mutes wake while playing)
            await asyncio.to_thread(tts.play_local, audio)

    async def chat(self, text: str, spoken: bool = False) -> None:
        text = text.strip()
        if not text:
            return
        self.busy = True
        self._sync_wake_mute()
        try:
            await self.broadcast("user", {"text": text, "spoken": spoken})
            reply = await asyncio.to_thread(self.agent.handle, text)
            await self.broadcast("idle", {})
        finally:
            self.busy = False
        await self.say(reply)
        self._sync_wake_mute()
        await self.broadcast("state", self.state())

    async def listen(self, after_wake: bool = False) -> None:
        if self.listening or self.busy:
            return
        self.listening = True
        self._sync_wake_mute()
        await self.broadcast("listening", {"on": True, "wake": after_wake})
        try:
            audio = await asyncio.to_thread(
                stt.record_until_silence, on_level=lambda v: self.emit_threadsafe("level", {"v": round(v, 3)}),
                after_wake=after_wake,
            )
            await self.broadcast("listening", {"on": False, "transcribing": True})
            text = await asyncio.to_thread(stt.transcribe, audio)
        except Exception as e:  # noqa: BLE001
            await self.broadcast("activity", {"kind": "error", "text": f"Voice input failed: {e}"})
            text = ""
        finally:
            self.listening = False
            await self.broadcast("listening", {"on": False})
            self._sync_wake_mute()
        if not re.search(r"[a-z0-9]", text, re.I):
            text = ""  # Whisper renders silence as "..." — that's not a request
        if after_wake:
            # Stage 2: the recording starts ~1.6 s before the trigger, so it contains the wake phrase.
            # No Jarvis-like name in the transcript = a look-alike ("Hey Travis") or noise: ignore silently.
            if not WAKE_NAME.search(text):
                self.wake_rejected += 1
                await self.broadcast("activity", {"kind": "info", "text": f"Ignored a false wake (heard: “{text[:60] or '…'}”)"})
                await self.broadcast("idle", {})
                return
            self.wake_confirmed += 1
            # The pre-roll holds the wake phrase itself; keep only what came after it.
            # Whisper hears the wake phrase many ways ("hey Jarvis", "here Jarvis", "a Jervis"…):
            # drop up to one leading word plus any Jarvis-like name.
            text = re.sub(r"^\W*(?:[a-z']+[\s,]+)?j[ae]r?\s?v[iey]s(?:'s)?\b\W*", "", text, flags=re.I).strip()
            if not re.search(r"[a-z0-9]", text, re.I):  # just "Hey JARVIS": acknowledge, then listen for the actual request
                await self.broadcast("final", {"text": "Yes?", "greeting": True})
                await self.say("Yes?")
                await asyncio.sleep(0.9)  # let "Yes?" finish so the mic doesn't hear it
                await self.listen()
                return
        if text:
            await self.chat(text, spoken=True)
        else:
            await self.broadcast("activity", {"kind": "info", "text": "I didn't catch anything."})

    def state(self) -> dict:
        return {
            "brain": self.agent.router.status(),
            "voice_reply": self.voice_reply,
            "tasks": store.tasks(),
            "reminders": store.pending_reminders()[:10],
            "facts": store.facts(30),
            "tools": [{"name": t.name, "category": t.category, "risk": t.risk} for t in registry.tools.values()],
            "user": settings.user_name,
            "memory_path": str(settings.db_path),
            "presence": {
                "wake": self.wake.enabled, "wake_error": self.wake.error,
                "wake_muted": self.wake_muted(), "wake_peak": round(self.wake.peak, 3),
                "wake_threshold": self.wake.threshold, "wake_personal": self.wake.personal,
                "wake_confirmed": self.wake_confirmed, "wake_rejected": self.wake_rejected,
                "enrolled": voice_enroll.counts(),
                "autostart": presence.autostart_enabled(),
                "hotkey_talk": settings.hotkey_talk, "hotkey_toggle": settings.hotkey_toggle,
                "hotkeys": self.hotkeys,
            },
        }


hub = Hub()


async def reminder_service() -> None:
    while True:
        try:
            for r in store.due_reminders():
                store.mark_fired(r["id"])
                await hub.broadcast("reminder", {"id": r["id"], "text": r["text"]})
                await hub.say(f"Pardon the interruption, {settings.user_name}. Reminder: {r['text']}")
                _notify("J.A.R.V.I.S. reminder", r["text"])
        except Exception as e:  # noqa: BLE001
            print("reminder service:", e)
        await asyncio.sleep(10)


def _notify(title: str, body: str) -> None:
    """Windows toast via PowerShell (no extra dependency)."""
    import subprocess

    safe_t, safe_b = title.replace("'", "''"), body.replace("'", "''")
    ps = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
        "$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        f"$x = $t.GetElementsByTagName('text'); $x.Item(0).AppendChild($t.CreateTextNode('{safe_t}')) > $null;"
        f"$x.Item(1).AppendChild($t.CreateTextNode('{safe_b}')) > $null;"
        "$n = [Windows.UI.Notifications.ToastNotification]::new($t);"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('J.A.R.V.I.S.').Show($n)"
    )
    subprocess.Popen(["powershell", "-NoProfile", "-Command", ps], creationflags=subprocess.CREATE_NO_WINDOW)


def ensure_ollama() -> None:
    """Start the local model server (hidden) if JARVIS uses Ollama and it isn't running yet."""
    import shutil
    import subprocess

    import httpx

    if "11434" not in settings.local.base_url:
        return
    try:
        httpx.get("http://127.0.0.1:11434/api/version", timeout=1.5)
        return
    except httpx.HTTPError:
        pass
    exe = shutil.which("ollama") or str(Path.home() / r"AppData\Local\Programs\Ollama\ollama.exe")
    if Path(exe).exists():
        subprocess.Popen([exe, "serve"], creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


async def warm_service() -> None:
    """Keep the local model resident with its prompt cached (no-op for non-Ollama setups)."""
    while True:
        if hub.agent.router.mode != "cloud":
            await asyncio.to_thread(hub.agent.warm_local)
        await asyncio.sleep(240)


async def telemetry_service() -> None:
    psutil.cpu_percent()
    while True:
        await asyncio.sleep(2)
        if hub.clients:
            vm = psutil.virtual_memory()
            await hub.broadcast("telemetry", {
                "cpu": psutil.cpu_percent(), "ram": vm.percent,
                "wake": {"on": hub.wake.enabled, "muted": hub.wake_muted(), "peak": round(hub.wake.peak, 3),
                         "frames": hub.wake.frames},
            })


@asynccontextmanager
async def lifespan(_: FastAPI):
    hub.loop = asyncio.get_running_loop()
    tasks = [asyncio.create_task(reminder_service()), asyncio.create_task(telemetry_service()),
             asyncio.create_task(warm_service())]
    stt.warm_up()
    await asyncio.to_thread(ensure_ollama)
    if settings.wake_word:
        await asyncio.to_thread(hub.set_wake, True)
    yield
    hub.wake.stop()
    for t in tasks:
        t.cancel()


app = FastAPI(lifespan=lifespan)
app.mount("/ui", StaticFiles(directory=UI_DIR), name="ui")


# ---------------------------------------------------------------- local-only security
# Browsers let ANY website open a WebSocket to 127.0.0.1, so the socket is guarded three ways:
#  1. Host header must be this machine (blocks DNS-rebinding),
#  2. Origin must be JARVIS's own page (blocks other sites),
#  3. a random per-launch token, embedded only in the served page, must accompany the socket.
SESSION_TOKEN = secrets.token_urlsafe(32)
ALLOWED_HOSTS = {f"127.0.0.1:{settings.port}", f"localhost:{settings.port}"}
ALLOWED_ORIGINS = {f"http://{h}" for h in ALLOWED_HOSTS}
LOCAL_HEADER = "x-jarvis-local"  # a custom header forces a CORS preflight, which this server never approves


def _host_ok(headers) -> bool:
    return headers.get("host", "") in ALLOWED_HOSTS


@app.middleware("http")
async def guard_and_cache(request, call_next):
    if not _host_ok(request.headers):
        return PlainTextResponse("Forbidden", status_code=403)
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/ui/"):
        response.headers["Cache-Control"] = "no-cache"  # edits show up on reload (no stale app.js)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/")
async def index():
    html = (UI_DIR / "index.html").read_text(encoding="utf-8").replace("__JARVIS_TOKEN__", SESSION_TOKEN)
    return HTMLResponse(html, headers={"Referrer-Policy": "no-referrer"})


def _local_call(request: Request) -> bool:
    return request.headers.get(LOCAL_HEADER) == "1" or request.headers.get("x-jarvis-token") == SESSION_TOKEN


@app.get("/api/ping")
async def api_ping():
    return {"ok": True}  # liveness only: reveals nothing


@app.get("/api/state")
async def api_state(request: Request):
    if not _local_call(request):
        return PlainTextResponse("Forbidden", status_code=403)
    return await asyncio.to_thread(hub.state)


@app.post("/api/show")
async def api_show(request: Request):
    """A second launch asks the running JARVIS to come forward instead of starting twice."""
    if not _local_call(request):
        return PlainTextResponse("Forbidden", status_code=403)
    await asyncio.to_thread(presence.show_window)
    return {"ok": True}


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    origin = ws.headers.get("origin")
    if (not _host_ok(ws.headers) or (origin is not None and origin not in ALLOWED_ORIGINS)
            or not secrets.compare_digest(ws.query_params.get("t", ""), SESSION_TOKEN)):
        await ws.close(code=1008)  # policy violation
        return
    await ws.accept()
    hub.clients.add(ws)
    await ws.send_text(json.dumps({"type": "state", **(await asyncio.to_thread(hub.state))}, default=str))
    history = await asyncio.to_thread(store.recent_messages, 40)  # chat history survives restarts
    await ws.send_text(json.dumps({"type": "history", "messages": history}, default=str))
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            kind = msg.get("type")
            if kind == "chat":
                asyncio.create_task(hub.chat(msg.get("text", "")))
            elif kind == "listen":
                asyncio.create_task(hub.listen())
            elif kind == "confirm":
                hub.agent.resolve_confirmation(msg["id"], bool(msg.get("approved")))
            elif kind == "cancel":
                hub.agent.cancel()
            elif kind == "set_mode" and msg.get("mode") in {"auto", "local", "cloud"}:
                hub.agent.router.mode = msg["mode"]
                await hub.broadcast("state", await asyncio.to_thread(hub.state))
            elif kind == "voice_reply":
                hub.voice_reply = bool(msg.get("on"))
                await hub.broadcast("state", await asyncio.to_thread(hub.state))
            elif kind == "wake":
                await asyncio.to_thread(hub.set_wake, bool(msg.get("on")))
                await hub.broadcast("state", await asyncio.to_thread(hub.state))
            elif kind == "autostart":
                presence.set_autostart(bool(msg.get("on")))
                await hub.broadcast("state", await asyncio.to_thread(hub.state))
            elif kind == "enroll":
                asyncio.create_task(hub.enroll(msg, ws))
            elif kind == "wake_threshold":
                value = float(np.clip(float(msg.get("value", 0.35)), 0.15, 0.9))
                hub.wake.threshold = value
                save_pref("wake_threshold", value)
                await hub.broadcast("state", await asyncio.to_thread(hub.state))
            elif kind == "playback":  # UI reports its own speech so the wake word ignores JARVIS's voice
                # The page reports how long its audio is; never trust it for more than that (+ margin, max 90 s).
                secs = min(float(msg.get("seconds") or 30), 90.0)
                hub.ui_speaking_until = time.time() + secs + 1.5 if msg.get("on") else 0.0
            elif kind == "greet":
                asyncio.create_task(greet(ws))
    except WebSocketDisconnect:
        pass
    finally:
        hub.clients.discard(ws)


async def greet(ws: WebSocket) -> None:
    from datetime import datetime

    h = datetime.now().hour
    part = "morning" if h < 12 else "afternoon" if h < 18 else "evening"
    n_tasks = len(store.tasks())
    text = f"Good {part}, {settings.user_name}. All systems online."
    if n_tasks:
        text += f" You have {n_tasks} open task{'s' if n_tasks != 1 else ''}."
    try:
        await ws.send_text(json.dumps({"type": "final", "text": text, "greeting": True}))
        # Starting hidden (e.g. at sign-in): greet silently. Speaking into a hidden page is what used to
        # leave the wake word muted.
        if hub.voice_reply and presence.window_visible() and (audio := await tts.speak(text)):
            await ws.send_text(json.dumps({"type": "audio", "mp3": base64.b64encode(audio).decode()}))
    except Exception:
        pass  # window closed before the greeting finished
