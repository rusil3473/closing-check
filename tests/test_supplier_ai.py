"""Tests for OllamaLLM and AISupplier using fakes and MockTransport only."""
from __future__ import annotations

import json
import logging
from typing import Any

import httpx
import pytest

from app.extract import extract
from app.llm import LLMError, OllamaLLM, from_env
from app.model import Ledger, Scenario, TermEntry, Utterance
from app.supplier import Supplier
from app.supplier_ai import AISupplier


class FakeLLM:
    def __init__(self, responses: list[str | Exception]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def chat(
        self,
        messages: list[dict],
        *,
        schema: dict | None = None,
        max_tokens: int = 160,
        temperature: float = 0.6,
        timeout: float = 8.0,
    ) -> str:
        self.calls.append(
            {
                "messages": [dict(m) for m in messages],
                "schema": schema,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "timeout": timeout,
            }
        )
        if not self.responses:
            raise AssertionError("FakeLLM ran out of queued responses")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _intent_reply(intent: str) -> str:
    return json.dumps({"intent": intent})


def _json_reply(say: str, ends_call: bool = False) -> str:
    return json.dumps({"say": say, "ends_call": ends_call})


def _make_scenario() -> Scenario:
    return Scenario(
        product="steel",
        currency="USD",
        list_price=480,
        available_tons=120,
        reduced_price=490,
        floor_price=470,
    )


def _buyer_turn(uid: str, text: str) -> tuple[Utterance, Ledger, Any]:
    u = Utterance(id=uid, speaker="buyer", text=text)
    ex = extract(u)
    ledger = Ledger(requested_tons=150)
    return u, ledger, ex


def test_intent_asks_price_on_colloquial_phrase_gives_150_quote() -> None:
    scenario = _make_scenario()
    llm = FakeLLM(
        [
            _intent_reply("asks_price"),
            "For 150 metric tons, I can do 480 dollars per ton.",
        ]
    )
    ai = AISupplier(scenario, llm)
    u, ledger, ex = _buyer_turn("u1", "Morning! What can you do on 150 tons of TMT bars?")

    reply = ai.respond(u, ex, ledger, [u])
    assert reply == "For 150 metric tons, I can do 480 dollars per ton."
    assert ai.last_source == "ai"
    assert ai.offered_price == 480
    assert len(llm.calls) == 2

    intent_call = llm.calls[0]
    assert intent_call["temperature"] == 0.0
    assert intent_call["max_tokens"] == 40
    assert intent_call["timeout"] == 4.0
    assert intent_call["schema"] is not None

    para_call = llm.calls[1]
    assert para_call["schema"] is None
    assert "SELLER" in para_call["messages"][0]["content"]


def test_intent_error_falls_back_to_keywords() -> None:
    scenario = _make_scenario()
    llm = FakeLLM(
        [
            LLMError("timeout on intent"),
            "Sure, for 150 metric tons I can offer 480 dollars per ton.",
        ]
    )
    ai = AISupplier(scenario, llm)
    u, ledger, ex = _buyer_turn("u1", "We need 150 metric tons. What's your price?")

    reply = ai.respond(u, ex, ledger, [u])
    assert reply == "Sure, for 150 metric tons I can offer 480 dollars per ton."
    assert ai.last_source == "ai"
    assert len(llm.calls) == 2


def test_accepts_intent_restates_terms_on_table() -> None:
    scenario = _make_scenario()
    llm = FakeLLM(
        [
            _intent_reply("accepts"),
            "Confirmed: 120 metric tons at 490 dollars per ton.",
        ]
    )
    ai = AISupplier(scenario, llm)
    ledger = Ledger(
        requested_tons=120,
        available_tons=120,
        quantity=TermEntry(term="quantity", status="proposed", value=120, by="supplier"),
        price=TermEntry(term="price", status="proposed", value=490, currency="USD", by="supplier"),
    )
    u = Utterance(id="u4", speaker="buyer", text="Fine, book it.")
    ex = extract(u)

    reply = ai.respond(u, ex, ledger, [u])
    assert reply == "Confirmed: 120 metric tons at 490 dollars per ton."
    assert ai.last_source == "ai"
    assert len(llm.calls) == 2


def test_paraphrase_keeping_numbers_is_used_and_messages_in_order() -> None:
    scenario = _make_scenario()
    llm = FakeLLM(
        [
            _intent_reply("asks_availability"),
            "Sure, we only have 120 metric tons available right now.",
        ]
    )
    ai = AISupplier(scenario, llm)

    transcript = [
        Utterance(id="u1", speaker="buyer", text="We need 150 metric tons."),
        Utterance(
            id="u2",
            speaker="supplier",
            text="Good morning. What quantity of steel are you looking for?",
        ),
    ]
    u3, ledger, ex = _buyer_turn("u3", "Can you deliver the full 150 metric tons?")
    transcript.append(u3)

    reply = ai.respond(u3, ex, ledger, transcript)
    assert reply == "Sure, we only have 120 metric tons available right now."
    assert ai.last_source == "ai"
    assert ai.last_reject_reason is None
    assert len(llm.calls) == 2

    call = llm.calls[1]
    assert call["schema"] is None
    assert call["max_tokens"] == 90
    assert call["temperature"] == 0.7
    assert call["timeout"] == 6.0

    msgs = call["messages"]
    assert msgs[0]["role"] == "system"
    system_text = msgs[0]["content"]
    assert "Sam, the SELLER" in system_text
    assert "private limits" not in system_text.lower()
    assert "470" not in system_text

    assert msgs[1]["role"] == "user"
    assert msgs[1]["content"] == "Buyer: We need 150 metric tons."
    assert msgs[2]["role"] == "assistant"
    assert "What quantity of steel" in msgs[2]["content"]
    assert msgs[3]["role"] == "user"
    assert msgs[3]["content"] == "Buyer: Can you deliver the full 150 metric tons?"
    assert msgs[4]["role"] == "user"
    assert "Say this next" in msgs[4]["content"]
    assert (
        "Line: I've just checked our warehouse. We only have 120 metric tons available."
        in msgs[4]["content"]
    )


def test_paraphrase_splitting_into_two_sentences_is_accepted() -> None:
    scenario = _make_scenario()
    llm = FakeLLM(
        [
            _intent_reply("gives_quantity"),
            "That's for 150 metric tons. I can offer 480 dollars per ton.",
        ]
    )
    ai = AISupplier(scenario, llm)
    u, ledger, ex = _buyer_turn("u1", "We need 150 metric tons.")

    reply = ai.respond(u, ex, ledger, [u])
    assert reply == "That's for 150 metric tons. I can offer 480 dollars per ton."
    assert ai.last_source == "ai"
    assert ai.last_reject_reason is None
    assert len(llm.calls) == 2


def test_paraphrase_turning_statement_into_question_is_rejected() -> None:
    scenario = _make_scenario()
    llm = FakeLLM(
        [
            _intent_reply("gives_quantity"),
            "That sounds reasonable for 150 metric tons, but is 480 dollars per ton competitive with other mills?",
        ]
    )
    ai = AISupplier(scenario, llm)
    u, ledger, ex = _buyer_turn("u1", "We need 150 metric tons.")

    reply = ai.respond(u, ex, ledger, [u])
    assert reply == "For 150 metric tons, I can offer 480 dollars per ton."
    assert ai.last_source == "fallback"
    assert ai.last_reject_reason is not None
    assert "question" in ai.last_reject_reason
    assert len(llm.calls) == 2


def test_paraphrase_different_number_rejected_and_reason_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    scenario = _make_scenario()
    llm = FakeLLM(
        [
            _intent_reply("gives_quantity"),
            "For 150 metric tons, I can offer 490 dollars per ton.",
        ]
    )
    ai = AISupplier(scenario, llm)
    u, ledger, ex = _buyer_turn("u1", "We need 150 metric tons.")

    with caplog.at_level(logging.INFO, logger="closing_check"):
        reply = ai.respond(u, ex, ledger, [u])

    assert reply == "For 150 metric tons, I can offer 480 dollars per ton."
    assert ai.last_source == "fallback"
    assert ai.last_reject_reason is not None
    assert "480" in ai.last_reject_reason and "490" in ai.last_reject_reason
    assert any(ai.last_reject_reason in rec.message for rec in caplog.records)
    assert len(llm.calls) == 2


def test_first_quote_keeps_150_basis_even_if_model_tries_to_reveal_stock() -> None:
    scenario = _make_scenario()
    llm = FakeLLM(
        [
            _intent_reply("gives_quantity"),
            "I have 120 metric tons in stock at 480 dollars per ton.",
        ]
    )
    ai = AISupplier(scenario, llm)
    u, ledger, ex = _buyer_turn("u1", "We need 150 metric tons.")

    reply = ai.respond(u, ex, ledger, [u])
    assert reply == "For 150 metric tons, I can offer 480 dollars per ton."
    assert ai.last_source == "fallback"
    assert ai.offered_price == 480
    assert ai.said_availability is False
    assert len(llm.calls) == 2


def test_paraphrase_adding_or_dropping_number_falls_back() -> None:
    scenario = _make_scenario()
    llm_add = FakeLLM(
        [
            _intent_reply("gives_quantity"),
            "For 150 metric tons, I can offer 480 dollars per ton, "
            "and we only have 120 metric tons available.",
        ]
    )
    ai_add = AISupplier(scenario, llm_add)
    u, ledger, ex = _buyer_turn("u1", "We need 150 metric tons.")
    assert ai_add.respond(u, ex, ledger, [u]) == "For 150 metric tons, I can offer 480 dollars per ton."
    assert ai_add.last_source == "fallback"
    assert len(llm_add.calls) == 2

    llm_drop = FakeLLM(
        [
            _intent_reply("gives_quantity"),
            "I can offer 480 dollars per ton for that order.",
        ]
    )
    ai_drop = AISupplier(scenario, llm_drop)
    assert ai_drop.respond(u, ex, ledger, [u]) == "For 150 metric tons, I can offer 480 dollars per ton."
    assert ai_drop.last_source == "fallback"
    assert ai_drop.last_reject_reason is not None
    assert "150" in ai_drop.last_reject_reason
    assert len(llm_drop.calls) == 2


def test_free_reply_with_new_quantity_is_rejected_and_retries_no_numbers() -> None:
    scenario = _make_scenario()
    llm = FakeLLM(
        [
            _intent_reply("other_question"),
            _json_reply("Let me check if that rate works for 120 metric tons."),
            _json_reply("Let me check with our dispatch team."),
        ]
    )
    ai = AISupplier(scenario, llm)
    u, ledger, ex = _buyer_turn("u1", "What are your payment terms?")

    reply = ai.respond(u, ex, ledger, [u])
    assert reply == "Let me check with our dispatch team."
    assert ai.last_source == "ai"
    assert ai.last_reject_reason is not None
    assert "120" in ai.last_reject_reason
    assert len(llm.calls) == 3
    assert "NO numbers at all" in llm.calls[2]["messages"][-1]["content"]
    assert "has not already been said" in llm.calls[1]["messages"][0]["content"]


def test_free_mode_falls_back_to_neutral_line_after_retry_fails() -> None:
    scenario = _make_scenario()
    llm = FakeLLM(
        [
            _intent_reply("other_question"),
            _json_reply("I can do 450 dollars per ton."),
            _json_reply("It's about 20 miles away."),
        ]
    )
    ai = AISupplier(scenario, llm)
    u, ledger, ex = _buyer_turn("u1", "Where is your mill located?")

    r = ai.respond(u, ex, ledger, [u])
    assert r in (
        "Let me check on that and come back to you.",
        "Good question. Let me look into it.",
        "Fair enough. What else do you need from us?",
    )
    assert r != "Sorry, could you repeat that?"
    assert ai.last_source == "fallback"
    assert len(llm.calls) == 3


def test_ends_call_only_on_buyer_closing_turn() -> None:
    scenario = _make_scenario()
    llm = FakeLLM(
        [
            _intent_reply("small_talk"),
            _json_reply("Our mill is in Ohio.", ends_call=True),
            _intent_reply("goodbye"),
            "Thanks a lot, goodbye.",
        ]
    )
    ai = AISupplier(scenario, llm)

    u1, ledger, ex1 = _buyer_turn("u1", "Where is your mill located?")
    r1 = ai.respond(u1, ex1, ledger, [u1])
    assert r1 == "Our mill is in Ohio."
    assert ai.done is False

    u2, _, ex2 = _buyer_turn("u2", "Thanks, goodbye.")
    r2 = ai.respond(u2, ex2, ledger, [u1, u2])
    assert r2 == "Thanks a lot, goodbye."
    assert ai.done is True
    assert ai.fallback.done is True

    u3, _, ex3 = _buyer_turn("u3", "Are you still there?")
    assert ai.respond(u3, ex3, ledger, [u1, u2, u3]) is None


def test_state_tracked_and_synced_to_fallback() -> None:
    scenario = _make_scenario()
    llm = FakeLLM(
        [
            _intent_reply("asks_availability"),
            "Sure, we only have 120 metric tons available.",
            _intent_reply("asks_price"),
            "Right, I can offer 120 metric tons at 490 dollars per ton.",
        ]
    )
    fallback = Supplier(scenario)
    ai = AISupplier(scenario, llm, fallback=fallback)

    u1, ledger, ex1 = _buyer_turn("u1", "Do you have 150 metric tons in stock?")
    assert ai.respond(u1, ex1, ledger, [u1]) == "Sure, we only have 120 metric tons available."
    assert ai.said_availability is True
    assert fallback.said_availability is True

    u2, _, ex2 = _buyer_turn("u2", "What's your rate then?")
    assert (
        ai.respond(u2, ex2, ledger, [u1, u2])
        == "Right, I can offer 120 metric tons at 490 dollars per ton."
    )
    assert ai.offered_price == 490
    assert fallback.offered_price == 490


def test_answer_copilot_paraphrase_and_free_mode() -> None:
    scenario = _make_scenario()
    llm = FakeLLM(["For 120 metric tons, our rate is 490 dollars per ton."])
    ai = AISupplier(scenario, llm)
    ledger = Ledger(requested_tons=150, available_tons=120)
    transcript = [
        Utterance(id="u1", speaker="buyer", text="We need 150 metric tons."),
        Utterance(id="u2", speaker="supplier", text="We only have 120 metric tons available."),
    ]
    question = "What rate applies to the 120 available?"

    reply = ai.answer_copilot("price_basis_changed", question, ledger, transcript)
    assert reply == "For 120 metric tons, our rate is 490 dollars per ton."
    assert ai.last_source == "ai"
    assert ai.offered_price == 490
    assert ai.said_availability is True
    assert len(llm.calls) == 1

    llm_free = FakeLLM([_json_reply("Yes, I'm fine with that condition.")])
    ai_free = AISupplier(scenario, llm_free)
    r_free = ai_free.answer_copilot(
        "condition_open", "Is the advance payment agreed?", ledger, transcript
    )
    assert r_free == "Yes, I'm fine with that condition."
    assert ai_free.last_source == "ai"
    assert len(llm_free.calls) == 1

    llm_bad = FakeLLM(
        [
            _json_reply("I can do 400 dollars per ton."),
            _json_reply("That still costs 400 dollars."),
        ]
    )
    ai_bad = AISupplier(scenario, llm_bad)
    assert (
        ai_bad.answer_copilot(
            "condition_open", "Is the advance payment agreed?", ledger, transcript
        )
        is None
    )
    assert ai_bad.last_source == "fallback"
    assert len(llm_bad.calls) == 2


def test_ollama_default_host_and_chat_body_and_errors() -> None:
    default_ollama = OllamaLLM()
    assert default_ollama.host == "http://127.0.0.1:11434"

    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append({"url": str(request.url), "body": body})
        return httpx.Response(200, json={"message": {"content": "  hello  "}})

    ollama = OllamaLLM(
        host="http://ollama.test:11434/",
        model="qwen3.5:4b",
        transport=httpx.MockTransport(handler),
    )

    out_plain = ollama.chat([{"role": "user", "content": "hi"}])
    assert out_plain == "hello"
    assert captured[0]["url"] == "http://ollama.test:11434/api/chat"
    assert captured[0]["body"]["think"] is False
    assert captured[0]["body"]["stream"] is False
    assert "format" not in captured[0]["body"]

    schema = {"type": "object", "properties": {"say": {"type": "string"}}}
    out_schema = ollama.chat([{"role": "user", "content": "hi"}], schema=schema, max_tokens=64)
    assert out_schema == "hello"
    assert captured[1]["body"]["format"] == schema
    assert captured[1]["body"]["options"]["num_predict"] == 64

    err_500 = OllamaLLM(
        transport=httpx.MockTransport(lambda req: httpx.Response(500, text="boom"))
    )
    with pytest.raises(LLMError):
        err_500.chat([{"role": "user", "content": "hi"}])

    def timeout_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=req)

    err_timeout = OllamaLLM(transport=httpx.MockTransport(timeout_handler))
    with pytest.raises(LLMError):
        err_timeout.chat([{"role": "user", "content": "hi"}], timeout=0.1)


def test_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "none")
    assert from_env() is None

    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    default_llm = from_env()
    assert isinstance(default_llm, OllamaLLM)
    assert default_llm.host == "http://127.0.0.1:11434"

    monkeypatch.setenv("OLLAMA_MODEL", "qwen3.5:test")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11435")
    llm = from_env()
    assert isinstance(llm, OllamaLLM)
    assert llm.model == "qwen3.5:test"
    assert llm.host == "http://127.0.0.1:11435"


def test_paraphrase_that_sounds_like_the_buyer_is_rejected() -> None:
    llm = FakeLLM(
        [
            _intent_reply("gives_quantity"),
            "That sounds great for 150 metric tons at 480 dollars per ton.",
        ]
    )
    ai = AISupplier(_make_scenario(), llm)
    u, ledger, ex = _buyer_turn("u1", "We need 150 metric tons.")

    reply = ai.respond(u, ex, ledger, [u])
    assert reply == "For 150 metric tons, I can offer 480 dollars per ton."
    assert ai.last_source == "fallback"
    assert "sounds like the buyer" in (ai.last_reject_reason or "")
