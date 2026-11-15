"""Text-to-speech. 'edge' = natural neural voices (Microsoft online service, audio is played by the UI),
'sapi' = fully offline Windows voices, 'off' = silent."""
from __future__ import annotations

import asyncio
import re
import threading

from ..config import settings


def clean_for_speech(text: str) -> str:
    text = re.sub(r"```.*?```", " I've put the code on screen. ", text, flags=re.S)
    # The neural voice spells "J.A.R.V.I.S." letter by letter; it should say the name.
    text = re.sub(r"\bJ\.\s?A\.\s?R\.\s?V\.\s?I\.\s?S\b\.?|\bJARVIS\b", "Jarvis", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_#>|]+", "", text)
    text = re.sub(r"\n{2,}", ". ", text)
    return re.sub(r"\s+", " ", text).strip()[:1200]


async def synthesize_edge(text: str) -> bytes:
    import edge_tts

    audio = bytearray()
    comm = edge_tts.Communicate(text, settings.tts_voice, rate="+5%")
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
    _local_playing.set()
    try:
        if mci(f'open "{path}" type mpegvideo alias {alias}', None, 0, 0) == 0:
            mci(f"play {alias} wait", None, 0, 0)
            mci(f"close {alias}", None, 0, 0)
    finally:
        _local_playing.clear()
        try:
            os.remove(path)
        except OSError:
            pass


async def speak(text: str) -> bytes | None:
    """Returns MP3 bytes for the UI to play (edge), or None when spoken locally / disabled."""
    text = clean_for_speech(text)
    if not text or settings.tts_engine == "off":
        return None
    if settings.tts_engine == "edge":
        try:
            return await asyncio.wait_for(synthesize_edge(text), timeout=15)
        except Exception:
            pass  # offline or blocked -> fall back to the local voice
    speak_sapi(text)
    return None
