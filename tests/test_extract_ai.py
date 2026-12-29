"""Tests for app/extract_ai.py using a fake LLM."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from app.extract import extract
from app.extract_ai import extract_ai, needs_ai
from app.model import Extraction, Utterance


class FakeLLM:
    """Queued fake LLM implementing the chat(...) protocol."""

    def __init__(self, responses: Optional[List[Any]] = None) -> None:
        self._responses = list(responses or [])
        self.calls: List[Dict[str, Any]] = []

    def chat(
        self,
        messages: List[Dict[str, Any]],
        *,
        schema: Optional[Dict[str, Any]] = None,
        max_tokens: int = 160,
        temperature: float = 0.6,
        timeout: float = 8.0,
    ) -> str:
        self.calls.append(
            {
                "messages": messages,
                "schema": schema,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "timeout": timeout,
            }
        )
        if not self._responses:
            raise AssertionError("Unexpected LLM call with empty queue")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _ev(**overrides: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "act": "offer",
        "quantity_tons": None,
        "price_amount": None,
        "currency": None,
        "price_per": None,
        "price_basis_tons": None,
        "tentative": False,
        "condition": None,
        "quote": "",
    }
    base.update(overrides)
    return base


def _reply(*events: Dict[str, Any]) -> str:
    return json.dumps({"events": list(events)})


def test_needs_ai_false_cases() -> None:
    u_close = Utterance(id="u1", speaker="buyer", text="Okay, thanks. I think that's everything.")
    assert needs_ai(u_close, extract(u_close)) is False

    u_yes = Utterance(id="u2", speaker="buyer", text="Yes.")
    assert needs_ai(u_yes, extract(u_yes)) is False

    u_copilot = Utterance(
        id="u3",
        speaker="copilot",
        text="Before you hang up, you agreed to 120 tons at 490?",
    )
    assert needs_ai(u_copilot, extract(u_copilot)) is False


def test_needs_ai_true_cases() -> None:
    u_shorthand = Utterance(
        id="u1",
        speaker="buyer",
        text="Alright, put me down for 120 then, at that 490.",
    )
    assert needs_ai(u_shorthand, extract(u_shorthand)) is True

    u_uncertain = Utterance(id="u2", speaker="buyer", text="Let's go with 470 then.")
    r_uncertain = extract(u_uncertain)
    assert r_uncertain.uncertain
    assert needs_ai(u_uncertain, r_uncertain) is True

    u_supplier = Utterance(id="u3", speaker="supplier", text="I can only do 490 for that volume.")
    assert needs_ai(u_supplier, extract(u_supplier)) is True


def test_no_model_call_when_needs_ai_false() -> None:
    u = Utterance(id="u1", speaker="buyer", text="Okay, thanks. I think that's everything.")
    rule = extract(u)
    llm = FakeLLM()
    res = extract_ai(u, rule, llm, [])
    assert res is rule
    assert llm.calls == []


def test_accept_with_context_currency_clears_uncertain() -> None:
    ctx = [
        Utterance(
            id="u1",
            speaker="supplier",
            text="I can offer 120 metric tons at 490 dollars per ton.",
        )
    ]
    u = Utterance(
        id="u2",
        speaker="buyer",
        text="Alright, put me down for a hundred and twenty then, at that four ninety.",
    )
    rule = extract(u)
    assert rule.uncertain

    llm = FakeLLM(
        [
            _reply(
                _ev(
                    act="accept",
                    quantity_tons=120,
                    price_amount=490,
                    currency="USD",
                    price_per="ton",
                    quote="put me down for a hundred and twenty then, at that four ninety",
                )
            )
        ]
    )
    res = extract_ai(u, rule, llm, ctx)

    assert len(llm.calls) == 1
    assert llm.calls[0]["temperature"] == 0
    assert llm.calls[0]["max_tokens"] == 300
    assert llm.calls[0]["timeout"] == 6
    assert llm.calls[0]["schema"] is not None

    assert len(res.events) == 1
    ev = res.events[0]
    assert ev.act == "accept"
    assert ev.speaker == "buyer"
    assert ev.utterance_id == "u2"
    assert ev.quantity is not None and ev.quantity.tons == 120
    assert ev.price is not None and ev.price.amount == 490 and ev.price.currency == "USD"
    assert res.uncertain == []


def test_accept_with_empty_context_dropped_when_no_currency() -> None:
    u = Utterance(
        id="u2",
        speaker="buyer",
        text="Alright, put me down for a hundred and twenty then, at that four ninety.",
    )
    rule = extract(u)
    llm = FakeLLM(
        [
            _reply(
                _ev(
                    act="accept",
                    quantity_tons=120,
                    price_amount=490,
                    currency="USD",
                    price_per="ton",
                    quote="put me down for a hundred and twenty then, at that four ninety",
                )
            )
        ]
    )
    res = extract_ai(u, rule, llm, [])
    assert len(llm.calls) == 1
    assert res is rule


def test_hallucinated_number_dropped() -> None:
    ctx = [Utterance(id="u1", speaker="supplier", text="Our quote is $480 per ton.")]
    u = Utterance(id="u2", speaker="supplier", text="I can only do 490 for that volume.")
    rule = extract(u)
    llm = FakeLLM(
        [
            _reply(
                _ev(
                    act="offer",
                    price_amount=480,
                    currency="USD",
                    price_per="ton",
                    quote="I can only do 490 for that volume",
                )
            )
        ]
    )
    res = extract_ai(u, rule, llm, ctx)
    assert len(llm.calls) == 1
    assert res is rule


def test_quote_not_in_text_dropped() -> None:
    ctx = [Utterance(id="u0", speaker="supplier", text="Our quote is $490 per ton.")]
    u = Utterance(id="u1", speaker="supplier", text="I can only do 490 for that volume.")
    rule = extract(u)
    llm = FakeLLM(
        [
            _reply(
                _ev(
                    act="offer",
                    price_amount=490,
                    currency="USD",
                    price_per="ton",
                    quote="totally different words 490",
                )
            )
        ]
    )
    res = extract_ai(u, rule, llm, ctx)
    assert len(llm.calls) == 1
    assert res is rule


def test_bare_accept_plain_ack_dropped_book_it_kept() -> None:
    u = Utterance(id="u1", speaker="buyer", text="Okay, book it at 490.")
    rule = extract(u)

    llm_plain = FakeLLM([_reply(_ev(act="accept", quote="okay"))])
    assert extract_ai(u, rule, llm_plain, []) is rule
    assert len(llm_plain.calls) == 1

    llm_book = FakeLLM([_reply(_ev(act="accept", quote="book it"))])
    res = extract_ai(u, rule, llm_book, [])
    assert len(llm_book.calls) == 1
    assert len(res.events) == 1
    assert res.events[0].act == "accept"
    assert res.events[0].evidence == "book it"


def test_accept_with_question_mark_dropped() -> None:
    u = Utterance(id="u1", speaker="buyer", text="Can we book it at 490?")
    rule = extract(u)
    llm = FakeLLM([_reply(_ev(act="accept", quote="book it at 490?"))])
    assert extract_ai(u, rule, llm, []) is rule
    assert len(llm.calls) == 1


def test_negated_accept_dropped() -> None:
    u = Utterance(id="u1", speaker="buyer", text="I can't book it at 490.")
    rule = extract(u)
    llm = FakeLLM([_reply(_ev(act="accept", quote="I can't book it"))])
    assert extract_ai(u, rule, llm, []) is rule
    assert len(llm.calls) == 1

    u_not = Utterance(id="u2", speaker="buyer", text="I am not agreeing to 490.")
    rule_not = extract(u_not)
    llm_not = FakeLLM([_reply(_ev(act="accept", quote="not agreeing"))])
    assert extract_ai(u_not, rule_not, llm_not, []) is rule_not
    assert len(llm_not.calls) == 1


def test_available_from_buyer_dropped() -> None:
    u = Utterance(id="u1", speaker="buyer", text="Sure, we have 120 tons ready here.")
    rule = extract(u)
    llm = FakeLLM(
        [
            _reply(
                _ev(
                    act="available",
                    quantity_tons=120,
                    quote="We have 120 tons",
                )
            )
        ]
    )
    assert extract_ai(u, rule, llm, []) is rule
    assert len(llm.calls) == 1


def test_kg_price_converted_to_per_ton() -> None:
    u = Utterance(id="u1", speaker="supplier", text="We can do 48 rupees a kilo.")
    # Simulate an empty rule extraction so extract_ai invokes the model for the kg conversion path.
    rule = Extraction(utterance_id=u.id)
    llm = FakeLLM(
        [
            _reply(
                _ev(
                    act="offer",
                    price_amount=48,
                    currency="INR",
                    price_per="kg",
                    quote="48 rupees a kilo",
                )
            )
        ]
    )
    res = extract_ai(u, rule, llm, [])
    assert len(llm.calls) == 1
    assert len(res.events) == 1
    price = res.events[0].price
    assert price is not None
    assert price.amount == 48000
    assert price.currency == "INR"


def test_model_raises_returns_rule() -> None:
    u = Utterance(id="u1", speaker="supplier", text="I can only do 490 for that volume.")
    rule = extract(u)
    llm = FakeLLM([RuntimeError("connection refused")])
    assert extract_ai(u, rule, llm, []) is rule
    assert len(llm.calls) == 1


def test_bad_json_returns_rule() -> None:
    u = Utterance(id="u1", speaker="supplier", text="I can only do 490 for that volume.")
    rule = extract(u)
    llm = FakeLLM(["{not valid json"])
    assert extract_ai(u, rule, llm, []) is rule
    assert len(llm.calls) == 1


def test_merge_keeps_rule_reject_omitted_by_ai() -> None:
    ctx = [Utterance(id="u0", speaker="supplier", text="Our quote is $470 per ton.")]
    u = Utterance(
        id="u1",
        speaker="buyer",
        text="No, that's too high. I can do 470 for that volume.",
    )
    rule = extract(u)
    assert any(ev.act == "reject" for ev in rule.events)

    llm = FakeLLM(
        [
            _reply(
                _ev(
                    act="offer",
                    price_amount=470,
                    currency="USD",
                    price_per="ton",
                    quote="I can do 470 for that volume",
                )
            )
        ]
    )
    res = extract_ai(u, rule, llm, ctx)
    assert len(llm.calls) == 1
    acts = [ev.act for ev in res.events]
    assert "offer" in acts
    assert "reject" in acts
    assert any(ev.act == "offer" and ev.evidence == "I can do 470 for that volume" for ev in res.events)


def test_needs_ai_accept_phrases_without_number() -> None:
    u_put = Utterance(id="u1", speaker="buyer", text="Fine, put me down for that then.")
    assert needs_ai(u_put, extract(u_put)) is True

    u_works = Utterance(id="u2", speaker="buyer", text="Great, that works. Talk soon!")
    assert needs_ai(u_works, extract(u_works)) is True

    u_ok = Utterance(id="u3", speaker="buyer", text="Okay, thanks.")
    assert needs_ai(u_ok, extract(u_ok)) is False

    u_plain = Utterance(id="u4", speaker="buyer", text="Okay, yes, sure, fine, thanks, sounds good, great.")
    assert needs_ai(u_plain, extract(u_plain)) is False

    u_q = Utterance(id="u5", speaker="buyer", text="Should we go ahead?")
    assert needs_ai(u_q, extract(u_q)) is False

    # Already has a rule accept event -> no AI needed without numbers/uncertainty.
    u_deal = Utterance(id="u6", speaker="buyer", text="Deal.")
    r_deal = extract(u_deal)
    assert any(ev.act == "accept" for ev in r_deal.events)
    assert needs_ai(u_deal, r_deal) is False


def test_bare_accept_phrase_put_me_down_survives() -> None:
    u = Utterance(id="u1", speaker="buyer", text="Fine, put me down for that then.")
    rule = extract(u)
    llm = FakeLLM([_reply(_ev(act="accept", quote="put me down for that"))])
    res = extract_ai(u, rule, llm, [])
    assert len(llm.calls) == 1
    assert len(res.events) == 1
    ev = res.events[0]
    assert ev.act == "accept"
    assert ev.quantity is None
    assert ev.price is None
    assert ev.evidence == "put me down for that"
