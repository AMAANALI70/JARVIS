"""Live pipeline tracing: every request is a *turn* that flows through named stages.

The pipeline page (/pipeline) draws these stages as a node graph and lights them up in real time; the
timings and spans feed its latency breakdown and cause analysis ("why did that take 9 seconds?").

Stages, in flow order:
  trigger -> verify -> record -> stt -> reflex -+-> (instant) ---------------------------> guard -> tools -> say
                                                +-> skill -> router -> llm <-> guard -> tools -+
  say -> tts -> heard ; say -> memory

Most of a turn is *observed* from the events the hub already broadcasts (route chosen, tool calls, tokens,
final reply, audio sent); the hub adds explicit marks for what isn't broadcast (wake check, recording,
transcription, the UI reporting that audio started playing). Finished turns are appended to
data/trace.jsonl so slow turns can still be analysed after a restart.
"""
from __future__ import annotations

import json
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

STAGES = ["trigger", "verify", "record", "stt", "reflex", "skill", "router", "llm", "guard", "tools",
          "say", "tts", "heard", "memory"]
SILENCE_TAIL = 1.2      # stt.record_until_silence waits this long after you stop talking (end-of-turn)
KEEP = 60               # turns kept in memory / sent to a newly opened pipeline page


def _now() -> float:
    return time.time()


class Turn:
    def __init__(self, tid: int, source: str):
        self.id = tid
        self.source = source            # wake | button | follow-up | typed
        self.t0 = _now()
        self.marks: dict[str, float] = {}       # quiet, stt_end, agent, say_ready, audio, heard, final, end
        self.stages: dict[str, dict] = {}
        self.spans: list[dict] = []             # waterfall bars: {lane, label, start, end, kind}
        self.text = ""
        self.reply = ""
        self.said = ""
        self.mood = ""
        self.route = ""
        self.skill = ""
        self.outcome = ""                       # answered | instant | false wake | nothing heard | stopped | error …
        self.errors: list[str] = []
        self.waits: list[float] = []            # rate-limit waits (s)
        self.llm_steps = 0
        self.done = False
        self._step_open: dict | None = None
        self._tools_open: dict[str, dict] = {}
        self._confirm_open: dict | None = None

    # ------------------------------------------------------------ helpers
    def rel(self, t: float | None) -> int | None:
        return None if t is None else int(round((t - self.t0) * 1000))

    def stage(self, sid: str, status: str, **detail) -> None:
        st = self.stages.setdefault(sid, {"status": "idle", "start": None, "end": None, "detail": {}})
        now = _now()
        if status == "live" and st["start"] is None:
            st["start"] = now
        if status in ("done", "error", "skipped") and st["end"] is None:
            st["end"] = now
            if st["start"] is None:
                st["start"] = now if status == "skipped" else st["end"]
        st["status"] = status
        st["detail"].update({k: v for k, v in detail.items() if v is not None})

    def span(self, lane: str, label: str, start: float, end: float | None, kind: str = "work") -> dict:
        s = {"lane": lane, "label": label, "start": start, "end": end, "kind": kind}
        self.spans.append(s)
        return s

    def to_dict(self) -> dict:
        stages = {}
        for sid, st in self.stages.items():
            ms = None
            if st["start"] is not None and st["end"] is not None:
                ms = int(round((st["end"] - st["start"]) * 1000))
            stages[sid] = {"status": st["status"], "start": self.rel(st["start"]), "end": self.rel(st["end"]),
                           "ms": ms, "detail": st["detail"]}
        return {
            "id": self.id, "source": self.source, "t0": self.t0, "done": self.done,
            "marks": {k: self.rel(v) for k, v in self.marks.items()},
            "stages": stages,
            "spans": [{**s, "start": self.rel(s["start"]), "end": self.rel(s["end"])} for s in self.spans],
            "text": self.text, "reply": self.reply[:4000], "said": self.said, "mood": self.mood,
            "route": self.route, "skill": self.skill, "outcome": self.outcome, "errors": self.errors[-6:],
            "waits": self.waits, "llm_steps": self.llm_steps, "latency": self.latency(),
        }

    def latency(self) -> dict:
        """'You go quiet -> you hear JARVIS', split into consecutive segments (ms)."""
        m = self.marks
        quiet = m.get("quiet")
        heard = m.get("heard") or m.get("audio") or m.get("final")
        if quiet is None or heard is None or heard < quiet:
            return {}
        seg: list[tuple[str, float]] = []
        cursor = quiet
        def take(name: str, until: float | None) -> None:
            nonlocal cursor
            if until is not None:
                until = min(until, heard)   # segments never run past the end point
            if until is not None and until > cursor:
                seg.append((name, until - cursor))
                cursor = until
        if self.source != "typed":
            take("end_of_turn", m.get("rec_end"))
            take("stt", m.get("stt_end"))
        first_answer = m.get("say_ready") or m.get("final")
        take("think", first_answer)
        take("tts", m.get("audio"))
        take("playback", heard)
        total = heard - quiet
        return {"total": int(round(total * 1000)), "via": "heard" if m.get("heard") else "audio" if m.get("audio") else "shown",
                "segments": [{"name": n, "ms": int(round(d * 1000))} for n, d in seg]}


class Tracer:
    """Thread-safe: marks arrive from the event loop, the agent thread and the speech player."""

    def __init__(self, send: Callable[[dict], None], log_path: Path | None = None):
        self.send = send                # broadcasts {"turn": {...}} to the pipeline page(s)
        self.log_path = log_path
        self.lock = threading.RLock()
        self.turns: deque[Turn] = deque(maxlen=KEEP)
        self.current: Turn | None = None
        self.next_id = 1
        self._load()

    # ------------------------------------------------------------ persistence
    def _load(self) -> None:
        if not self.log_path or not self.log_path.exists():
            return
        try:
            lines = self.log_path.read_text(encoding="utf-8").splitlines()[-KEEP * 2:]
            by_id: dict[int, dict] = {}
            for line in lines:          # a turn can be saved twice (late playback report): newest wins
                if line.strip():
                    t = json.loads(line)
                    by_id[t["id"]] = t
            self.history = sorted(by_id.values(), key=lambda t: t["id"])[-KEEP:]
            if self.history:
                self.next_id = max(t["id"] for t in self.history) + 1
        except (OSError, ValueError, KeyError):
            self.history = []

    def _persist(self, t: Turn) -> None:
        if not self.log_path:
            return
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(t.to_dict(), ensure_ascii=False, default=str) + "\n")
            # keep the file small: rewrite to the last 500 turns once it grows past 2 MB
            if self.log_path.stat().st_size > 2_000_000:
                lines = self.log_path.read_text(encoding="utf-8").splitlines()[-500:]
                self.log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass

    def snapshot(self) -> list[dict]:
        with self.lock:
            live = [t.to_dict() for t in self.turns]
            past = [h for h in getattr(self, "history", []) if h["id"] not in {t["id"] for t in live}]
            return (past + live)[-KEEP:]

    # ------------------------------------------------------------ turn lifecycle
    def begin(self, source: str) -> Turn:
        with self.lock:
            if self.current and not self.current.done:
                self._end(self.current, self.current.outcome or "superseded")
            t = Turn(self.next_id, source)
            self.next_id += 1
            self.turns.append(t)
            self.current = t
            self._push(t)
            return t

    def detached(self, source: str) -> Turn:
        """A turn that doesn't (yet) replace the current one: a wake being checked while JARVIS is still
        answering. adopt() makes it current if the wake is real; end() closes it if it was false."""
        with self.lock:
            t = Turn(self.next_id, source)
            self.next_id += 1
            self.turns.append(t)
            self._push(t)
            return t

    def adopt(self, t: Turn) -> None:
        with self.lock:
            if self.current is not None and self.current is not t and not self.current.done:
                self._end(self.current, "interrupted")
            self.current = t

    def set_mark(self, name: str, when: float, turn: Turn | None = None) -> None:
        with self.lock:
            t = turn or self.current
            if t is not None:
                t.marks[name] = when
                self._push(t)

    def heard(self, local: bool = False) -> None:
        """The window reported its audio started playing (or Windows began playing it while hidden)."""
        with self.lock:
            t = self.current
            if t is None or "heard" in t.marks or ("audio" not in t.marks and not local):
                return
            now = _now()
            t.marks["heard"] = now
            t.marks.setdefault("audio", now)
            t.stage("heard", "done", via="Windows audio (window hidden)" if local else "the JARVIS window")
            self._push(t)
            if t.done:          # the window reports playback after the turn closed: save the true latency too
                self._persist(t)

    def turn(self, source: str = "typed") -> Turn:
        """The open turn, or a new one (e.g. a request typed in the window)."""
        with self.lock:
            if self.current is None or self.current.done:
                return self.begin(source)
            return self.current

    def mark(self, stage: str | None = None, status: str = "done", turn: Turn | None = None, at: str | None = None,
             **detail) -> None:
        with self.lock:
            t = turn or self.current
            if t is None:
                return
            if stage:
                t.stage(stage, status, **detail)
            if at:
                t.marks[at] = _now()
            self._push(t)

    def end(self, outcome: str = "", turn: Turn | None = None) -> None:
        with self.lock:
            t = turn or self.current
            if t and not t.done:
                self._end(t, outcome)

    def _end(self, t: Turn, outcome: str) -> None:
        t.outcome = t.outcome or outcome
        now = _now()
        tts = t.stages.get("tts")
        if (tts and tts["status"] in ("live", "done") and "audio" not in t.marks
                and t.outcome not in ("stopped", "interrupted")):
            t.stage("tts", "error", error="no audio: the online voice didn't answer (tried twice), so this reply was silent")
            t.errors.append("Voice synthesis produced no audio: the reply was silent")
        for sid, st in t.stages.items():   # anything left running stops here
            if st["status"] == "live":
                t.stage(sid, "done" if outcome not in ("stopped", "error") else "error")
        for s in t.spans:
            if s["end"] is None:
                s["end"] = now
        t.marks.setdefault("end", now)
        t.done = True
        self._push(t)
        self._persist(t)

    def _push(self, t: Turn) -> None:
        try:
            self.send({"turn": t.to_dict()})
        except Exception:  # noqa: BLE001 - tracing must never break JARVIS
            pass

    # ------------------------------------------------------------ observe hub events
    def observe(self, kind: str, data: dict) -> None:
        """Called with every event the hub broadcasts (on the event loop)."""
        if kind in ("trace", "telemetry", "level", "state", "history", "presence"):
            return
        with self.lock:
            t = self.current
            if t is None or (t.done and kind not in ("audio",)):
                return
            now = _now()
            if kind == "user":
                t.text = data.get("text", "")
                t.marks.setdefault("agent", now)
            elif kind == "brain":
                where = data.get("where")
                if where == "reflex":
                    t.route = "reflex"
                    parts = (data.get("label") or "").split(" · ")
                    t.stage("reflex", "done", hit=True, intent=parts[1] if len(parts) > 1 else None,
                            confidence=data.get("confidence"))
                    for sid in ("skill", "router", "llm"):
                        t.stage(sid, "skipped")
                else:
                    t.route = data.get("label", where or "")
                    if t.stages.get("reflex", {}).get("status") != "done":
                        t.stage("reflex", "done", hit=False, note="no instant match: passed to the AI")
                    if "skill" not in t.stages:
                        t.stage("skill", "skipped", note="no skill matched")
                    t.stage("router", "done", brain=data.get("label"), where=where)
            elif kind == "activity":
                text, k = data.get("text", ""), data.get("kind")
                if text.startswith("Using skill: "):
                    t.skill = text.split(": ", 1)[1]
                    if "reflex" not in t.stages:
                        t.stage("reflex", "done", hit=False, note="no instant match: passed to the AI")
                    t.stage("skill", "done", name=t.skill)
                elif text.endswith("tools in scope"):
                    t.stage("router", "live", tools=int(text.split()[0]) if text.split()[0].isdigit() else None)
                elif k == "error":
                    t.errors.append(text)
                    t.stage("llm" if t.route != "reflex" else "reflex", "live", error=text[:200])
                elif k == "plan" and t._step_open:
                    t._step_open["note"] = text[:160]
            elif kind == "ratelimit":
                secs = float(data.get("seconds") or 0)
                t.waits.append(secs)
                t.span("llm", f"rate limit {secs:.0f}s", now, now + secs, "wait")
                if t._step_open is not None and "first" not in t._step_open:
                    t._step_open["waited"] = t._step_open.get("waited", 0.0) + secs  # not the model's slowness
                t.stage("llm", "live", waiting=sum(t.waits))
            elif kind == "thinking":
                t.llm_steps = int(data.get("step") or t.llm_steps + 1)
                if t._step_open and t._step_open["end"] is None:
                    t._step_open["end"] = now
                t._step_open = t.span("llm", f"step {t.llm_steps}", now, None, "llm")
                t.stage("llm", "live", steps=t.llm_steps)
            elif kind == "token":
                if t._step_open is not None and "first" not in t._step_open:
                    t._step_open["first"] = t.rel(now)
                    if "first_token" not in t.marks:
                        t.marks["first_token"] = now
                        waited = t._step_open.get("waited", 0.0)
                        t.stage("llm", "live", first_token_ms=max(0, int((now - t._step_open["start"] - waited) * 1000)))
                return  # no push per token
            elif kind == "token_reset":
                if t._step_open and t._step_open["end"] is None:
                    t._step_open["end"] = now
            elif kind == "confirm":
                t._confirm_open = t.span("guard", f"waiting for you: {data.get('tool')}", now, None, "wait")
                t.stage("guard", "live", waiting_for=data.get("tool"), reason=data.get("reason") or None)
            elif kind == "tool_start":
                if t._confirm_open is None:
                    gd = t.stages.get("guard")
                    if not gd or gd["status"] != "live":
                        t.stage("guard", "done", note=f"{data.get('risk', 'safe')}: no approval needed"
                                if data.get("risk") != "confirm" else None)
                if t._step_open and t._step_open["end"] is None:
                    t._step_open["end"] = now
                t._tools_open[data.get("id", "")] = t.span("tools", data.get("name", "tool"), now, None, "tool")
                calls = t.stages.get("tools", {}).get("detail", {}).get("calls", []) + [data.get("name")]
                t.stage("tools", "live", calls=calls)
            elif kind == "tool_end":
                if t._confirm_open is not None:
                    t._confirm_open["end"] = t._confirm_open["end"] or now
                    declined = data.get("result") == "Declined by user"
                    t.stage("guard", "error" if declined else "done",
                            approved=not declined, waited_ms=int((now - t._confirm_open["start"]) * 1000))
                    t._confirm_open = None
                s = t._tools_open.pop(data.get("id", ""), None)
                if s:
                    s["end"] = now
                    s["ok"] = bool(data.get("ok", True))
                    if not s["ok"]:
                        s["kind"] = "error"
                        t.errors.append(f"{data.get('name')}: {str(data.get('result', ''))[:140]}")
                if not t._tools_open:
                    t.stage("tools", "done")
            elif kind == "final":
                if data.get("greeting"):
                    return
                from .voice.speech import spoken_part
                t.reply = data.get("text", "")
                said, mood = spoken_part(t.reply)
                t.said, t.mood = said[:400], mood or ""
                t.marks.setdefault("final", now)
                if t._step_open and t._step_open["end"] is None:
                    t._step_open["end"] = now
                if t.route != "reflex":
                    t.stage("llm", "done", steps=t.llm_steps)
                if "tools" not in t.stages:
                    t.stage("tools", "skipped", note="no tools needed")
                if "guard" not in t.stages:
                    t.stage("guard", "skipped")
                t.stage("say", "done", mood=t.mood or "plain", tagged=t.said != t.reply)
                if t.route == "reflex":
                    t.outcome = t.outcome or "instant"
            elif kind == "audio":
                if "audio" not in t.marks:
                    t.marks["audio"] = now
                    t.stage("tts", "done", first_audio=True)
                    t.stage("heard", "live")
                    if t.marks.get("tts_start"):
                        t.span("tts", "first clip", t.marks["tts_start"], now, "tts")
                t.stage("tts", "done", clips=t.stages["tts"]["detail"].get("clips", 0) + 1)
            elif kind == "stopped":
                t.outcome = "stopped"
                self._end(t, "stopped")
                return
            elif kind == "idle":
                t.marks.setdefault("idle", now)
            self._push(t)
