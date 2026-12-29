"""Tests for app/voice.py (all network/edge_tts calls mocked)."""
from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from app import voice as voice_module
from app.voice import (
    DEFAULT_COPILOT_VOICE,
    DEFAULT_SUPPLIER_VOICE,
    EdgeVoice,
    HttpVoice,
    VoiceError,
    from_env,
)


class _FakeCommunicate:
    def __init__(self, text: str, voice: str, chunks: list[dict[str, Any]], exc: Exception | None = None) -> None:
        self.text = text
        self.voice = voice
        self._chunks = chunks
        self._exc = exc

    async def stream(self):
        if self._exc is not None:
            raise self._exc
        for chunk in self._chunks:
            yield chunk


def test_edge_voice_joins_audio_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, str]] = []

    def fake_communicate(text: str, voice: str) -> _FakeCommunicate:
        seen.append((text, voice))
        return _FakeCommunicate(
            text,
            voice,
            chunks=[
                {"type": "WordBoundary", "text": "Hello"},
                {"type": "audio", "data": b"abc"},
                {"type": "audio", "data": b"def"},
                {"type": "audio", "data": b""},
            ],
        )

    monkeypatch.setattr(voice_module.edge_tts, "Communicate", fake_communicate)
    v = EdgeVoice({"copilot": "en-US-AndrewNeural", "supplier": "en-GB-RyanNeural"})
    audio, mime = asyncio.run(v.synthesize("Hello buyer.", "copilot"))
    assert audio == b"abcdef"
    assert mime == "audio/mpeg"
    assert seen == [("Hello buyer.", "en-US-AndrewNeural")]


def test_edge_voice_empty_audio_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_communicate(text: str, voice: str) -> _FakeCommunicate:
        return _FakeCommunicate(text, voice, chunks=[{"type": "WordBoundary", "text": "Hi"}])

    monkeypatch.setattr(voice_module.edge_tts, "Communicate", fake_communicate)
    v = EdgeVoice({"copilot": "en-US-AndrewNeural", "supplier": "en-GB-RyanNeural"})
    with pytest.raises(VoiceError):
        asyncio.run(v.synthesize("Hi", "supplier"))


def test_edge_voice_failure_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_communicate(text: str, voice: str) -> _FakeCommunicate:
        return _FakeCommunicate(text, voice, chunks=[], exc=RuntimeError("boom"))

    monkeypatch.setattr(voice_module.edge_tts, "Communicate", fake_communicate)
    v = EdgeVoice({"copilot": "en-US-AndrewNeural", "supplier": "en-GB-RyanNeural"})
    with pytest.raises(VoiceError):
        asyncio.run(v.synthesize("Hi", "copilot"))


def test_http_voice_posts_json_and_returns_audio() -> None:
    captured: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append((str(request.url), json.loads(request.content.decode())))
        return httpx.Response(200, content=b"RIFFwave", headers={"Content-Type": "audio/wav; charset=binary"})

    v = HttpVoice("https://voice.example.test/synth", transport=httpx.MockTransport(handler))
    audio, mime = asyncio.run(v.synthesize("Offer is 480.", "supplier"))
    assert audio == b"RIFFwave"
    assert mime == "audio/wav"
    assert captured == [("https://voice.example.test/synth", {"text": "Offer is 480.", "role": "supplier"})]


def test_http_voice_non_2xx_and_empty_raise() -> None:
    err_transport = httpx.MockTransport(lambda req: httpx.Response(500, text="server error"))
    v_err = HttpVoice("https://voice.example.test/synth", transport=err_transport)
    with pytest.raises(VoiceError):
        asyncio.run(v_err.synthesize("Hello", "copilot"))

    empty_transport = httpx.MockTransport(
        lambda req: httpx.Response(200, content=b"", headers={"Content-Type": "audio/mpeg"})
    )
    v_empty = HttpVoice("https://voice.example.test/synth", transport=empty_transport)
    with pytest.raises(VoiceError):
        asyncio.run(v_empty.synthesize("Hello", "copilot"))


def test_from_env_providers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VOICE_PROVIDER", raising=False)
    monkeypatch.delenv("WEB_COPILOT_VOICE", raising=False)
    monkeypatch.delenv("WEB_SUPPLIER_VOICE", raising=False)
    default_voice = from_env()
    assert isinstance(default_voice, EdgeVoice)
    assert default_voice._voices == {
        "copilot": DEFAULT_COPILOT_VOICE,
        "supplier": DEFAULT_SUPPLIER_VOICE,
    }

    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setenv("WEB_COPILOT_VOICE", "custom-us")
    monkeypatch.setenv("WEB_SUPPLIER_VOICE", "custom-gb")
    custom_edge = from_env()
    assert isinstance(custom_edge, EdgeVoice)
    assert custom_edge._voices == {"copilot": "custom-us", "supplier": "custom-gb"}

    monkeypatch.setenv("VOICE_PROVIDER", "http")
    monkeypatch.setenv("VOICE_URL", "https://voice.example.test/api")
    http_voice = from_env()
    assert isinstance(http_voice, HttpVoice)
    assert http_voice.url == "https://voice.example.test/api"

    monkeypatch.setenv("VOICE_PROVIDER", "none")
    assert from_env() is None
