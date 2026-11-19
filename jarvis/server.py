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

from . import brain, presence
from .agent.core import Agent
from .voice import enroll as voice_enroll
from .voice.mic import FRAME, PREROLL_FRAMES, mic
from .voice.speech import SpeechStream, display_text, spoken_part
from .voice.wake import WakeWord
from .config import DATA_DIR, settings
from .memory import store
from .trace import SILENCE_TAIL, Tracer
from .tools import registry
from .voice import stt, tts

UI_DIR = Path(__file__).resolve().parent / "ui"
# Ways speech recognition writes "Jarvis" (Jervis, Javis, Djarvis, Jarvis's…); "Travis"/"Harvey"/"Davis" don't match.
WAKE_NAME = re.compile(r"\b(?:d?j|ch)[ae]r?\s?v[aeiy]s|\bjarv", re.I)
# Words in JARVIS's own speech that could set off its wake word (its name and sound-alikes).
NAME_ALIKE = re.compile(r"jarv|jerv|javis|travis|marvis|harvey|mavis|davis|service|nervous|\bjar\b", re.I)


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


WAKE_LOG = settings.db_path.parent / "wake.log"
# Things people say to end a voice conversation (also what Whisper tends to invent from faint noise).
END_PHRASES = re.compile(
    r"^\W*(?:no+|nope|nothing|nothing else|that'?s (?:all|it)|that is all|that will be all|that'll be all|stop|"
    r"stop listening|never ?mind|go to sleep|goodbye|bye|ok(?:ay)?|you|thanks?(?: you)?(?: (?:so|very) much)?"
    r"(?: jarvis)?|thanks for watching)\W*$", re.I)


def _wake_log(score: float, frames: int, ok: bool, how: str, heard: str) -> None:
    """A small local record of wake decisions, for tuning (data/wake.log, last ~400 lines)."""
    try:
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} score={score:.2f} frames={frames} {'WAKE' if ok else 'ignored'} via {how} heard={heard[:80]!r}\n"
        old = WAKE_LOG.read_text(encoding="utf-8").splitlines(keepends=True)[-400:] if WAKE_LOG.exists() else []
        WAKE_LOG.write_text("".join(old) + line, encoding="utf-8")
    except OSError:
        pass


def _brain_after_reply(user: str, reply: str, turn=None) -> None:
    """Keep the Second Brain current: today's exchange log + JARVIS's memory pages (only if changed)."""
    hub.tracer.mark("memory", "live", turn=turn)
    try:
        brain.log_exchange(user, reply)
        wrote = brain.sync_memory()
        hub.tracer.mark("memory", "done", turn=turn, vault=bool(brain.root()), memory_synced=bool(wrote))
    except Exception as e:  # noqa: BLE001 - the vault is a mirror; never let it break a reply
        print("second brain:", e)
        hub.tracer.mark("memory", "error", turn=turn, error=str(e)[:160])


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
        self.verifying = False
        self.gen = 0                     # bumped by Stop: anything started earlier quietly ends
        self.stream: SpeechStream | None = None   # the reply currently being spoken sentence by sentence
        self._last_said = ""
        self.conversation = bool(prefs.get("conversation", True))   # keep listening after each spoken reply
        self._audio_sent_at = 0.0
        self.wake_confirmed = self.wake_rejected = 0
        self.wake = WakeWord(self._on_wake, threshold=prefs.get("wake_threshold", settings.wake_threshold),
                             is_muted=self.wake_muted)
        self.hotkeys = ""
        # Live pipeline tracing for /pipeline (stages, timings, cause analysis); finished turns -> data/trace.jsonl
        self.tracer = Tracer(lambda payload: self.emit_threadsafe("trace", payload), DATA_DIR / "trace.jsonl")

    # ------------------------------------------------------------ presence
    def wake_muted(self) -> bool:
        """Checked on every audio frame (not cached), so it can never get stuck."""
        # Not muted while JARVIS is talking or working: saying "Hey JARVIS" then interrupts it.
        return self.listening or self.enrolling or self.verifying

    def speaking(self) -> bool:
        stream_active = self.stream is not None and not self.stream.done
        return tts.local_playing() or time.time() < self.ui_speaking_until or stream_active

    def _sync_wake_mute(self) -> None:  # kept for call sites; muting is now computed live
        pass

    def _on_wake(self, score: float = 1.0, frames: int = 1) -> None:
        """Runs on the wake-word thread."""
        if self.loop:
            asyncio.run_coroutine_threadsafe(self.confirm_wake(score, frames), self.loop)

    async def confirm_wake(self, score: float, frames: int) -> None:
        """Stage 2. A strong, sustained match on the user's own voice profile is accepted outright
        (measured on their recordings: real wakes 0.87-0.97, look-alikes <= 0.14, while Whisper misheard
        1 in 5 real wakes). Borderline matches need the name in a quick transcript of the last ~3 s.
        Either way this takes about a second and never opens a long recording for a false alarm."""
        if self.listening or self.verifying:
            return
        talking = self.speaking()
        interrupting = self.busy or talking
        wt = self.tracer.detached("wake")
        self.tracer.mark("trigger", "done", turn=wt, how="wake word", score=round(score, 2), frames=frames,
                         during="JARVIS talking" if talking else "JARVIS working" if self.busy else None)
        # Echo guard (measured): JARVIS's own voice saying "Jarvis" scored 0.86 on the user's voice profile,
        # so no score can be trusted while the reply being spoken contains the name or a sound-alike.
        # Its voice saying anything else never reached the wake threshold, so other wakes are safe.
        if talking and NAME_ALIKE.search(self.speaking_text()):
            _wake_log(score, frames, False, "echo guard", "(JARVIS's reply mentions its name)")
            self.tracer.mark("verify", "error", turn=wt, how="echo guard", why="JARVIS's own reply says its name")
            self.tracer.end("ignored: echo guard", turn=wt)
            return
        self.tracer.mark("verify", "live", turn=wt)
        self.verifying = True
        fired_at = time.time() - 0.5     # the detector watched ~0.5 s more after the phrase before reporting
        heard, how = "", "voice profile"
        try:
            # Over JARVIS's own voice a real "Hey JARVIS" scores lower (0.55 measured), so the bar drops;
            # a transcript is useless then (it hears JARVIS's words), so only the voice profile counts.
            ok = self.wake.personal and score >= (0.5 if talking else 0.65) and frames >= 3
            if not ok and not talking:
                how = "transcript"
                heard = await asyncio.to_thread(stt.transcribe, mic.snapshot(3.2))
                ok = bool(WAKE_NAME.search(heard))
        except Exception as e:  # noqa: BLE001
            ok, heard = False, f"error: {e}"
        finally:
            self.verifying = False
        _wake_log(score, frames, ok, how, heard)
        self.tracer.mark("verify", "done" if ok else "error", turn=wt, how=how, heard=heard[:80] or None,
                         personal=self.wake.personal)
        if not ok:
            self.wake_rejected += 1
            self.tracer.end("false wake", turn=wt)
            await self.broadcast("activity", {"kind": "info", "text": f"Ignored a false wake ({score:.2f}; heard “{heard[:50] or '…'}”)"})
            return
        self.wake_confirmed += 1
        self.tracer.adopt(wt)
        if interrupting:
            await self.interrupt()
        await self.listen(after_wake=True, since=fired_at)

    async def interrupt(self) -> None:
        """Barge-in: cut JARVIS off (speech, AI work) so the user can speak, then let it settle."""
        await self.stop(quiet=True)
        for _ in range(40):                # the AI thread returns promptly once cancelled
            if not self.busy:
                break
            await asyncio.sleep(0.1)

    async def listen_now(self) -> None:
        """Mic button / orb / hotkey: if JARVIS is talking or working, interrupt it first."""
        if self.busy or self.speaking():
            await self.interrupt()
        await self.listen()

    def speaking_text(self) -> str:
        """Everything spoken in the current reply (the window may still be playing earlier sentences)."""
        return self._last_said

    def talk_from_anywhere(self) -> None:
        """Global hotkey / tray: start listening, bringing JARVIS forward if it was hidden."""
        presence.show_window()
        if self.loop:
            asyncio.run_coroutine_threadsafe(self.listen_now(), self.loop)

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

    async def stop(self, quiet: bool = False) -> None:
        """The Stop button / Esc: end whatever is happening, everywhere, right now."""
        self.gen += 1
        self.agent.cancel()            # AI step, rate-limit wait, pending approvals, running tool
        stt.STOP.set()                 # an in-progress recording
        if self.stream is not None:
            self.stream.cancel()       # sentences still waiting to be spoken
            self.stream = None
        tts.stop_local()               # speech playing through Windows while hidden
        self.ui_speaking_until = 0.0
        await self.broadcast("stopped", {"quiet": quiet})

    def set_wake(self, on: bool) -> None:
        if on:
            if not self.wake.start():
                self.emit_threadsafe("activity", {"kind": "error", "text": f"Wake word unavailable: {self.wake.error}"})
        else:
            self.wake.stop()

    async def broadcast(self, kind: str, data: dict) -> None:
        try:
            self.tracer.observe(kind, data)   # the live pipeline follows the same events the window does
        except Exception as e:  # noqa: BLE001 - tracing must never break JARVIS
            print("trace:", e)
        msg = json.dumps({"type": kind, **data}, default=str)
        for ws in list(self.clients):
            try:
                await ws.send_text(msg)
            except Exception:
                self.clients.discard(ws)

    def emit_threadsafe(self, kind: str, data: dict) -> None:
        if not self.loop:
            return
        asyncio.run_coroutine_threadsafe(self.broadcast(kind, data), self.loop)
        if kind in ("token", "token_reset"):
            self.loop.call_soon_threadsafe(self._stream_input, kind, data.get("text", ""))

    def _stream_input(self, kind: str, text: str) -> None:
        if self.stream is None:
            return
        if kind == "token":
            self.stream.feed(text)
        else:
            self.stream.discard_unspoken()

    async def play_clip(self, audio: bytes, text: str) -> None:
        """One spoken sentence: to the window (which queues clips) or through Windows when hidden."""
        self._last_said += " " + text
        if self.clients and presence.window_visible():
            self._audio_sent_at = time.time()
            # Keep "JARVIS is speaking" true across the queued clips so the follow-up listen waits.
            self.ui_speaking_until = max(self.ui_speaking_until, time.time()) + tts.mp3_seconds(audio) + 0.4
            await self.broadcast("audio", {"mp3": base64.b64encode(audio).decode(), "stream": True})
        else:
            self.tracer.observe("audio", {})
            self.tracer.heard(local=True)
            await asyncio.to_thread(tts.play_local, audio)

    def _speech_queued(self, text: str) -> None:
        """The first spoken sentence is ready and its synthesis has started (streaming speech)."""
        self.tracer.mark("tts", "live", at="tts_start", sentence=text[:80])
        t = self.tracer.current
        if t is not None and "say_ready" not in t.marks:
            self.tracer.set_mark("say_ready", time.time(), t)

    async def say(self, text: str) -> None:
        if not self.voice_reply:
            self.tracer.mark("tts", "skipped", note="voice replies are off")
            self.tracer.mark("heard", "skipped")
            return
        gen = self.gen
        if tts.streaming_supported():
            # Sentence by sentence, synthesised in parallel: the first sentence plays while the rest is
            # still being made. (Measured: a two-sentence weather reply took 3.6 s to start as one clip.)
            stream = self.stream = SpeechStream(self.play_clip, lambda: gen == self.gen, on_first=self._speech_queued)
            stream.feed(text)              # the stream itself keeps only the <say> line
            stream.finish()
            try:
                await stream.player
            except asyncio.CancelledError:  # Stop / barge-in
                pass
            if self.stream is stream:
                self.stream = None
            if not stream.used:
                self.tracer.mark("tts", "skipped", note="nothing to say")
            return
        text, mood = spoken_part(text)   # only what JARVIS would say out loud, never the screen detail
        self._last_said += " " + text
        self._speech_queued(text)
        audio = await tts.speak(text, mood)
        if not audio or gen != self.gen:
            if not audio:
                self.tracer.mark("tts", "error", error="voice synthesis failed (offline, or the edge service dropped it)")
            return
        if self.clients and presence.window_visible():
            self._audio_sent_at = time.time()
            await self.broadcast("audio", {"mp3": base64.b64encode(audio).decode()})
        else:  # hidden in the tray (or no window): speak through Windows directly (mutes wake while playing)
            self.tracer.observe("audio", {})
            self.tracer.heard(local=True)
            await asyncio.to_thread(tts.play_local, audio)

    async def _speech_done(self) -> None:
        """Wait until JARVIS has finished speaking (the window reports when its audio starts and ends)."""
        if time.time() - self._audio_sent_at < 3:      # audio just went to the window: give it a moment to start
            for _ in range(20):
                if self.speaking():
                    break
                await asyncio.sleep(0.1)
        for _ in range(900):
            if not self.speaking():
                break
            await asyncio.sleep(0.1)
        await asyncio.sleep(0.35)                        # let the room go quiet so the mic doesn't hear the tail

    async def chat(self, text: str, spoken: bool = False) -> None:
        text = text.strip()
        if not text:
            return
        gen = self.gen
        self.busy = True
        self._last_said = ""
        if spoken:
            turn = self.tracer.turn("button")
        else:                          # typed in the window (or sent from the pipeline page)
            turn = self.tracer.begin("typed")
            self.tracer.mark("trigger", "done", how="typed")
            for sid in ("verify", "record", "stt"):
                self.tracer.mark(sid, "skipped")
            self.tracer.set_mark("quiet", time.time())
        stream = None
        if self.voice_reply and tts.streaming_supported():
            stream = self.stream = SpeechStream(self.play_clip, lambda: gen == self.gen, on_first=self._speech_queued)
        try:
            await self.broadcast("user", {"text": text, "spoken": spoken})
            reply = await asyncio.to_thread(self.agent.handle, text)
            await self.broadcast("idle", {})
        finally:
            self.busy = False
        if gen != self.gen:            # stopped while working: say nothing more, don't keep listening
            self.tracer.end("stopped", turn=turn)
            await self.broadcast("state", await asyncio.to_thread(self.state))
            return
        asyncio.create_task(asyncio.to_thread(_brain_after_reply, text, display_text(reply), turn))
        if stream is not None and stream.used:
            stream.finish()            # speak the last sentence(s); most of the reply is already playing
            try:
                await stream.player
            except asyncio.CancelledError:  # Stop / barge-in cut the speech off: that's fine
                pass
        else:                          # nothing streamed (instant commands, short answers): speak it whole
            if stream is not None:
                stream.cancel()
            await self.say(reply)
        if self.stream is stream:
            self.stream = None
        if stream is None and not self.voice_reply:
            self.tracer.mark("tts", "skipped", turn=turn, note="voice replies are off")
            self.tracer.mark("heard", "skipped", turn=turn)
        self.tracer.end("answered", turn=turn)
        await self.broadcast("state", await asyncio.to_thread(self.state))
        if spoken and self.conversation and self.voice_reply and gen == self.gen:
            asyncio.create_task(self._follow_up(gen))    # conversation mode: no wake word needed for the next thing

    async def _follow_up(self, gen: int) -> None:
        await self._speech_done()
        if gen == self.gen:
            await self.listen(follow_up=True)

    async def listen(self, after_wake: bool = False, follow_up: bool = False, since: float = 0.0) -> None:
        """Record one utterance and act on it.
        after_wake: the recording starts with ~5 s of buffered audio; `since` (when the wake phrase ended)
                    says where the actual request begins.
        follow_up:  conversation mode: listening again after a reply; silence simply ends the conversation."""
        if self.listening or self.busy:
            return
        gen = self.gen
        self.listening = True
        stt.STOP.clear()
        cur = self.tracer.current
        if after_wake and cur is not None and cur.source == "wake" and not cur.done:
            turn = cur                                   # the wake that was just verified
        else:
            turn = self.tracer.begin("follow-up" if follow_up else "button")
            self.tracer.mark("trigger", "done", how="conversation mode (no wake word)" if follow_up else "mic button / hotkey")
            self.tracer.mark("verify", "skipped", note="no wake word to check")
        self.tracer.mark("record", "live", turn=turn)
        await self.broadcast("listening", {"on": True, "wake": after_wake, "follow_up": follow_up})
        t_sub = time.time()
        try:
            audio = await asyncio.to_thread(
                stt.record_until_silence, on_level=lambda v: self.emit_threadsafe("level", {"v": round(v, 3)}),
                after_wake=after_wake, wait_seconds=7.0 if follow_up else 6.0,
            )
            if after_wake and since and mic.running:
                # keep only what was said after the wake phrase
                buffered = PREROLL_FRAMES * FRAME / stt.RATE
                audio = audio[max(0, int((buffered - (t_sub - since) - 0.2) * stt.RATE)):]
                # Is there a real request after the phrase? Count 50 ms slices clearly above room noise;
                # the tail end of "…vis" alone (under ~0.35 s) doesn't count, or Whisper invents a word for it.
                n = audio.size // 800
                loud = int((np.sqrt((audio[:n * 800].reshape(n, 800) ** 2).mean(axis=1)) > 0.012).sum()) if n else 0
                if loud < 7:
                    audio = audio[:0]
            rec_end = time.time()
            speech_s = round(audio.size / stt.RATE, 2)
            self.tracer.mark("record", "done", turn=turn, speech_s=speech_s, silence_tail_s=SILENCE_TAIL,
                             heard_speech=bool(audio.size))
            self.tracer.set_mark("rec_end", rec_end, turn)
            self.tracer.set_mark("quiet", rec_end - (SILENCE_TAIL if audio.size else 0), turn)
            await self.broadcast("listening", {"on": False, "transcribing": bool(audio.size)})
            if audio.size:
                self.tracer.mark("stt", "live", turn=turn)
                text = await asyncio.to_thread(stt.transcribe, audio)
                self.tracer.mark("stt", "done", turn=turn, at="stt_end", text=text[:140],
                                 engine=f"{settings.stt_engine} · {'whisper-large-v3-turbo' if settings.stt_engine == 'groq' else settings.stt_model}")
            else:
                text = ""
                self.tracer.mark("stt", "skipped", turn=turn, note="no speech after the wake phrase")
        except Exception as e:  # noqa: BLE001
            await self.broadcast("activity", {"kind": "error", "text": f"Voice input failed: {e}"})
            self.tracer.mark("stt", "error", turn=turn, error=str(e)[:160])
            text = ""
        finally:
            self.listening = False
            await self.broadcast("listening", {"on": False})
        if gen != self.gen:            # Stop was pressed while listening / transcribing
            self.tracer.end("stopped", turn=turn)
            return
        if not re.search(r"[a-z0-9]", text, re.I):
            text = ""  # Whisper renders silence as "..." — that's not a request
        if after_wake:
            # Drop any leftover of the wake phrase ("Jarvis", "…vis,", "hey Jarvis").
            text = re.sub(r"^\W*(?:[a-z']+[\s,]+)?j[ae]r?\s?v[iey]s(?:'s)?\b\W*", "", text, flags=re.I).strip()
            if not re.search(r"[a-z0-9]", text, re.I):  # just "Hey JARVIS": acknowledge, then listen
                turn.outcome = "acknowledged (just the wake word)"
                await self.broadcast("final", {"text": "Yes?", "greeting": True})
                await self.say("Yes?")
                self.tracer.end(turn=turn)
                await self._speech_done()
                if gen == self.gen:
                    await self.listen(follow_up=True)
                return
        if follow_up and (not text or END_PHRASES.match(text)):
            turn.text = text
            if re.search(r"thank", text, re.I):
                await self.broadcast("final", {"text": "You're welcome.", "greeting": True})
                await self.say("You're welcome.")
            self.tracer.end("conversation ended" if text else "silence: conversation ended", turn=turn)
            await self.broadcast("conversation", {"on": False})
            return
        if text:
            await self.chat(text, spoken=True)
        else:
            self.tracer.end("nothing heard", turn=turn)
            await self.broadcast("activity", {"kind": "info", "text": "I didn't catch anything."})

    def state(self) -> dict:
        return {
            "brain": self.agent.router.status(),
            "voice_reply": self.voice_reply,
            "conversation": self.conversation,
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
             asyncio.create_task(warm_service()), asyncio.create_task(tts.warm_up())]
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


@app.get("/pipeline")
async def pipeline():
    """Live pipeline: every turn as a node graph with timings and cause analysis (same token as the window)."""
    html = (UI_DIR / "pipeline.html").read_text(encoding="utf-8").replace("__JARVIS_TOKEN__", SESSION_TOKEN)
    return HTMLResponse(html, headers={"Referrer-Policy": "no-referrer", "Cache-Control": "no-cache"})


def pipeline_info() -> dict:
    """What each node is made of, for the node subtitles."""
    from . import skills

    return {
        "stt": "Groq Whisper large-v3-turbo" if settings.stt_engine == "groq" else f"faster-whisper {settings.stt_model} (CPU)",
        "tts": f"edge-tts · {settings.tts_voice}" if settings.tts_engine == "edge" else settings.tts_engine,
        "cloud": settings.cloud.model, "local": settings.local.model, "mode": hub.agent.router.mode,
        "wake": "openWakeWord + your voice profile" if hub.wake.personal else "openWakeWord + transcript check",
        "wake_on": hub.wake.enabled, "silence_tail": SILENCE_TAIL, "tools": len(registry.tools),
        "skills": len(skills.load()), "brain": hub.agent.router.status(),
        "vault": bool(brain.root()), "target_ms": 3000,
    }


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
    await ws.send_text(json.dumps({"type": "trace_history", "turns": await asyncio.to_thread(hub.tracer.snapshot),
                                   "info": pipeline_info()}, default=str))
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            kind = msg.get("type")
            if kind == "chat":
                asyncio.create_task(hub.chat(msg.get("text", "")))
            elif kind == "listen":
                asyncio.create_task(hub.listen_now())
            elif kind == "confirm":
                hub.agent.resolve_confirmation(msg["id"], bool(msg.get("approved")))
            elif kind == "cancel":
                await hub.stop()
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
            elif kind == "conversation_mode":
                hub.conversation = bool(msg.get("on"))
                save_pref("conversation", hub.conversation)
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
                if msg.get("on"):
                    hub.tracer.heard()           # the moment the owner actually starts hearing the reply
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
