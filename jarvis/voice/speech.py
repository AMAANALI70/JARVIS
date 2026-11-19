"""Streaming speech: speak a reply sentence by sentence *while it is still being written*.

Before, JARVIS waited for the whole answer, then synthesised all of it, then spoke: several seconds of
silence on every reply. Now each finished sentence is synthesised as soon as it exists (in parallel),
and clips are played strictly in order, so speech starts after the first sentence.

Voice and screen are separate. A reply normally opens with what JARVIS would actually *say* out loud,
inside <say mood="…">…</say>: conversational, in its own words. The exact figures, lists and links follow
for the screen only. Only the <say> part is spoken, in the tone its mood asks for. A reply without the
tags (an error message, the small local model forgetting) falls back to speaking the prose: code blocks,
tables, rules and links are skipped, and speech stops after about a paragraph ("The rest is on screen").
"""
from __future__ import annotations

import asyncio
import re
from typing import Awaitable, Callable

from . import tts

MAX_SPOKEN_CHARS = 650          # about 35-40 seconds of speech
SENTENCE_END = re.compile(r"^(.{12,}?[.!?…])[\"”')\]]*\s+(?=[A-Z0-9\"“'(])", re.S)
SAY_OPEN = re.compile(r"<say\b(?:\s+mood\s*=\s*[\"']?([a-z]+)[\"']?)?[^>]*>", re.I)
SAY_CLOSE = "</say>"
SAY_BLOCK = re.compile(r"\s*<say\b(?:\s+mood\s*=\s*[\"']?([a-z]+)[\"']?)?[^>]*>(.*?)(?:</say>|$)", re.I | re.S)


def spoken_part(reply: str) -> tuple[str, str | None]:
    """(what to say, mood) for a finished reply: the <say> block if it has one, else the whole reply."""
    m = SAY_BLOCK.match(reply)
    if m and m.group(2).strip():
        return m.group(2).strip(), (m.group(1) or "").lower() or None
    return reply, None


def display_text(reply: str) -> str:
    """The reply as shown/logged: tags gone, the spoken line kept as the opening sentence."""
    t = re.sub(r"<say\b[^>]*>\s*", "", reply, flags=re.I)
    t = re.sub(r"\s*</say>[ \t]*\n?", "\n\n", t, count=1, flags=re.I)
    return re.sub(r"</?say\b[^>]*>", "", t, flags=re.I).strip()


def _partial_suffix(s: str, token: str) -> int:
    """Length of the longest end of `s` that could be the start of `token` (a tag still arriving)."""
    low = s.lower()
    for n in range(min(len(token) - 1, len(s)), 0, -1):
        if token.startswith(low[-n:]):
            return n
    return 0


class SpeechStream:
    def __init__(self, play: Callable[[bytes, str], Awaitable[None]], is_current: Callable[[], bool],
                 on_first: Callable[[str], None] | None = None):
        self._play = play                      # plays (or sends) one clip; awaited in order
        self._is_current = is_current          # False once Stop/interrupt made this reply obsolete
        self._on_first = on_first              # told when the first sentence starts synthesising (tracing)
        self.buf = ""
        self.in_code = False
        self.spoken_chars = 0
        self.truncated = False
        self.used = False                      # at least one sentence was queued
        self.text_spoken = ""                  # everything queued for speech (for echo checks)
        self.mode = "start"                    # start -> say -> after (spoken line done) | plain (no tags)
        self.raw = ""                          # text held while we find out whether a <say> tag opens it
        self.tail = ""                         # inside <say>: text held in case it's the start of </say>
        self.mood: str | None = None
        self._queue: asyncio.Queue = asyncio.Queue()
        self.player = asyncio.create_task(self._player())

    # ------------------------------------------------------------ input (called on the event loop)
    def feed(self, text: str) -> None:
        if self.mode == "after":
            return                             # the rest of the reply is for the screen
        if self.mode == "start":
            self.raw += text
            s = self.raw.lstrip()
            if not s:
                return
            m = SAY_OPEN.match(s)
            if m:
                self.mode, self.mood, self.raw = "say", (m.group(1) or "").lower() or None, ""
                text = s[m.end():]
            elif s.startswith("<") and "<say".startswith(s[:4].lower()) and ">" not in s and len(s) < 40:
                return                         # a <say …> tag is still arriving
            else:
                self.mode, text, self.raw = "plain", self.raw, ""
        if self.mode == "say":
            self.tail += text
            i = self.tail.lower().find(SAY_CLOSE)
            if i != -1:
                self.buf += self.tail[:i]
                self.tail = ""
                self._drain(final=True)        # speak the whole spoken line now, last sentence included
                self.mode = "after"
                return
            keep = _partial_suffix(self.tail, SAY_CLOSE)
            self.buf += self.tail[:len(self.tail) - keep]
            self.tail = self.tail[len(self.tail) - keep:]
        else:
            self.buf += text
        self._drain(final=False)

    def discard_unspoken(self) -> None:
        """The model's text was pre-tool narration that's being withdrawn: drop what isn't spoken yet.
        (A spoken "<say>Let me check.</say>" before a tool has already been said, which is what a person does.)"""
        self.buf = self.raw = self.tail = ""
        self.in_code = False
        self.mode = "start"                    # the next message may open with its own <say>

    def finish(self) -> None:
        if self.mode == "start":
            self.buf += self.raw               # short reply that never showed a tag
        elif self.mode == "say":
            self.buf += self.tail              # the model never closed </say>: say what it wrote
        self.raw = self.tail = ""
        if self.mode != "after":
            self._drain(final=True)
        self._queue.put_nowait(None)

    def cancel(self) -> None:
        self.truncated = True
        self.player.cancel()

    @property
    def done(self) -> bool:
        return self.player.done()

    # ------------------------------------------------------------ sentence splitting
    def _drain(self, final: bool) -> None:
        while True:
            if "\n" in self.buf:
                line, self.buf = self.buf.split("\n", 1)
                self._line(line)
                continue
            if not self.in_code and not self.buf.lstrip().startswith("|"):
                m = SENTENCE_END.match(self.buf)
                if m:
                    self._sentence(m.group(1))
                    self.buf = self.buf[m.end():]
                    continue
            break
        if final and self.buf.strip():
            self._line(self.buf)
            self.buf = ""

    def _line(self, line: str) -> None:
        s = line.strip()
        if s.startswith("```"):
            self.in_code = not self.in_code
            return
        if self.in_code or not s or s.startswith("|") or re.fullmatch(r"[-*_=|:\s]+", s):
            return  # code, tables and rules are for the screen, not the voice
        for part in re.split(r"(?<=[.!?…])\s+(?=[A-Z0-9\"“'(])", s):
            self._sentence(part)

    def _sentence(self, sentence: str) -> None:
        if self.truncated or not self._is_current():
            return
        sentence = re.sub(r"^\s*(?:[-•*+]|\d+[.)])\s+", "", sentence)   # list bullets / numbering
        text = tts.clean_for_speech(sentence)
        if len(re.sub(r"\W", "", text)) < 2:
            return
        if self.spoken_chars and self.spoken_chars + len(text) > MAX_SPOKEN_CHARS:
            self.truncated = True
            text = "The rest is on screen."
        self.spoken_chars += len(text)
        if not self.used and self._on_first:
            try:
                self._on_first(text)
            except Exception:  # noqa: BLE001 - tracing must never stop speech
                pass
        self.used = True
        self.text_spoken += " " + text
        # Synthesis starts now, in parallel with whatever is playing; playback stays in order.
        self._queue.put_nowait((asyncio.create_task(tts.synthesize_clean(text, self.mood)), text))

    # ------------------------------------------------------------ output
    async def _player(self) -> None:
        while True:
            item = await self._queue.get()
            if item is None:
                return
            task, text = item
            try:
                audio = await task
            except Exception:  # noqa: BLE001 - one failed sentence shouldn't silence the rest
                continue
            if audio and self._is_current():
                await self._play(audio, text)
