"""Offline tests for preflight.py (no network required)."""
from __future__ import annotations

import httpx
import pytest

import preflight
from app.settings import Settings
from app.voice import VoiceError

FAKE_SID = "AC1234567890abcdef1234567890abcd"
FAKE_TOKEN = "super_secret_token_value_987654"
FAKE_NUMBER = "+15551234567"
FAKE_PUBLIC_URL = "https://closing-check-demo.trycloudflare.com"


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_mask_sid():
    assert preflight.mask_sid(FAKE_SID) == "****abcd"
    assert preflight.mask_sid("12") == "**"
    assert preflight.mask_sid("") == "(unset)"


def test_check_packages_pass_and_fail():
    ok = preflight.check_packages(import_fn=lambda name: object())
    assert ok.status == "OK"

    def fail_edge(name: str):
        if name == "edge_tts":
            raise ImportError("no edge_tts")
        return object()

    fail = preflight.check_packages(import_fn=fail_edge)
    assert fail.status == "FAIL"
    assert "edge_tts" in fail.message
    assert "pip install" in fail.fix


def test_check_static_page_pass_and_fail(tmp_path):
    missing = tmp_path / "index.html"
    fail = preflight.check_static_page(missing)
    assert fail.status == "FAIL"
    assert "npm --prefix web run build" in fail.fix

    missing.write_text("<html></html>", encoding="utf-8")
    ok = preflight.check_static_page(missing)
    assert ok.status == "OK"


def test_check_ollama_model_pass_missing_and_unreachable():
    ok_client = _mock_client(
        lambda req: httpx.Response(200, json={"models": [{"name": "qwen3.5:4b"}]})
    )
    ok = preflight.check_ollama_model("http://127.0.0.1:11434", "qwen3.5:4b", client=ok_client)
    assert ok.status == "OK"

    missing_client = _mock_client(
        lambda req: httpx.Response(200, json={"models": [{"name": "other:latest"}]})
    )
    missing = preflight.check_ollama_model(
        "http://127.0.0.1:11434", "qwen3.5:4b", client=missing_client
    )
    assert missing.status == "FAIL"
    assert "ollama pull qwen3.5:4b" in missing.fix

    def raise_connect(req):
        raise httpx.ConnectError("refused")

    down_client = _mock_client(raise_connect)
    down = preflight.check_ollama_model(
        "http://localhost:11434", "qwen3.5:4b", client=down_client
    )
    assert down.status == "FAIL"
    assert "127.0.0.1" in down.fix


def test_check_ollama_warm_fast_slow_localhost_and_error():
    client = _mock_client(
        lambda req: httpx.Response(200, json={"message": {"content": "hi"}})
    )
    ticks_fast = iter([10.0, 10.8])
    fast = preflight.check_ollama_warm(
        "http://127.0.0.1:11434",
        "qwen3.5:4b",
        client=client,
        clock=lambda: next(ticks_fast),
    )
    assert fast.status == "OK"

    ticks_slow = iter([10.0, 13.5])
    slow = preflight.check_ollama_warm(
        "http://localhost:11434",
        "qwen3.5:4b",
        client=client,
        clock=lambda: next(ticks_slow),
    )
    assert slow.status == "WARN"
    assert "127.0.0.1" in slow.fix

    def fail_post(req):
        raise httpx.ReadTimeout("timeout")

    err = preflight.check_ollama_warm(
        "http://127.0.0.1:11434",
        "qwen3.5:4b",
        client=_mock_client(fail_post),
    )
    assert err.status == "WARN"


def test_check_voice_pass_none_and_error():
    class FakeVoice:
        async def synthesize(self, text: str, role: str) -> tuple[bytes, str]:
            assert text == "Testing."
            return b"MP3BYTES", "audio/mpeg"

    ok = preflight.check_voice(voice_factory=FakeVoice)
    assert ok.status == "OK"

    disabled = preflight.check_voice(voice_factory=lambda: None)
    assert disabled.status == "WARN"
    assert "text only" in disabled.message

    class FailingVoice:
        async def synthesize(self, text: str, role: str) -> tuple[bytes, str]:
            raise VoiceError("offline")

    warn = preflight.check_voice(voice_factory=FailingVoice)
    assert warn.status == "WARN"
    assert "text only" in warn.message


def test_check_public_health_pass_and_fail():
    assert preflight.check_public_health("").status == "FAIL"
    assert preflight.check_public_health("http://plain.example.com").status == "FAIL"

    ok_client = _mock_client(lambda req: httpx.Response(200, json={"ok": True}))
    ok = preflight.check_public_health(FAKE_PUBLIC_URL + "/", client=ok_client)
    assert ok.status == "OK"

    bad_client = _mock_client(lambda req: httpx.Response(200, json={"ok": False}))
    assert preflight.check_public_health(FAKE_PUBLIC_URL, client=bad_client).status == "FAIL"

    err_client = _mock_client(lambda req: httpx.Response(502, text="bad gateway"))
    assert preflight.check_public_health(FAKE_PUBLIC_URL, client=err_client).status == "FAIL"


def test_check_twilio_env_masks_sid_and_hides_token():
    ok = preflight.check_twilio_env(FAKE_SID, FAKE_TOKEN, FAKE_NUMBER)
    line = ok.format_line()
    assert ok.status == "OK"
    assert "****abcd" in line
    assert FAKE_SID not in line
    assert FAKE_TOKEN not in line

    fail = preflight.check_twilio_env("", FAKE_TOKEN, "")
    assert fail.status == "FAIL"
    assert "TWILIO_ACCOUNT_SID" in fail.message
    assert "TWILIO_NUMBER" in fail.message
    assert FAKE_TOKEN not in fail.format_line()


def test_check_twilio_webhook_pass_mismatch_missing_and_auth_error():
    expected = f"{FAKE_PUBLIC_URL}/twilio/voice"
    seen: list[httpx.Request] = []

    def ok_handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(
            200,
            json={
                "incoming_phone_numbers": [
                    {
                        "phone_number": FAKE_NUMBER,
                        "voice_url": expected,
                        "voice_method": "POST",
                    }
                ]
            },
        )

    ok = preflight.check_twilio_webhook(
        FAKE_SID, FAKE_TOKEN, FAKE_NUMBER, FAKE_PUBLIC_URL, client=_mock_client(ok_handler)
    )
    assert ok.status == "OK"
    assert len(seen) == 1
    assert seen[0].url.params["PhoneNumber"] == FAKE_NUMBER
    assert FAKE_TOKEN not in ok.format_line()

    def mismatch_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "incoming_phone_numbers": [
                    {
                        "phone_number": FAKE_NUMBER,
                        "voice_url": "https://old-tunnel.example.com/twilio/voice",
                    }
                ]
            },
        )

    mismatch = preflight.check_twilio_webhook(
        FAKE_SID, FAKE_TOKEN, FAKE_NUMBER, FAKE_PUBLIC_URL, client=_mock_client(mismatch_handler)
    )
    assert mismatch.status == "FAIL"
    assert expected in mismatch.fix
    assert FAKE_TOKEN not in mismatch.format_line()

    missing_client = _mock_client(
        lambda req: httpx.Response(200, json={"incoming_phone_numbers": []})
    )
    missing = preflight.check_twilio_webhook(
        FAKE_SID, FAKE_TOKEN, FAKE_NUMBER, FAKE_PUBLIC_URL, client=missing_client
    )
    assert missing.status == "FAIL"
    assert FAKE_TOKEN not in missing.format_line()

    unauth_client = _mock_client(lambda req: httpx.Response(401, text=f"bad {FAKE_TOKEN}"))
    unauth = preflight.check_twilio_webhook(
        FAKE_SID, FAKE_TOKEN, FAKE_NUMBER, FAKE_PUBLIC_URL, client=unauth_client
    )
    assert unauth.status == "FAIL"
    assert FAKE_TOKEN not in unauth.format_line()
    assert FAKE_SID not in unauth.format_line()


def test_main_exit_code_and_no_secret_in_stdout(monkeypatch, capsys, tmp_path):
    index = tmp_path / "index.html"
    index.write_text("<html></html>", encoding="utf-8")

    settings = Settings(
        public_url=FAKE_PUBLIC_URL,
        twilio_account_sid=FAKE_SID,
        twilio_auth_token=FAKE_TOKEN,
        twilio_number=FAKE_NUMBER,
        ollama_host="http://127.0.0.1:11434",
        ollama_model="qwen3.5:4b",
    )

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3.5:4b"}]})
        if path == "/api/chat":
            return httpx.Response(200, json={"message": {"content": "hi"}})
        if path == "/api/health":
            return httpx.Response(200, json={"ok": True})
        if path.endswith("/IncomingPhoneNumbers.json"):
            return httpx.Response(
                200,
                json={
                    "incoming_phone_numbers": [
                        {
                            "phone_number": FAKE_NUMBER,
                            "voice_url": "https://wrong.example.com/twilio/voice",
                        }
                    ]
                },
            )
        return httpx.Response(404)

    class FakeVoice:
        async def synthesize(self, text: str, role: str) -> tuple[bytes, str]:
            return b"AUDIO", "audio/mpeg"

    real_run_checks = preflight.run_checks

    def fake_run_checks(*, call_ready: bool = False):
        return real_run_checks(
            call_ready=call_ready,
            settings=settings,
            static_index=index,
            http_client=_mock_client(handler),
            voice_factory=FakeVoice,
            import_fn=lambda name: object(),
            clock=iter([0.0, 0.5]).__next__,
        )

    monkeypatch.setattr(preflight, "run_checks", fake_run_checks)
    code_fail = preflight.main(["--call-ready"])
    out_fail = capsys.readouterr().out
    assert code_fail == 1
    assert f"{FAKE_PUBLIC_URL}/twilio/voice" in out_fail
    assert FAKE_TOKEN not in out_fail
    assert FAKE_SID not in out_fail
    assert "****abcd" in out_fail

    def fake_run_checks_ok(*, call_ready: bool = False):
        return [
            preflight.CheckResult("OK", "packages", "ok"),
            preflight.CheckResult("WARN", "voice", "text only"),
        ]

    monkeypatch.setattr(preflight, "run_checks", fake_run_checks_ok)
    code_ok = preflight.main([])
    capsys.readouterr()
    assert code_ok == 0


def test_check_ollama_others_warns_when_another_model_is_loaded() -> None:
    def handler_with(models):
        def handler(req: httpx.Request) -> httpx.Response:
            assert req.url.path == "/api/ps"
            return httpx.Response(200, json={"models": models})
        return handler

    host, model = "http://127.0.0.1:11434", "qwen3.5:4b"
    warn = preflight.check_ollama_others(host, model, client=_mock_client(handler_with([{"name": "other-talk:4b"}, {"name": model}])))
    assert warn.status == "WARN" and "other-talk:4b" in warn.message
    assert preflight.check_ollama_others(host, model, client=_mock_client(handler_with([{"name": model}]))).status == "OK"
    down = preflight.check_ollama_others(host, model, client=_mock_client(lambda req: httpx.Response(404)))
    assert down.status == "OK" and "skipped" in down.message
