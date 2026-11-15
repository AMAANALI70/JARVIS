"""'Hey JARVIS' wake word: stage 1 of a two-stage wake, fully on-device (openWakeWord, ~4% of one core).

Stage 1 (here) is deliberately sensitive. Stage 2 lives in the server: the recording that follows a wake
includes the wake phrase itself, and if its transcript doesn't contain "Jarvis" the wake is ignored
silently. That pairing lets accents that score low on the stock model still wake JARVIS, without
look-alikes ("Hey Travis") getting through.

If the user has enrolled their voice (see enroll.py), a personal verifier re-scores stage 1.
Nothing is recorded or sent anywhere until stage 1 fires; detection pauses while JARVIS is busy,
listening, enrolling or speaking (no self-triggering).
"""
from __future__ import annotations

import queue
import threading
import time
from typing import Callable

import numpy as np

from .mic import mic

MODEL = "hey_jarvis"


class WakeWord:
    def __init__(self, on_wake: Callable[[float, int], None], threshold: float = 0.35,
                 is_muted: Callable[[], bool] | None = None):
        self.on_wake = on_wake
        self.threshold = threshold
        self.enabled = False
        self.is_muted = is_muted or (lambda: False)   # asked every frame
        self.peak = 0.0                                # best score in the last ~10 s (diagnostics)
        self.frames = 0                                # frames analysed (proves the mic is flowing)
        self.personal = False                          # a personal voice verifier is active
        self.error = ""
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._model = None
        self._reload = threading.Event()

    def _build(self):
        from openwakeword.model import Model
        from openwakeword.utils import download_models

        from .enroll import VERIFIER

        kw = {"wakeword_models": [MODEL], "inference_framework": "onnx"}
        if VERIFIER.exists():
            kw.update(custom_verifier_models={MODEL: str(VERIFIER)}, custom_verifier_threshold=0.05)
        try:
            model = Model(**kw)
        except Exception:  # first run: fetch the small model files, then retry
            download_models(model_names=[MODEL])
            model = Model(**kw)
        self.personal = VERIFIER.exists()
        return model

    def reload(self) -> None:
        """Pick up a newly trained (or removed) personal verifier without restarting."""
        self._reload.set()

    def start(self) -> bool:
        if self.enabled:
            return True
        try:
            if self._model is None:
                self._model = self._build()
            mic.start()
        except Exception as e:  # noqa: BLE001 - no mic, no model: report and stay off
            self.error = f"{type(e).__name__}: {e}"
            return False
        self.error = ""
        self.enabled = True
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="wake-word", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self.enabled = False
        self._stop.set()

    def _run(self) -> None:
        q = mic.subscribe()
        model = self._model
        cooldown_until = peak_at = 0.0
        window: list[float] | None = None
        try:
            while not self._stop.is_set():
                if self._reload.is_set():
                    self._reload.clear()
                    try:
                        model = self._model = self._build()
                    except Exception as e:  # noqa: BLE001
                        self.error = f"verifier: {e}"
                try:
                    f = q.get(timeout=0.5)
                except queue.Empty:
                    continue
                if time.time() < cooldown_until or self.is_muted():
                    window = None
                    continue
                score = float(model.predict((np.clip(f, -1, 1) * 32767).astype(np.int16))[MODEL])
                self.frames += 1
                now = time.time()
                if score > self.peak or now - peak_at > 10:
                    self.peak, peak_at = score, now
                if window is None:
                    if score >= self.threshold:
                        window = [score]          # a candidate: watch the next ~0.5 s before deciding
                    continue
                window.append(score)
                if len(window) < 7:
                    continue
                best, strong = max(window), sum(s >= self.threshold for s in window)
                window = None
                # One isolated frame over the line is usually noise; a real "Hey JARVIS" holds for several.
                if strong < (2 if self.personal else 1):
                    continue
                model.reset()
                cooldown_until = time.time() + 2.0
                try:
                    self.on_wake(best, strong)
                except Exception as e:  # noqa: BLE001
                    print("wake handler failed:", e)
        finally:
            mic.unsubscribe(q)
