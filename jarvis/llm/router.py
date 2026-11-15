"""Hybrid brain: routes each request to the local model or the cloud model.

Both sides speak the OpenAI chat-completions protocol, so any compatible provider works
(Ollama, Groq, Moonshot/Kimi, OpenRouter, LM Studio, vLLM...).
"""
from __future__ import annotations

import re
import threading
import time

import httpx
from openai import OpenAI

from ..config import Provider, settings

# Requests that look like multi-step work go to the stronger cloud model in auto mode.
ACTION_HINTS = re.compile(
    r"\b(open|launch|start|close|type|write|create|make|delete|remove|move|rename|copy|organi[sz]e|"
    r"run|execute|install|build|debug|fix|error|code|script|project|folder|file|directory|search|"
    r"research|find|look up|google|browse|summari[sz]e|compare|plan|schedule|then|and then|after that)\b",
    re.I,
)


class Brain:
    def __init__(self, provider: Provider):
        self.provider = provider
        timeout = 240 if provider.name == "local" else 90  # CPU-only local inference can be slow
        self.client = OpenAI(base_url=provider.base_url, api_key=provider.api_key or "none", timeout=timeout, max_retries=0)
        self._healthy: tuple[float, bool] = (0.0, False)
        self.missing_model = False
        self._refreshing = False

    @property
    def label(self) -> str:
        return f"{self.provider.name}:{self.provider.model}"

    def healthy(self) -> bool:
        if not self.provider.available:
            return False
        checked, ok = self._healthy
        if time.time() - checked < 30:
            return ok
        try:
            r = httpx.get(
                self.provider.base_url.rstrip("/") + "/models",
                headers={"Authorization": f"Bearer {self.provider.api_key}"},
                timeout=4,
            )
            ok = r.status_code == 200
            if ok and self.provider.name == "local":
                # Ollama answers even with no models installed; "online" must mean *this* model is there.
                ids = {m.get("id", "") for m in (r.json().get("data") or [])}  # null when nothing is installed
                want = self.provider.model
                ok = want in ids or f"{want}:latest" in ids or any(i.split(":")[0] == want for i in ids)
                self.missing_model = not ok
        except httpx.HTTPError:
            ok = False
        self._healthy = (time.time(), ok)
        return ok

    def cached_health(self) -> bool:
        """Last known health, instantly (for the UI). A stale value is refreshed in the background, so
        building a status never waits on the network (that used to stall the app by up to 4 s)."""
        checked, ok = self._healthy
        if time.time() - checked >= 30 and not self._refreshing:
            self._refreshing = True

            def refresh():
                try:
                    self.healthy()
                finally:
                    self._refreshing = False

            threading.Thread(target=refresh, daemon=True).start()
        return ok if checked else self.provider.available

    def mark_unhealthy(self) -> None:
        self._healthy = (time.time(), False)

    def stream(self, messages: list[dict], tools: list[dict] | None):
        kwargs: dict = {"model": self.provider.model, "messages": messages, "stream": True, "temperature": 0.4,
                        # cap local output so a runaway generation can't block Ollama's single queue
                        "max_tokens": 700 if self.provider.name == "local" else 4096}
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        return self.client.chat.completions.create(**kwargs)


    def warm(self, messages: list[dict], tools: list[dict]) -> None:
        """Ollama only: load the model, keep it resident, and pre-fill the KV cache with the
        system prompt + tools so real requests only need to process the new message."""
        if self.provider.name != "local" or "11434" not in self.provider.base_url:
            return
        native = self.provider.base_url.rsplit("/v1", 1)[0]
        httpx.post(
            native + "/api/chat",
            json={"model": self.provider.model, "messages": messages, "tools": tools, "stream": False,
                  "keep_alive": "30m", "options": {"num_predict": 1}},
            timeout=300,
        )


class Router:
    def __init__(self) -> None:
        self.local = Brain(settings.local)
        self.cloud = Brain(settings.cloud)
        self.mode = settings.brain_mode

    def status(self) -> dict:
        return {
            "mode": self.mode,
            "local": {"model": self.local.provider.model, "online": self.local.cached_health()},
            "cloud": {"model": self.cloud.provider.model, "online": self.cloud.cached_health(),
                      "configured": self.cloud.provider.available},
        }

    def choose(self, text: str) -> list[Brain]:
        """Ordered list of brains to try for this request (first choice, then fallback)."""
        local_ok, cloud_ok = self.local.healthy(), self.cloud.healthy()
        if self.mode == "local":
            return [self.local]
        if self.mode == "cloud":
            return [b for b in (self.cloud, self.local) if (b is self.cloud and cloud_ok) or (b is self.local and local_ok)] or [self.cloud]
        wants_cloud = bool(ACTION_HINTS.search(text)) or len(text) > 280
        order = [self.cloud, self.local] if wants_cloud else [self.local, self.cloud]
        usable = [b for b in order if (b is self.local and local_ok) or (b is self.cloud and cloud_ok)]
        return usable or [self.local]
