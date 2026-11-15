"""Streaming speech: speak a reply sentence by sentence *while it is still being written*.

Before, JARVIS waited for the whole answer, then synthesised all of it, then spoke: several seconds of
silence on every reply. Now each finished sentence is synthesised as soon as it exists (in parallel),
and clips are played strictly in order, so speech starts after the first sentence.

Only prose is spoken: code blocks, tables, rules and links are skipped, and speech stops after about a
paragraph ("The rest is on screen") so a research report is never read out in full.
"""
from __future__ import annotations

import asyncio
import re
from typing import Awaitable, Callable

from . import tts

MAX_SPOKEN_CHARS = 650          # about 35-40 seconds of speech
SENTENCE_END = re.compile(r"^(.{12,}?[.!?…])[\"”')\]]*\s+(?=[A-Z0-9\"“'(])", re.S)


class SpeechStream:
    def __init__(self, play: Callable[[bytes, str], Awaitable[None]], is_current: Callable[[], bool]):
        self._play = play                      # plays (or sends) one clip; awaited in order
        self._is_current = is_current          # False once Stop/interrupt made this reply obsolete
        self.buf = ""
        self.in_code = False
        self.spoken_chars = 0
        self.truncated = False
        self.used = False                      # at least one sentence was queued
        self.text_spoken = ""                  # everything queued for speech (for echo checks)
        self._queue: asyncio.Queue = asyncio.Queue()
        self.player = asyncio.create_task(self._player())

    # ------------------------------------------------------------ input (called on the event loop)
    def feed(self, text: str) -> None:
        self.buf += text
        self._drain(final=False)

    def discard_unspoken(self) -> None:
        """The model's text was pre-tool narration that's being withdrawn: drop what isn't spoken yet."""
        self.buf = ""
        self.in_code = False

    def finish(self) -> None:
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
        self.used = True
        self.text_spoken += " " + text
        # Synthesis starts now, in parallel with whatever is playing; playback stays in order.
        self._queue.put_nowait((asyncio.create_task(tts.synthesize_clean(text)), text))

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
