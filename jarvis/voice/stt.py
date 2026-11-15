"""Speech-to-text: records from the microphone until you stop talking, then transcribes.

Engines: 'local' (faster-whisper on CPU, private; model downloads once on first use)
         'groq'  (Groq's hosted Whisper, very fast; needs the cloud API key)
"""
from __future__ import annotations

import io
import threading
import wave

import numpy as np

from ..config import settings

RATE = 16000
STOP = threading.Event()  # set by the Stop button: ends a recording immediately
_model = None
_model_lock = threading.Lock()


def _frames(max_seconds: float, after_wake: bool):
    """Yield (float32 block, block seconds). Uses the shared always-on stream when it's running."""
    from .mic import mic

    if mic.running:
        q = mic.subscribe(preroll=after_wake)
        try:
            got = 0.0
            while got < max_seconds:
                f = q.get(timeout=2)
                got += len(f) / RATE
                yield f, len(f) / RATE
        finally:
            mic.unsubscribe(q)
        return
    import sounddevice as sd

    block = int(RATE * 0.05)
    with sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=block) as stream:
        for _ in range(int(max_seconds / 0.05)):
            data, _ = stream.read(block)
            yield data[:, 0].copy(), 0.05


def record_fixed(seconds: float, on_level=None) -> np.ndarray:
    """Record exactly `seconds` (used for voice enrollment)."""
    frames, got = [], 0.0
    for data, dur in _frames(seconds + 0.2, after_wake=False):
        frames.append(data)
        got += dur
        if on_level:
            on_level(min(1.0, float(np.sqrt(np.mean(data ** 2))) * 12))
        if got >= seconds:
            break
    return np.concatenate(frames) if frames else np.zeros(0, dtype=np.float32)


def record_until_silence(max_seconds: float = 20, silence_seconds: float = 1.2, on_level=None,
                         after_wake: bool = False, wait_seconds: float = 6.0) -> np.ndarray:
    """Record until the speaker pauses. `wait_seconds` = how long to wait for speech to start."""
    from .mic import FRAME, PREROLL_FRAMES, mic

    frames: list[np.ndarray] = []
    noise_floor, silent_for, heard_speech, elapsed = None, 0.0, False, 0.0
    # After a wake word the user is usually already talking: skip calibration, use a fixed floor.
    calibrate = 0.0 if after_wake else 0.3
    # After a wake, the first ~5 s is buffered past audio (the wake phrase and any pause while it was being
    # confirmed). A pause inside that buffer must not end the recording before live audio is reached.
    buffered = PREROLL_FRAMES * FRAME / RATE + 1.0 if after_wake and mic.running else 0.0
    max_seconds += buffered
    wait_seconds += buffered
    if after_wake:
        noise_floor = 0.006
    for data, dur in _frames(max_seconds, after_wake):
        if STOP.is_set():
            return np.zeros(0, dtype=np.float32)
        frames.append(data)
        elapsed += dur
        rms = float(np.sqrt(np.mean(data**2)))
        if on_level:
            on_level(min(1.0, rms * 12))
        if elapsed <= calibrate:  # first 300 ms calibrate background noise
            noise_floor = rms if noise_floor is None else max(noise_floor, rms)
            continue
        threshold = max(0.012, (noise_floor or 0) * 2.5)
        if rms > threshold:
            heard_speech, silent_for = True, 0.0
        else:
            silent_for += dur
        if heard_speech and silent_for >= silence_seconds and elapsed > buffered:
            break
        if not heard_speech and elapsed > wait_seconds:  # nothing said in time
            break
    audio = np.concatenate(frames) if frames else np.zeros(0, dtype=np.float32)
    return audio if heard_speech else np.zeros(0, dtype=np.float32)


def _local_model():
    global _model
    with _model_lock:
        if _model is None:
            from faster_whisper import WhisperModel

            _model = WhisperModel(settings.stt_model, device="cpu", compute_type="int8")
    return _model


_groq = None


def _groq_client():
    """One reused client: keeps the TLS connection warm (~0.8 s per transcription instead of several)."""
    global _groq
    if _groq is None:
        from openai import OpenAI

        _groq = OpenAI(base_url=settings.cloud.base_url, api_key=settings.cloud.api_key, timeout=20, max_retries=1)
    return _groq


def _to_wav(audio: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    return buf.getvalue()


def transcribe(audio: np.ndarray, prompt: str = "") -> str:
    """`prompt` is a spelling hint for Whisper (e.g. the assistant's name)."""
    if audio.size < RATE * 0.3:
        return ""
    # Quiet microphones make Whisper guess ("Thank you."). Bring the level up first (never amplify pure noise).
    peak = float(np.abs(audio).max())
    if 0.02 < peak < 0.5:
        audio = audio * (0.7 / peak)
    if settings.stt_engine == "groq" and settings.cloud.api_key:
        try:
            extra = {"prompt": prompt} if prompt else {}
            r = _groq_client().audio.transcriptions.create(
                model="whisper-large-v3-turbo", file=("speech.wav", _to_wav(audio)), language="en",
                temperature=0.0, **extra,
            )
            return r.text.strip()
        except Exception as e:  # noqa: BLE001 - offline / rate-limited: fall back to the local model
            print("Groq Whisper unavailable, using local:", e)
    segments, _ = _local_model().transcribe(audio, language="en", beam_size=1, vad_filter=True,
                                            initial_prompt=prompt or None)
    return " ".join(s.text.strip() for s in segments).strip()


def warm_up() -> None:
    """Prepare the active engine in the background so the first voice command is quick."""
    if settings.stt_engine == "groq" and settings.cloud.api_key:
        threading.Thread(target=lambda: _safe(lambda: _groq_client().models.list()), daemon=True).start()
    else:
        threading.Thread(target=lambda: _safe(_local_model), daemon=True).start()


def _safe(fn):
    try:
        fn()
    except Exception:
        pass
