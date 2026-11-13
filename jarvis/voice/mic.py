"""One shared microphone stream. The wake-word detector and the recorder both read from it, so a
command spoken straight after "Hey JARVIS" is never cut off by a stream being reopened."""
from __future__ import annotations

import collections
import queue
import threading

import numpy as np

RATE = 16000
FRAME = 1280                     # 80 ms: the frame size openWakeWord expects
PREROLL_FRAMES = 20              # ~1.6 s kept so the recording after a wake contains the whole "Hey JARVIS"
                                 # (stage 2 checks the transcript for the name)


class MicService:
    def __init__(self) -> None:
        self._stream = None
        self._subs: list[queue.Queue] = []
        self._lock = threading.Lock()
        self._ring: collections.deque[np.ndarray] = collections.deque(maxlen=PREROLL_FRAMES)

    @property
    def running(self) -> bool:
        return self._stream is not None

    def start(self) -> None:
        if self._stream:
            return
        import sounddevice as sd

        def cb(indata, frames, t, status):  # runs on the audio thread: keep it tiny
            f = indata[:, 0].copy()
            self._ring.append(f)
            with self._lock:
                for q in self._subs:
                    if q.qsize() < 200:
                        q.put_nowait(f)

        self._stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=FRAME, callback=cb)
        self._stream.start()

    def stop(self) -> None:
        if self._stream:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    def subscribe(self, preroll: bool = False) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self._lock:
            if preroll:
                for f in list(self._ring):
                    q.put_nowait(f)
            self._subs.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)


mic = MicService()
