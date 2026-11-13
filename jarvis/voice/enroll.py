"""Teach the wake word your voice.

openWakeWord's stock "hey_jarvis" model was trained mostly on synthetic voices, so some accents score
well below the trigger (measured: an Indian-English voice saying "Hey JARVIS, open Notepad" over this
PC's room noise scored 0.34; a US voice scored 0.99). A personal *verifier* fixes that: a small
classifier trained on a few recordings of *you*. Whenever the base model is even slightly interested
(score ≥ 0.1), the verifier's answer replaces the score, so your "Hey JARVIS" becomes a confident wake
and look-alikes ("Hey Travis") are rejected.

Everything here stays on the PC: recordings in data/voice/, model in data/voice/hey_jarvis_verifier.pkl.
"""
from __future__ import annotations

import pickle
import shutil
import wave
from pathlib import Path

import numpy as np

from ..config import DATA_DIR

VOICE_DIR = DATA_DIR / "voice"
POS_DIR, NEG_DIR = VOICE_DIR / "positive", VOICE_DIR / "negative"
VERIFIER = VOICE_DIR / "hey_jarvis_verifier.pkl"
RATE = 16000
MIN_POSITIVES = 4


def save_wav(path: Path, audio: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())


def reset() -> None:
    shutil.rmtree(VOICE_DIR, ignore_errors=True)


def counts() -> dict:
    n = lambda d: len(list(d.glob("*.wav"))) if d.exists() else 0
    return {"positive": n(POS_DIR), "negative": n(NEG_DIR), "trained": VERIFIER.exists()}


def add_positive(audio: np.ndarray) -> int:
    i = counts()["positive"] + 1
    save_wav(POS_DIR / f"hey_jarvis_{i:02d}.wav", audio)
    return i


def add_negative(audio: np.ndarray, chunk_s: float = 2.0) -> int:
    """Normal talking / room sound, cut into short clips."""
    n, step = counts()["negative"], int(chunk_s * RATE)
    for k in range(0, max(len(audio) - step // 2, 1), step):
        n += 1
        save_wav(NEG_DIR / f"other_{n:03d}.wav", audio[k:k + step])
    return n


def train(positive: list[str] | None = None, negative: list[str] | None = None, out: Path = VERIFIER) -> dict:
    """Fit the personal verifier. Accepts explicit file lists (used by tests) or the enrolled recordings."""
    import openwakeword
    from openwakeword import custom_verifier_model as cv

    pos = positive or sorted(str(p) for p in POS_DIR.glob("*.wav"))
    neg = negative or sorted(str(p) for p in NEG_DIR.glob("*.wav"))
    if len(pos) < MIN_POSITIVES:
        raise ValueError(f"Need at least {MIN_POSITIVES} recordings of “Hey JARVIS” (have {len(pos)}).")
    if len(neg) < 2:
        raise ValueError("Need a few seconds of normal talking too.")
    oww = openwakeword.Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
    # Unlike the stock trainer (which only learns from clips the base model already scores ≥ 0.5),
    # learn from *any* frame where the base model reacts, so low-scoring accents are learnable.
    feats = []
    for p in pos:
        try:
            feats.append(cv.get_reference_clip_features(p, oww, "hey_jarvis", threshold=0.02, N=5))
        except Exception:
            pass
    feats = [f for f in feats if f.size]
    if not feats:
        raise ValueError("The recordings were too quiet or didn't contain “Hey JARVIS”. Please record again.")
    pos_f = np.vstack(feats)
    neg_f = np.vstack([cv.get_reference_clip_features(n, oww, "hey_jarvis", threshold=0.0, N=1) for n in neg])
    model = cv.train_verifier_model(np.vstack((pos_f, neg_f)), np.array([1] * len(pos_f) + [0] * len(neg_f)))
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "wb") as f:
        pickle.dump(model, f)
    return {"positive_examples": int(len(pos_f)), "negative_examples": int(len(neg_f)), "path": str(out)}
