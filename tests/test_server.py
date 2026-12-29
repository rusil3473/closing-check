"""Tests for app/settings.py, app/limits.py, and app/server.py."""
from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import server as server_module
from app import twilio
from app.limits import Limits
from app.model import Say, Scenario
from app.server import BUSY_LINE, PAGE_NOT_BUILT_TEXT, create_app
from app.settings import Settings
from app.voice import VoiceError

TOKEN = "test-secret-auth-token-do-not-leak"
ACCOUNT_SID = "AC1234567890abcdef"
PUBLIC_URL = "https://closing-check.example.com"
WSS_URL = "wss://closing-check.example.com/twilio/relay"
PHONE_NUMBER = "+1 555 010 0000"


def make_phone_settings(**overrides: Any) -> Settings:
    data = {
        "public_url": PUBLIC_URL,
        "twilio_account_sid": ACCOUNT_SID,
        "twilio_auth_token": TOKEN,
        "twilio_number": PHONE_NUMBER,
    }
    data.update(overrides)
    return Settings(**data)


def make_pass(session_id: str, call_sid: str, token: str = TOKEN) -> str:
    return hmac.new(token.encode(), (session_id + call_sid).encode(), hashlib.sha256).hexdigest()


class FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeSession:
    def __init__(
        self,
        id: str,
        code: str,
        scenario: Scenario | None = None,
        supplier_mode: str = "auto",
        clock=None,
        **kwargs: Any,
    ) -> None:
        self.id = id
        self.code = code
        self.scenario = scenario if scenario is not None else Scenario()
        self.supplier_mode = supplier_mode
        self.clock = clock
        self.llm = kwargs.get("llm")
        self.phase = "waiting"
        self.hang_up = False
        self.end_reason: str | None = None
        self.latencies_ms: list[float] = []

        self.calls: list[tuple[str, Any]] = []
        self.start_says: list[Say] = [Say(role="copilot", text="Ready to listen.", interruptible=True)]
        self.hear_says: list[Say] = [Say(role="supplier", text="We can offer 480.", interruptible=True)]
        self.supplier_replies: list[Say] = [Say(role="supplier", text="Only 120 tons left.", interruptible=True)]
        self.check_says: list[Say] = [Say(role="copilot", text="Quantity is still open.", interruptible=False)]
        self.approve_result = True
        self.hang_up_on_hear = False
        self.approved_versions: list[int] = []

    def start(self) -> list[Say]:
        self.calls.append(("start", None))
        if self.phase != "waiting":
            return []
        self.phase = "live"
        return list(self.start_says)

    def hear(self, speaker: str, text: str) -> list[Say]:
        self.calls.append(("hear", (speaker, text)))
        if self.hang_up_on_hear:
            self.hang_up = True
        return list(self.hear_says)

    def supplier_line(self, line_id: str) -> list[Say]:
        self.calls.append(("supplier_line", line_id))
        return list(self.supplier_replies)

    def supplier_says(self, text: str) -> list[Say]:
        self.calls.append(("supplier_says", text))
        return [Say(role="supplier", text=text, interruptible=True)]

    def interrupted(self, heard: str) -> None:
        self.calls.append(("interrupted", heard))

    def manual_check(self) -> list[Say]:
        self.calls.append(("manual_check", None))
        return list(self.check_says)

    def end(self, reason: str) -> None:
        self.calls.append(("end", reason))
        self.phase = "ended"
        self.end_reason = reason

    def approve(self, version: int) -> bool:
        self.calls.append(("approve", version))
        if self.approve_result:
            self.approved_versions.append(version)
        return self.approve_result

    def note_latency(self, ms: float) -> None:
        self.latencies_ms.append(ms)

    def snapshot(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "code": self.code,
            "supplier_mode": self.supplier_mode,
            "phase": self.phase,
            "end_reason": self.end_reason,
            "approved_versions": list(self.approved_versions),
        }


def make_factory(created: list[FakeSession]):
    def factory(**kwargs: Any) -> FakeSession:
        sess = FakeSession(**kwargs)
        created.append(sess)
        return sess

    return factory


# --- Limits unit tests ---


def test_limits_sliding_window_counts_only_allowed() -> None:
    clock = FakeClock()
    lim = Limits(max_live=2, clock=clock)
    assert lim.allow("k", 2, 10.0) is True
    clock.advance(2.0)
    assert lim.allow("k", 2, 10.0) is True
    clock.advance(2.0)
    # Blocked hit must not extend the window
    assert lim.allow("k", 2, 10.0) is False
    clock.advance(6.1)  # First hit at t=100 is now > 10s old
    assert lim.allow("k", 2, 10.0) is True
    assert lim.allow("k", 2, 10.0) is False


def test_limits_live_tracking() -> None:
    lim = Limits(max_live=2)
    assert lim.enter("c1") is True
    assert lim.enter("c1") is True  # idempotent
    assert lim.enter("c2") is True
    assert lim.enter("c3") is False
    lim.leave("c1")
    assert lim.enter("c3") is True
    lim.leave("unknown")


# --- Settings unit tests ---


def test_settings_defaults() -> None:
    cfg = Settings()
    assert cfg.tts_provider == "ElevenLabs"
    assert cfg.copilot_voice == "UgBBYS2sOqTuMpoF3BR0-flash_v2_5"
    assert cfg.supplier_voice == "Fahco4VZzobUeiPqni1S-flash_v2_5"
    assert cfg.voice_provider == "edge"
    assert cfg.web_copilot_voice == "en-US-AndrewNeural"
    assert cfg.web_supplier_voice == "en-GB-RyanNeural"
    assert cfg.llm_provider == "ollama"
    assert cfg.ollama_host == "http://127.0.0.1:11434"
    assert cfg.ollama_model == "qwen3.5:4b"
    assert cfg.tts_per_ip_hour == 600


def test_settings_from_env_and_token_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PUBLIC_URL", "https://example.com/")
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", ACCOUNT_SID)
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", TOKEN)
    monkeypatch.setenv("TWILIO_NUMBER", PHONE_NUMBER)
    cfg = Settings.from_env()
    assert cfg.public_url == "https://example.com"
    assert cfg.phone_ready is True
    assert TOKEN not in repr(cfg)


# --- Health & no phone settings ---


def test_no_phone_settings_returns_503_and_health_false() -> None:
    created: list[FakeSession] = []
    app = create_app(
        Settings(),
        session_factory=make_factory(created),
        llm_factory=lambda: None,
        voice_factory=lambda: None,
    )
    client = TestClient(app)

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {
        "ok": True,
        "phone_ready": False,
        "ai_supplier": False,
        "voice": False,
    }

    assert client.post("/twilio/voice", data={"CallSid": "CA1"}).status_code == 503
    assert client.post("/twilio/code", data={"CallSid": "CA1"}).status_code == 503
    assert client.post("/twilio/status", data={"CallSid": "CA1"}).status_code == 503


# --- Session creation, validation, snapshot, rate limit, TTL ---


def test_create_get_validate_and_rate_limit() -> None:
    created: list[FakeSession] = []
    clock = FakeClock()
    app = create_app(make_phone_settings(), session_factory=make_factory(created), clock=clock)
    client = TestClient(app)

    res = client.post("/api/sessions", json={"scenario": None, "supplier_mode": "auto"})
    assert res.status_code == 200
    body = res.json()
    assert len(body["code"]) == 4 and body["code"].isdigit()
    assert body["phone_number"] == PHONE_NUMBER
    assert body["phone_ready"] is True
    assert TOKEN not in res.text

    sid = body["id"]
    snap = client.get(f"/api/sessions/{sid}")
    assert snap.status_code == 200
    assert snap.json()["phase"] == "waiting"
    assert TOKEN not in snap.text

    assert client.get("/api/sessions/does-not-exist").status_code == 404

    # Invalid scenarios -> 422
    bad_floor = {"scenario": {"list_price": 400, "floor_price": 450}, "supplier_mode": "auto"}
    assert client.post("/api/sessions", json=bad_floor).status_code == 422

    bad_reduced = {"scenario": {"floor_price": 470, "reduced_price": 460}, "supplier_mode": "auto"}
    assert client.post("/api/sessions", json=bad_reduced).status_code == 422

    extra_field = {"scenario": {"list_price": 480, "bogus": 1}, "supplier_mode": "auto"}
    assert client.post("/api/sessions", json=extra_field).status_code == 422

    bad_outer_extra = {"supplier_mode": "auto", "extra": True}
    assert client.post("/api/sessions", json=bad_outer_extra).status_code == 422

    bad_tons = {"scenario": {"available_tons": 0}, "supplier_mode": "auto"}
    assert client.post("/api/sessions", json=bad_tons).status_code == 422

    # 30 total creates allowed per IP per hour (5 invalid 422s did not count, 1 succeeded above)
    for _ in range(29):
        r = client.post("/api/sessions", json={"scenario": None, "supplier_mode": "auto"})
        assert r.status_code == 200
    r31 = client.post("/api/sessions", json={"scenario": None, "supplier_mode": "auto"})
    assert r31.status_code == 429
    assert "Too many sessions" in r31.json()["detail"]

    # After 1 hour, TTL drops old sessions on next create and limit resets
    clock.advance(3601.0)
    fresh = client.post("/api/sessions", json={"scenario": None, "supplier_mode": "auto"})
    assert fresh.status_code == 200
    assert client.get(f"/api/sessions/{sid}").status_code == 404


# --- Approve ---


def test_approve_ok_and_conflict() -> None:
    created: list[FakeSession] = []
    app = create_app(Settings(), session_factory=make_factory(created))
    client = TestClient(app)

    sid = client.post("/api/sessions", json={"scenario": None, "supplier_mode": "auto"}).json()["id"]
    sess = created[0]

    ok = client.post(f"/api/sessions/{sid}/approve", json={"version": 3})
    assert ok.status_code == 200
    assert ok.json() == {"approved": True}
    assert ("approve", 3) in sess.calls

    sess.approve_result = False
    conflict = client.post(f"/api/sessions/{sid}/approve", json={"version": 2})
    assert conflict.status_code == 409
    assert "terms changed" in conflict.json()["detail"]


# --- Soundboard ---


def test_soundboard_auto_404_and_no_live_call_409() -> None:
    created: list[FakeSession] = []
    app = create_app(Settings(), session_factory=make_factory(created))
    client = TestClient(app)

    auto_id = client.post("/api/sessions", json={"scenario": None, "supplier_mode": "auto"}).json()["id"]
    assert client.get(f"/api/sessions/{auto_id}/soundboard").status_code == 404
    assert client.post(f"/api/sessions/{auto_id}/supplier", json={"line_id": "stock"}).status_code == 404

    sb_id = client.post("/api/sessions", json={"scenario": None, "supplier_mode": "soundboard"}).json()["id"]
    sb = client.get(f"/api/sessions/{sb_id}/soundboard")
    assert sb.status_code == 200
    assert any(line["id"] == "stock" for line in sb.json()["lines"])

    assert client.post(f"/api/sessions/{sb_id}/supplier", json={"line_id": "stock"}).status_code == 409
    assert client.post(f"/api/sessions/{auto_id}/supplier", json={"text": "Hello"}).status_code == 404
    assert client.post(f"/api/sessions/{sb_id}/supplier", json={"text": "Hello"}).status_code == 409
    assert client.post(f"/api/sessions/{sb_id}/supplier", json={}).status_code == 422
    assert client.post(f"/api/sessions/{sb_id}/supplier", json={"line_id": None, "text": None}).status_code == 422
    assert client.post(f"/api/sessions/{sb_id}/supplier", json={"line_id": "stock", "text": "Hello"}).status_code == 422
    assert client.post(f"/api/sessions/{sb_id}/supplier", json={"text": ""}).status_code == 422
    assert client.post(f"/api/sessions/{sb_id}/supplier", json={"text": "x" * 301}).status_code == 422


def test_supplier_text_delivers_to_browser_ws_and_rate_limits() -> None:
    created: list[FakeSession] = []
    clock = FakeClock()
    app = create_app(Settings(), session_factory=make_factory(created), clock=clock)
    client = TestClient(app)

    sid = client.post("/api/sessions", json={"scenario": None, "supplier_mode": "soundboard"}).json()["id"]
    sess = created[0]

    with client.websocket_connect(f"/api/sessions/{sid}/browser") as ws:
        ws.send_json({"type": "start"})
        ws.receive_json()

        r = client.post(f"/api/sessions/{sid}/supplier", json={"text": "We only have 120 tons."})
        assert r.status_code == 200
        assert r.json() == {"ok": True, "sent": 1}
        pushed = ws.receive_json()
        assert pushed == {
            "type": "say",
            "role": "supplier",
            "text": "We only have 120 tons.",
            "interruptible": True,
        }
        assert ("supplier_says", "We only have 120 tons.") in sess.calls

        # 59 more allowed (60 total per session per minute)
        for i in range(59):
            ok = client.post(f"/api/sessions/{sid}/supplier", json={"text": f"Line {i}"})
            assert ok.status_code == 200
            ws.receive_json()

        limited = client.post(f"/api/sessions/{sid}/supplier", json={"text": "One too many"})
        assert limited.status_code == 429

        clock.advance(60.1)
        again = client.post(f"/api/sessions/{sid}/supplier", json={"text": "After reset"})
        assert again.status_code == 200
        assert ws.receive_json()["text"] == "After reset"


# --- Browser WebSocket ---


def test_browser_ws_flow_and_single_connection() -> None:
    created: list[FakeSession] = []
    clock = FakeClock()
    app = create_app(Settings(), session_factory=make_factory(created), clock=clock)
    client = TestClient(app)

    sid = client.post("/api/sessions", json={"scenario": None, "supplier_mode": "soundboard"}).json()["id"]
    sess = created[0]

    with client.websocket_connect(f"/api/sessions/{sid}/browser") as ws:
        ws.send_json({"type": "start"})
        msg = ws.receive_json()
        assert msg == {"type": "say", "role": "copilot", "text": "Ready to listen.", "interruptible": True}

        # Second socket on same session is rejected
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect(f"/api/sessions/{sid}/browser"):
                pass
        assert exc_info.value.code == 1008

        # Soundboard click pushes to live browser call
        click = client.post(f"/api/sessions/{sid}/supplier", json={"line_id": "stock"})
        assert click.status_code == 200
        pushed = ws.receive_json()
        assert pushed == {"type": "say", "role": "supplier", "text": "Only 120 tons left.", "interruptible": True}
        assert ("supplier_line", "stock") in sess.calls

        # Buyer text triggers hear + latency recording
        ws.send_json({"type": "buyer", "text": "We need 150 metric tons."})
        reply = ws.receive_json()
        assert reply["type"] == "say" and reply["role"] == "supplier"
        assert ("hear", ("buyer", "We need 150 metric tons.")) in sess.calls
        assert len(sess.latencies_ms) == 1

        # Interrupt & manual check
        ws.send_json({"type": "interrupt", "heard": "We can"})
        ws.send_json({"type": "check"})
        check_reply = ws.receive_json()
        assert check_reply == {"type": "say", "role": "copilot", "text": "Quantity is still open.", "interruptible": False}
        assert ("interrupted", "We can") in sess.calls
        assert ("manual_check", None) in sess.calls

        # hang_up emits {"type": "end"}
        sess.hang_up_on_hear = True
        ws.send_json({"type": "buyer", "text": "Goodbye."})
        assert ws.receive_json()["type"] == "say"
        assert ws.receive_json() == {"type": "end"}


# --- Twilio HTTP webhooks ---


def test_twilio_voice_and_code_and_limits() -> None:
    created: list[FakeSession] = []
    cfg = make_phone_settings(daily_calls=2, caller_daily_calls=2)
    app = create_app(cfg, session_factory=make_factory(created))
    client = TestClient(app)

    sess_resp = client.post("/api/sessions", json={"scenario": None, "supplier_mode": "auto"}).json()
    sid, code = sess_resp["id"], sess_resp["code"]

    # Bad signature -> 403
    voice_params = {"CallSid": "CA100", "From": "+15551234567"}
    bad = client.post("/twilio/voice", data=voice_params, headers={"X-Twilio-Signature": "wrong"})
    assert bad.status_code == 403
    assert TOKEN not in bad.text

    # Good signature -> <Gather
    sig = twilio.signature(TOKEN, PUBLIC_URL + "/twilio/voice", voice_params)
    ok = client.post("/twilio/voice", data=voice_params, headers={"X-Twilio-Signature": sig})
    assert ok.status_code == 200
    assert "<Gather" in ok.text
    assert TOKEN not in ok.text

    # Matching code -> ConversationRelay with two <Language> tags and session id param
    code_params = {"CallSid": "CA100", "Digits": code}
    code_sig = twilio.signature(TOKEN, PUBLIC_URL + "/twilio/code", code_params)
    code_res = client.post("/twilio/code", data=code_params, headers={"X-Twilio-Signature": code_sig})
    assert code_res.status_code == 200
    assert "<ConversationRelay" in code_res.text
    assert TOKEN not in code_res.text

    root = ET.fromstring(code_res.text)
    languages = root.findall(".//Language")
    assert len(languages) == 2
    params_map = {el.attrib["name"]: el.attrib["value"] for el in root.findall(".//Parameter")}
    assert params_map["s"] == sid
    assert params_map["pass"] == make_pass(sid, "CA100")

    # Code is consumed once used; next wrong code retries once, second wrong code creates phone-only session
    wrong_params = {"CallSid": "CA101", "Digits": code}
    wrong_sig = twilio.signature(TOKEN, PUBLIC_URL + "/twilio/code", wrong_params)
    retry = client.post("/twilio/code", data=wrong_params, headers={"X-Twilio-Signature": wrong_sig})
    assert retry.status_code == 200
    assert "<Gather" in retry.text

    retry2 = client.post("/twilio/code", data=wrong_params, headers={"X-Twilio-Signature": wrong_sig})
    assert retry2.status_code == 200
    assert "<ConversationRelay" in retry2.text
    assert len(created) == 2

    # Empty Digits -> new phone-only session
    empty_params = {"CallSid": "CA102", "Digits": ""}
    empty_sig = twilio.signature(TOKEN, PUBLIC_URL + "/twilio/code", empty_params)
    empty_res = client.post("/twilio/code", data=empty_params, headers={"X-Twilio-Signature": empty_sig})
    assert empty_res.status_code == 200
    assert "<ConversationRelay" in empty_res.text
    assert len(created) == 3
    empty_root = ET.fromstring(empty_res.text)
    empty_s = {el.attrib["name"]: el.attrib["value"] for el in empty_root.findall(".//Parameter")}["s"]
    assert empty_s == created[2].id

    # Daily limit reached -> busy goodbye message
    v2_params = {"CallSid": "CA103", "From": "+15559990000"}
    v2_sig = twilio.signature(TOKEN, PUBLIC_URL + "/twilio/voice", v2_params)
    assert "<Gather" in client.post("/twilio/voice", data=v2_params, headers={"X-Twilio-Signature": v2_sig}).text

    v3_params = {"CallSid": "CA104", "From": "+15559991111"}
    v3_sig = twilio.signature(TOKEN, PUBLIC_URL + "/twilio/voice", v3_params)
    busy = client.post("/twilio/voice", data=v3_params, headers={"X-Twilio-Signature": v3_sig})
    assert busy.status_code == 200
    assert BUSY_LINE in busy.text
    assert "<Hangup/>" in busy.text

    # Status webhook
    st_params = {"CallSid": "CA100", "CallStatus": "completed"}
    assert client.post("/twilio/status", data=st_params, headers={"X-Twilio-Signature": "bad"}).status_code == 403
    st_sig = twilio.signature(TOKEN, PUBLIC_URL + "/twilio/status", st_params)
    assert client.post("/twilio/status", data=st_params, headers={"X-Twilio-Signature": st_sig}).status_code == 204


# --- Twilio Relay WebSocket ---


def test_twilio_relay_ws_auth_and_messages() -> None:
    created: list[FakeSession] = []
    cfg = make_phone_settings(max_live_calls=1)
    app = create_app(cfg, session_factory=make_factory(created))
    client = TestClient(app)

    sid = client.post("/api/sessions", json={"scenario": None, "supplier_mode": "auto"}).json()["id"]
    sess = created[0]

    # Bad signature closes 1008
    with pytest.raises(WebSocketDisconnect) as bad_exc:
        with client.websocket_connect("/twilio/relay", headers={"X-Twilio-Signature": "nope"}):
            pass
    assert bad_exc.value.code == 1008

    good_sig = twilio.signature(TOKEN, WSS_URL)
    headers = {"X-Twilio-Signature": good_sig}

    # Bad pass closes 1008
    with client.websocket_connect("/twilio/relay", headers=headers) as ws:
        ws.send_text(json.dumps({
            "type": "setup",
            "accountSid": ACCOUNT_SID,
            "callSid": "CA200",
            "customParameters": {"s": sid, "pass": "bad-pass"},
        }))
        with pytest.raises(WebSocketDisconnect) as pass_exc:
            ws.receive_text()
        assert pass_exc.value.code == 1008

    # Valid setup -> start says arrive as JSON with "lang"
    with client.websocket_connect("/twilio/relay", headers=headers) as ws:
        ws.send_text(json.dumps({
            "type": "setup",
            "accountSid": ACCOUNT_SID,
            "callSid": "CA200",
            "customParameters": {"s": sid, "pass": make_pass(sid, "CA200")},
        }))
        start_msg = json.loads(ws.receive_text())
        assert start_msg["type"] == "text"
        assert start_msg["lang"] == "en-US"
        assert start_msg["token"] == "Ready to listen."
        assert start_msg["last"] is True

        # Non-final prompt ignored
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "partial", "last": False}))

        # Final prompt calls hear
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "We need 150 tons.", "last": True}))
        reply = json.loads(ws.receive_text())
        assert reply["lang"] == "en-GB"
        assert ("hear", ("buyer", "We need 150 tons.")) in sess.calls
        assert ("hear", ("buyer", "partial")) not in sess.calls
        assert len(sess.latencies_ms) == 1

        # Interrupt calls interrupted with utteranceUntilInterrupt
        ws.send_text(json.dumps({"type": "interrupt", "utteranceUntilInterrupt": "We can offer"}))

        # DTMF 1 calls manual_check
        ws.send_text(json.dumps({"type": "dtmf", "digit": "1"}))
        check_msg = json.loads(ws.receive_text())
        assert check_msg["lang"] == "en-US"
        assert check_msg["token"] == "Quantity is still open."

        # Error message logged, does not close call
        ws.send_text(json.dumps({"type": "error", "description": "minor warning"}))

        assert ("interrupted", "We can offer") in sess.calls
        assert ("manual_check", None) in sess.calls

    assert sess.phase == "ended"


# --- SSE stream ---


def test_sse_stream_sends_initial_snapshot() -> None:
    created: list[FakeSession] = []
    app = create_app(Settings(), session_factory=make_factory(created))
    client = TestClient(app)

    sid = client.post("/api/sessions", json={"scenario": None, "supplier_mode": "auto"}).json()["id"]
    created[0].end("done")

    with client.stream("GET", f"/api/sessions/{sid}/stream") as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        lines = []
        for line in resp.iter_lines():
            if line:
                lines.append(line)
                break
        assert len(lines) == 1
        assert lines[0].startswith("data: ")
        payload = json.loads(lines[0][len("data: "):])
        assert payload["id"] == sid
        assert payload["phase"] == "ended"
        assert payload["thinking"] is False


# --- TTS, LLM warm-up, concurrency, and SPA serving ---


class _FakeVoice:
    def __init__(self, audio: bytes = b"ID3fake", mime: str = "audio/mpeg", fail: bool = False) -> None:
        self.audio = audio
        self.mime = mime
        self.fail = fail
        self.calls: list[tuple[str, str]] = []

    async def synthesize(self, text: str, role: str) -> tuple[bytes, str]:
        self.calls.append((text, role))
        if self.fail:
            raise VoiceError("synthetic failure")
        return self.audio, self.mime


def test_tts_route_cache_errors_and_rate_limit() -> None:
    fake_voice = _FakeVoice()
    app = create_app(
        Settings(tts_per_ip_hour=2),
        session_factory=make_factory([]),
        llm_factory=lambda: None,
        voice_factory=lambda: fake_voice,
    )
    client = TestClient(app)

    r1 = client.post("/api/tts", json={"text": "Hello buyer.", "role": "copilot"})
    assert r1.status_code == 200
    assert r1.content == b"ID3fake"
    assert r1.headers["content-type"].startswith("audio/mpeg")
    assert r1.headers["cache-control"] == "private, max-age=3600"
    assert fake_voice.calls == [("Hello buyer.", "copilot")]

    # Second identical request served from cache
    r2 = client.post("/api/tts", json={"text": "Hello buyer.", "role": "copilot"})
    assert r2.status_code == 200
    assert r2.content == b"ID3fake"
    assert len(fake_voice.calls) == 1

    # Validation error (> 400 chars) -> 422 (does not consume rate limit)
    too_long = client.post("/api/tts", json={"text": "x" * 401, "role": "supplier"})
    assert too_long.status_code == 422

    # 3rd valid request hits tts_per_ip_hour=2 -> 429
    r3 = client.post("/api/tts", json={"text": "Another line.", "role": "supplier"})
    assert r3.status_code == 429

    # Missing voice -> 503
    no_voice_app = create_app(
        Settings(),
        session_factory=make_factory([]),
        llm_factory=lambda: None,
        voice_factory=lambda: None,
    )
    no_voice_client = TestClient(no_voice_app)
    r_missing = no_voice_client.post("/api/tts", json={"text": "Hi", "role": "copilot"})
    assert r_missing.status_code == 503
    assert r_missing.json() == {"detail": "Voice is not available."}

    # Failing voice -> 503
    failing_app = create_app(
        Settings(),
        session_factory=make_factory([]),
        llm_factory=lambda: None,
        voice_factory=lambda: _FakeVoice(fail=True),
    )
    failing_client = TestClient(failing_app)
    r_fail = failing_client.post("/api/tts", json={"text": "Hi", "role": "supplier"})
    assert r_fail.status_code == 503
    assert r_fail.json() == {"detail": "Voice is not available."}


def test_health_tracks_llm_warm_and_voice_and_passes_llm_to_session() -> None:
    warm_started = threading.Event()
    allow_warm_finish = threading.Event()
    warm_done = threading.Event()

    class _FakeLLM:
        def warm(self) -> bool:
            warm_started.set()
            allow_warm_finish.wait(timeout=5.0)
            warm_done.set()
            return True

    fake_llm = _FakeLLM()
    fake_voice = _FakeVoice()
    created: list[FakeSession] = []
    app = create_app(
        Settings(),
        session_factory=make_factory(created),
        llm_factory=lambda: fake_llm,
        voice_factory=lambda: fake_voice,
    )

    with TestClient(app) as client:
        assert warm_started.wait(timeout=2.0)
        before = client.get("/api/health").json()
        assert before["ai_supplier"] is False
        assert before["voice"] is True

        allow_warm_finish.set()
        assert warm_done.wait(timeout=2.0)

        # Give the event loop a moment to assign llm_ready after thread returns
        deadline = time.monotonic() + 2.0
        after = before
        while time.monotonic() < deadline:
            after = client.get("/api/health").json()
            if after["ai_supplier"] is True:
                break
            time.sleep(0.02)
        assert after["ai_supplier"] is True
        assert after["voice"] is True

        res = client.post("/api/sessions", json={"scenario": None, "supplier_mode": "auto"})
        assert res.status_code == 200
        assert len(created) == 1
        assert created[0].llm is fake_llm


def test_slow_session_keeps_order_and_health_responsive() -> None:
    first_in_hear = threading.Event()
    order: list[str] = []

    class _SlowSession(FakeSession):
        def hear(self, speaker: str, text: str) -> list[Say]:
            self.calls.append(("hear", (speaker, text)))
            order.append(f"start:{text}")
            if text == "first":
                first_in_hear.set()
            time.sleep(0.3)
            order.append(f"end:{text}")
            return [Say(role="supplier", text=f"reply:{text}", interruptible=True)]

    created: list[_SlowSession] = []

    def slow_factory(**kwargs: Any) -> _SlowSession:
        s = _SlowSession(**kwargs)
        created.append(s)
        return s

    app = create_app(
        Settings(),
        session_factory=slow_factory,
        llm_factory=lambda: None,
        voice_factory=lambda: None,
    )
    client = TestClient(app)
    sid = client.post("/api/sessions", json={"scenario": None, "supplier_mode": "auto"}).json()["id"]

    with client.websocket_connect(f"/api/sessions/{sid}/browser") as ws:
        ws.send_json({"type": "start"})
        ws.receive_json()

        ws.send_json({"type": "buyer", "text": "first"})
        ws.send_json({"type": "buyer", "text": "second"})

        assert first_in_hear.wait(timeout=2.0)
        t0 = time.monotonic()
        health = client.get("/api/health")
        elapsed = time.monotonic() - t0
        assert health.status_code == 200
        assert elapsed < 0.2

        r1 = ws.receive_json()
        r2 = ws.receive_json()
        assert r1["text"] == "reply:first"
        assert r2["text"] == "reply:second"
        assert order == ["start:first", "end:first", "start:second", "end:second"]


def test_twilio_relay_sets_thinking_flag_when_slow(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server_module, "THINKING_DELAY_SECONDS", 0.05)

    class _SlowRelaySession(FakeSession):
        def hear(self, speaker: str, text: str) -> list[Say]:
            time.sleep(0.18)
            return [Say(role="supplier", text="Slow reply.", interruptible=True)]

    created: list[_SlowRelaySession] = []

    def slow_factory(**kwargs: Any) -> _SlowRelaySession:
        s = _SlowRelaySession(**kwargs)
        created.append(s)
        return s

    cfg = make_phone_settings(max_live_calls=1)
    app = create_app(
        cfg,
        session_factory=slow_factory,
        llm_factory=lambda: None,
        voice_factory=lambda: None,
    )
    client = TestClient(app)
    sid = client.post("/api/sessions", json={"scenario": None, "supplier_mode": "auto"}).json()["id"]
    good_sig = twilio.signature(TOKEN, WSS_URL)

    with client.websocket_connect("/twilio/relay", headers={"X-Twilio-Signature": good_sig}) as ws:
        ws.send_text(json.dumps({
            "type": "setup",
            "accountSid": ACCOUNT_SID,
            "callSid": "CA300",
            "customParameters": {"s": sid, "pass": make_pass(sid, "CA300")},
        }))
        ws.receive_text()

        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "Need quote.", "last": True}))
        deadline = time.monotonic() + 1.0
        saw_thinking = False
        while time.monotonic() < deadline:
            if client.get(f"/api/sessions/{sid}").json()["thinking"] is True:
                saw_thinking = True
                break
            time.sleep(0.01)
        assert saw_thinking is True

        reply = json.loads(ws.receive_text())
        assert reply["token"] == "Slow reply."
        assert client.get(f"/api/sessions/{sid}").json()["thinking"] is False


def test_spa_index_served_or_503(tmp_path: Path) -> None:
    # Missing index.html -> 503 plain text
    missing_app = create_app(
        Settings(),
        session_factory=make_factory([]),
        llm_factory=lambda: None,
        voice_factory=lambda: None,
        static_dir=tmp_path,
    )
    missing_client = TestClient(missing_app)
    r_root = missing_client.get("/")
    assert r_root.status_code == 503
    assert r_root.text == PAGE_NOT_BUILT_TEXT
    r_sb = missing_client.get("/soundboard")
    assert r_sb.status_code == 503
    assert r_sb.text == PAGE_NOT_BUILT_TEXT

    # Present index.html -> 200 for / and /soundboard
    (tmp_path / "index.html").write_text("<html><body>Closing Check SPA</body></html>", encoding="utf-8")
    present_app = create_app(
        Settings(),
        session_factory=make_factory([]),
        llm_factory=lambda: None,
        voice_factory=lambda: None,
        static_dir=tmp_path,
    )
    present_client = TestClient(present_app)
    ok_root = present_client.get("/")
    assert ok_root.status_code == 200
    assert "Closing Check SPA" in ok_root.text
    ok_sb = present_client.get("/soundboard")
    assert ok_sb.status_code == 200
    assert "Closing Check SPA" in ok_sb.text
