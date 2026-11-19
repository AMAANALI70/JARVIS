"""Text-to-speech. 'edge' = natural neural voices (Microsoft online service, audio is played by the UI),
'sapi' = fully offline Windows voices, 'off' = silent."""
from __future__ import annotations

import asyncio
import re
import threading

from ..config import settings


# Tone of voice: the model tags what it says with a mood (<say mood="cheerful">), and the neural voice shifts
# its pace and pitch a little to match. Small steps on purpose: a person's tone changes, their voice doesn't.
MOODS = {
    "neutral": ("+5%", "+0Hz"),
    "calm": ("+0%", "-1Hz"),
    "cheerful": ("+9%", "+3Hz"),
    "playful": ("+9%", "+4Hz"),
    "excited": ("+13%", "+5Hz"),
    "serious": ("-2%", "-3Hz"),
    "sympathetic": ("-6%", "-4Hz"),
    "apologetic": ("-5%", "-3Hz"),
}


def prosody(mood: str | None) -> tuple[str, str]:
    return MOODS.get((mood or "neutral").lower(), MOODS["neutral"])


def clean_for_speech(text: str) -> str:
    text = re.sub(r"</?say\b[^>]*>", " ", text, flags=re.I)  # the voice/screen marker is never read out
    text = re.sub(r"```.*?```", " I've put the code on screen. ", text, flags=re.S)
    # The neural voice spells "J.A.R.V.I.S." letter by letter; it should say the name.
    text = re.sub(r"\bJ\.\s?A\.\s?R\.\s?V\.\s?I\.\s?S\b\.?|\bJARVIS\b", "Jarvis", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_#>|]+", "", text)
    text = re.sub(r"\n{2,}", ". ", text)
    return re.sub(r"\s+", " ", text).strip()[:1200]


async def synthesize_edge(text: str, mood: str | None = None) -> bytes:
    import edge_tts

    audio = bytearray()
    rate, pitch = prosody(mood)
    comm = edge_tts.Communicate(text, settings.tts_voice, rate=rate, pitch=pitch)
    async for chunk in comm.stream():
        if chunk["type"] == "audio":
            audio.extend(chunk["data"])
    return bytes(audio)


_sapi_lock = threading.Lock()


def speak_sapi(text: str) -> None:
    def run():
        import pyttsx3

        with _sapi_lock:
            eng = pyttsx3.init()
            for v in eng.getProperty("voices"):
                if "david" in v.name.lower() or "george" in v.name.lower():
                    eng.setProperty("voice", v.id)
                    break
            eng.setProperty("rate", 185)
            eng.say(text)
            eng.runAndWait()

    threading.Thread(target=run, daemon=True).start()


_local_playing = threading.Event()
_stop_local = threading.Event()


def stop_local() -> None:
    """Cut off speech that is playing through Windows (the window hidden in the tray)."""
    _stop_local.set()


def local_playing() -> bool:
    return _local_playing.is_set()


def play_local(mp3: bytes) -> None:
    """Play MP3 bytes through Windows itself (MCI) — used while the window is hidden in the tray."""
    import ctypes
    import os
    import tempfile
    import uuid

    path = os.path.join(tempfile.gettempdir(), f"jarvis_{uuid.uuid4().hex[:8]}.mp3")
    with open(path, "wb") as f:
        f.write(mp3)
    mci = ctypes.windll.winmm.mciSendStringW
    alias = "jv" + uuid.uuid4().hex[:6]
    _stop_local.clear()
    _local_playing.set()
    try:
        if mci(f'open "{path}" type mpegvideo alias {alias}', None, 0, 0) == 0:
            mci(f"play {alias}", None, 0, 0)
            buf = ctypes.create_unicode_buffer(32)
            while not _stop_local.wait(0.1):   # poll, so Stop can cut speech off mid-sentence
                mci(f"status {alias} mode", buf, 32, 0)
                if buf.value != "playing":
                    break
            mci(f"stop {alias}", None, 0, 0)
            mci(f"close {alias}", None, 0, 0)
    finally:
        _local_playing.clear()
        try:
            os.remove(path)
        except OSError:
            pass


async def synthesize_clean(text: str, mood: str | None = None) -> bytes | None:
    """MP3 for already-cleaned text (streaming speech). None if synthesis fails twice.
    (The online voice occasionally drops one request; without the retry JARVIS would silently skip a line.)"""
    for timeout in (5, 8):   # a clip normally takes 1-3 s; a hung first request is retried quickly
        try:
            audio = await asyncio.wait_for(synthesize_edge(text, mood), timeout=timeout)
            if audio:
                return audio
        except Exception:  # noqa: BLE001
            pass
    return None


async def warm_up() -> None:
    """The first request a fresh process makes to the online voice is slow (measured 3-6 s vs about 1 s after,
    from DNS/TLS setup), so make it at startup instead of on the first reply."""
    if settings.tts_engine == "edge":
        try:
            await asyncio.wait_for(synthesize_edge("Ready."), timeout=15)
        except Exception:  # noqa: BLE001 - offline at startup is fine; the first reply just pays the cost
            pass


def streaming_supported() -> bool:
    """Sentence-by-sentence speech needs clips we can queue: the neural (edge) voice."""
    return settings.tts_engine == "edge"


def mp3_seconds(mp3: bytes) -> float:
    """Rough clip length: edge-tts sends 24 kHz mono MP3 at 48 kbit/s (6,000 bytes per second)."""
    return len(mp3) / 6000


async def speak(text: str, mood: str | None = None) -> bytes | None:
    """Returns MP3 bytes for the UI to play (edge), or None when spoken locally / disabled."""
    text = clean_for_speech(text)
    if not text or settings.tts_engine == "off":
        return None
    if settings.tts_engine == "edge":
        try:
            return await asyncio.wait_for(synthesize_edge(text, mood), timeout=15)
        except Exception:
            pass  # offline or blocked -> fall back to the local voice
    speak_sapi(text)
    return None
