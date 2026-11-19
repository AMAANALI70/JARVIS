"""Central configuration, loaded from .env at the project root."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA_DIR = Path(os.getenv("JARVIS_DATA_DIR", ROOT / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


@dataclass
class Provider:
    """Any OpenAI-compatible chat endpoint (Groq, Moonshot/Kimi, Ollama, OpenRouter...)."""

    name: str
    base_url: str
    api_key: str
    model: str

    @property
    def available(self) -> bool:
        return bool(self.base_url and self.model and self.api_key)


@dataclass
class Settings:
    user_name: str = field(default_factory=lambda: _env("JARVIS_USER_NAME", "sir"))

    # Local brain (Ollama exposes an OpenAI-compatible API at /v1)
    local: Provider = field(
        default_factory=lambda: Provider(
            name="local",
            base_url=_env("LOCAL_BASE_URL", "http://localhost:11434/v1"),
            api_key=_env("LOCAL_API_KEY", "ollama"),
            model=_env("LOCAL_MODEL", "qwen2.5:3b"),
        )
    )
    # Cloud brain. Defaults to Groq; point at Moonshot (Kimi) or anything else via .env.
    cloud: Provider = field(
        default_factory=lambda: Provider(
            name="cloud",
            base_url=_env("CLOUD_BASE_URL", "https://api.groq.com/openai/v1"),
            api_key=_env("CLOUD_API_KEY") or _env("GROQ_API_KEY"),
            model=_env("CLOUD_MODEL", "openai/gpt-oss-120b"),
        )
    )
    # auto = local for chat, cloud for tool-heavy tasks; local = private mode; cloud = always cloud
    brain_mode: str = field(default_factory=lambda: _env("BRAIN_MODE", "auto"))
    max_agent_steps: int = field(default_factory=lambda: int(_env("MAX_AGENT_STEPS", "12")))

    # Voice
    tts_engine: str = field(default_factory=lambda: _env("TTS_ENGINE", "edge"))  # edge | sapi | off
    tts_voice: str = field(default_factory=lambda: _env("TTS_VOICE", "en-GB-RyanNeural"))
    stt_model: str = field(default_factory=lambda: _env("STT_MODEL", "base.en"))
    stt_engine: str = field(default_factory=lambda: _env("STT_ENGINE", "local"))  # local | groq

    # Always-on presence
    wake_word: bool = field(default_factory=lambda: _env("WAKE_WORD", "on").lower() in {"on", "1", "true", "yes"})
    # Stage 1 is sensitive on purpose; stage 2 (the transcript must contain "Jarvis") rejects look-alikes.
    wake_threshold: float = field(default_factory=lambda: float(_env("WAKE_THRESHOLD", "0.35")))
    hotkey_talk: str = field(default_factory=lambda: _env("HOTKEY_TALK", "ctrl+alt+j"))
    hotkey_toggle: str = field(default_factory=lambda: _env("HOTKEY_TOGGLE", "ctrl+alt+shift+j"))

    # The Second Brain: an Obsidian vault JARVIS (and any other AI) maintains. Kept off the C: drive.
    brain_dir: Path = field(default_factory=lambda: Path(_env("BRAIN_DIR", r"E:\Obsidian Vaults\Second Brain")))

    # Utility tools: where Notepad notes are saved (plain .txt), and the default city for weather.
    notes_dir: Path = field(default_factory=lambda: Path(_env("NOTES_DIR", str(Path.home() / "Documents" / "JARVIS Notes"))))
    home_city: str = field(default_factory=lambda: _env("HOME_CITY", ""))

    host: str = field(default_factory=lambda: _env("JARVIS_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(_env("JARVIS_PORT", "8765")))

    db_path: Path = DATA_DIR / "jarvis.db"


settings = Settings()
