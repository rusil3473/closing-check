import httpx

from app.llm import LLMError, OllamaLLM


def test_outage_fails_fast_then_recovers():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(500)
        return httpx.Response(200, json={"message": {"content": "hello"}})

    now = [100.0]
    llm = OllamaLLM(transport=httpx.MockTransport(handler))
    llm._clock = lambda: now[0]
    for _ in range(2):
        try:
            llm.chat([{"role": "user", "content": "hi"}])
            raise AssertionError("expected LLMError")
        except LLMError:
            pass
    assert len(calls) == 1          # the second call never reached the server
    now[0] += 61
    assert llm.chat([{"role": "user", "content": "hi"}]) == "hello"
    assert len(calls) == 2
