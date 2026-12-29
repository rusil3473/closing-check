import httpx

from check_voice_agent import check


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_good_agent_passes_and_gets_both_roles(tmp_path):
    seen = []

    def handler(req):
        import json
        seen.append(json.loads(req.content))
        return httpx.Response(200, content=b"ID3fake", headers={"content-type": "audio/mpeg"})

    ok, lines = check("http://voice.test/speak", save=str(tmp_path / "s"), client=_client(handler))
    assert ok, lines
    assert [b["role"] for b in seen] == ["copilot", "supplier"] and all(b["text"] for b in seen)
    assert (tmp_path / "s-copilot.mp3").read_bytes() == b"ID3fake"


def test_bad_replies_fail_with_reason():
    cases = [
        (lambda req: httpx.Response(500), "HTTP 500"),
        (lambda req: httpx.Response(200, content=b"", headers={"content-type": "audio/mpeg"}), "empty body"),
        (lambda req: httpx.Response(200, content=b"{}", headers={"content-type": "application/json"}), "not one the browser can play"),
    ]
    for handler, reason in cases:
        ok, lines = check("http://voice.test/speak", client=_client(handler))
        assert not ok and reason in lines[0], lines


def test_unreachable_agent_fails():
    def handler(req):
        raise httpx.ConnectError("refused")
    ok, lines = check("http://voice.test/speak", client=_client(handler))
    assert not ok and "request failed" in lines[0]
