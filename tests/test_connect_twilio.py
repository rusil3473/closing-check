import os

import httpx

from app.settings import Settings, load_env_file
from connect_twilio import connect, normalise_number

SID, TOKEN = "AC" + "1" * 32, "tok-secret-value"
NUMBER_SID = "PN" + "2" * 32


def _settings(**kw):
    base = dict(twilio_account_sid=SID, twilio_auth_token=TOKEN, twilio_number="+1 (555) 010-0000",
                public_url="https://cc.example.com/")
    base.update(kw)
    return Settings(**base)


def _client(voice_url="https://old.example.com/twilio/voice", method="POST", list_status=200, numbers=True):
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.method == "GET":
            assert req.url.params["PhoneNumber"] == "+15550100000"
            body = {"incoming_phone_numbers": [{"sid": NUMBER_SID, "voice_url": voice_url, "voice_method": method}] if numbers else []}
            return httpx.Response(list_status, json=body)
        return httpx.Response(200, json={"sid": NUMBER_SID})

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_dry_run_changes_nothing():
    client, seen = _client()
    ok, lines = connect(_settings(), apply=False, client=client)
    assert ok and any("DRY RUN" in l for l in lines)
    assert [r.method for r in seen] == ["GET"]


def test_apply_sets_voice_and_status_webhooks():
    client, seen = _client()
    ok, lines = connect(_settings(), apply=True, client=client)
    assert ok and "connected" in lines[-1]
    post = seen[-1]
    assert post.method == "POST" and post.url.path.endswith(f"/IncomingPhoneNumbers/{NUMBER_SID}.json")
    body = dict(httpx.QueryParams(post.content.decode()))
    assert body == {"VoiceUrl": "https://cc.example.com/twilio/voice", "VoiceMethod": "POST",
                    "StatusCallback": "https://cc.example.com/twilio/status", "StatusCallbackMethod": "POST"}


def test_already_connected_is_left_alone():
    client, seen = _client(voice_url="https://cc.example.com/twilio/voice")
    ok, lines = connect(_settings(), apply=True, client=client)
    assert ok and "already connected" in lines[-1] and [r.method for r in seen] == ["GET"]


def test_failures_never_print_secrets():
    for kw, client_kw, expect in [
        ({"public_url": ""}, {}, "missing: PUBLIC_URL"),
        ({"public_url": "http://cc.example.com"}, {}, "https://"),
        ({}, {"list_status": 401}, "rejected"),
        ({}, {"numbers": False}, "not a number"),
    ]:
        client, _ = _client(**client_kw)
        ok, lines = connect(_settings(**kw), apply=True, client=client)
        text = "\n".join(lines)
        assert not ok and expect in text, text
        assert TOKEN not in text and SID not in text


def test_normalise_number():
    assert normalise_number(" +1 (555) 010-0000 ") == "+15550100000"
    assert normalise_number("") == ""


def test_load_env_file(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text('# comment\nCC_TEST_A=one   # note\nexport CC_TEST_B="two words"\nCC_TEST_C=\nCC_TEST_KEEP=file\nnot a line\n', encoding="utf-8")
    for k in ("CC_TEST_A", "CC_TEST_B", "CC_TEST_C"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CC_TEST_KEEP", "env")
    assert load_env_file(f) == ["CC_TEST_A", "CC_TEST_B"]
    assert os.environ["CC_TEST_A"] == "one" and os.environ["CC_TEST_B"] == "two words"
    assert os.environ["CC_TEST_KEEP"] == "env" and "CC_TEST_C" not in os.environ
    for k in ("CC_TEST_A", "CC_TEST_B"):
        monkeypatch.delenv(k)
    assert load_env_file(tmp_path / "missing.env") == []
