"""Pluggable voice synthesis for Closing Check's browser mode.

To plug in another voice, implement the Voice protocol's async `synthesize(text, role)` method returning
`(audio_bytes, mime_type)`. Alternatively, run your own HTTP service accepting `POST {"text", "role"}` and
returning audio bytes, then set `VOICE_PROVIDER=http` and `VOICE_URL`.
"""
from __future__ import annotations

import os
from typing import Protocol

import httpx

try:
    import edge_tts
except ImportError:  # pragma: no cover
    edge_tts = None  # type: ignore[assignment]

DEFAULT_COPILOT_VOICE = "en-US-AndrewNeural"
DEFAULT_SUPPLIER_VOICE = "en-GB-RyanNeural"
DEFAULT_VOICES = {
    "copilot": DEFAULT_COPILOT_VOICE,
    "supplier": DEFAULT_SUPPLIER_VOICE,
}


class VoiceError(Exception):
    """Raised when voice synthesis fails or returns empty audio."""


class Voice(Protocol):
    async def synthesize(self, text: str, role: str) -> tuple[bytes, str]: ...


class EdgeVoice:
    """Synthesizes speech using Microsoft neural voices via the edge_tts package."""

    def __init__(self, voices: dict[str, str]) -> None:
        self._voices = dict(voices)

    async def synthesize(self, text: str, role: str) -> tuple[bytes, str]:
        voice = self._voices.get(role)
        if not voice:
            raise VoiceError(f"No voice configured for role {role!r}.")
        if edge_tts is None:
            raise VoiceError("edge_tts package is not installed.")
        chunks: list[bytes] = []
        try:
            communicate = edge_tts.Communicate(text, voice)
            async for chunk in communicate.stream():
                if isinstance(chunk, dict) and chunk.get("type") == "audio":
                    data = chunk.get("data")
                    if data:
                        chunks.append(bytes(data))
        except VoiceError:
            raise
        except Exception as exc:
            raise VoiceError(f"Edge voice synthesis failed: {exc}") from exc
        audio = b"".join(chunks)
        if not audio:
            raise VoiceError("Edge voice synthesis returned empty audio.")
        return audio, "audio/mpeg"


class HttpVoice:
    """Calls an external HTTP voice service: POST {url} JSON {"text", "role"} -> audio bytes."""

    def __init__(
        self,
        url: str,
        timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.url = url.strip()
        self.timeout = timeout
        self._transport = transport

    async def synthesize(self, text: str, role: str) -> tuple[bytes, str]:
        if not self.url:
            raise VoiceError("Voice URL is not configured.")
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self._transport) as client:
                resp = await client.post(self.url, json={"text": text, "role": role})
        except httpx.HTTPError as exc:
            raise VoiceError(f"HTTP voice request failed: {exc}") from exc
        except Exception as exc:
            raise VoiceError(f"HTTP voice synthesis failed: {exc}") from exc
        if resp.status_code < 200 or resp.status_code >= 300:
            raise VoiceError(f"HTTP voice service returned status {resp.status_code}.")
        audio = resp.content
        if not audio:
            raise VoiceError("HTTP voice service returned empty audio.")
        content_type = resp.headers.get("content-type", "").split(";", 1)[0].strip()
        mime = content_type or "application/octet-stream"
        return audio, mime


def from_env() -> Voice | None:
    """Build a Voice instance from VOICE_PROVIDER ('edge', 'http', or 'none')."""
    provider = (os.environ.get("VOICE_PROVIDER", "edge").strip() or "edge").lower()
    if provider == "none":
        return None
    if provider == "http":
        url = os.environ.get("VOICE_URL", "").strip()
        if not url:
            raise VoiceError("VOICE_URL must be set when VOICE_PROVIDER=http.")
        return HttpVoice(url)
    if provider == "edge":
        copilot = os.environ.get("WEB_COPILOT_VOICE", DEFAULT_COPILOT_VOICE).strip() or DEFAULT_COPILOT_VOICE
        supplier = os.environ.get("WEB_SUPPLIER_VOICE", DEFAULT_SUPPLIER_VOICE).strip() or DEFAULT_SUPPLIER_VOICE
        return EdgeVoice({"copilot": copilot, "supplier": supplier})
    raise VoiceError(f"Unknown VOICE_PROVIDER: {provider!r}.")
