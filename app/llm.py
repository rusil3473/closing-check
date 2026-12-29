"""Minimal Ollama HTTP client and LLM protocol for the simulated supplier.

Defaults to 127.0.0.1 instead of localhost because on Windows resolving
localhost tries IPv6 first and adds ~2.4 s per request.
"""
from __future__ import annotations

import os
import time
from typing import Any, Protocol

import httpx


class LLMError(Exception):
    """Raised when an LLM request fails or returns an unusable response."""


class LLM(Protocol):
    def chat(
        self,
        messages: list[dict],
        *,
        schema: dict | None = None,
        max_tokens: int = 160,
        temperature: float = 0.6,
        timeout: float = 8.0,
    ) -> str: ...


class OllamaLLM:
    def __init__(
        self,
        host: str = "http://127.0.0.1:11434",
        model: str = "qwen3.5:4b",
        keep_alive: str = "30m",
        *,
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.host = host.rstrip("/")
        self.model = model
        self.keep_alive = keep_alive
        self._client = client
        self._transport = transport
        # An outage should cost one wait, not one per turn: after a failure, calls fail at once for cool_s seconds
        # (the supplier uses its scripted lines meanwhile), then the model is tried again.
        self.cool_s = 60.0
        self._clock = time.monotonic
        self.down_until = 0.0

    def chat(self, messages: list[dict], **kw: Any) -> str:
        if self._clock() < self.down_until:
            raise LLMError("model unavailable; retrying after the cool-down")
        try:
            return self._chat(messages, **kw)
        except LLMError:
            self.down_until = self._clock() + self.cool_s
            raise

    def _chat(
        self,
        messages: list[dict],
        *,
        schema: dict | None = None,
        max_tokens: int = 160,
        temperature: float = 0.6,
        timeout: float = 8.0,
    ) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "think": False,
            "keep_alive": self.keep_alive,
            "options": {
                "temperature": temperature,
                "num_predict": max_tokens,
            },
        }
        if schema is not None:
            payload["format"] = schema

        url = f"{self.host}/api/chat"
        try:
            if self._client is not None:
                resp = self._client.post(url, json=payload, timeout=timeout)
            else:
                with httpx.Client(transport=self._transport) as client:
                    resp = client.post(url, json=payload, timeout=timeout)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise LLMError(str(exc)) from exc

        try:
            data = resp.json()
        except ValueError as exc:
            raise LLMError(f"invalid JSON from Ollama: {exc}") from exc

        if not isinstance(data, dict):
            raise LLMError("unexpected JSON response type from Ollama")
        message = data.get("message")
        if not isinstance(message, dict):
            raise LLMError("missing message object in Ollama response")
        content = message.get("content")
        if not isinstance(content, str):
            raise LLMError("missing message.content string in Ollama response")
        return content.strip()

    def warm(self) -> bool:
        """Send one tiny request so the model is loaded into memory. Never raises."""
        try:
            self.chat(
                [{"role": "user", "content": "hi"}],
                max_tokens=1,
                temperature=0.0,
                timeout=30.0,
            )
            return True
        except Exception:
            return False


def from_env() -> LLM | None:
    provider = (os.environ.get("LLM_PROVIDER") or "ollama").strip().lower()
    if provider == "none":
        return None
    if provider != "ollama":
        return None
    host = (os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434").strip()
    model = (os.environ.get("OLLAMA_MODEL") or "qwen3.5:4b").strip()
    return OllamaLLM(host=host, model=model)
