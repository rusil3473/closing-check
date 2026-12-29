"""Tests for app.supplier."""
from __future__ import annotations

from app.model import (
    Extraction,
    Ledger,
    Price,
    Quantity,
    Scenario,
    TermEntry,
    TermEvent,
    Utterance,
)
from app.supplier import Supplier, soundboard_lines


def _utt(uid: str, text: str, speaker: str = "buyer", at: float = 0.0) -> Utterance:
    return Utterance(id=uid, speaker=speaker, text=text, at=at)


def _ev(
    uid: str,
    act: str,
    speaker: str = "buyer",
    tons: float | None = None,
    price: float | None = None,
    currency: str = "USD",
    evidence: str = "",
) -> TermEvent:
    return TermEvent(
        utterance_id=uid,
        speaker=speaker,
        act=act,
        quantity=Quantity(tons=tons, said=f"{tons} metric tons") if tons is not None else None,
        price=Price(amount=price, currency=currency, said=f"{price} per ton") if price is not None else None,
        evidence=evidence,
    )


def test_full_demo_flow():
    s = Supplier(Scenario())

    # 1. Opening
    assert s.opening() == "Good morning. What quantity of steel are you looking for?"
    assert s.done is False
    assert s.offered_price is None
    assert s.said_availability is False

    # 2. Request 150 MT and ask price
    u2 = _utt("u2", "We need 150 metric tons. What's your best rate?")
    ex2 = Extraction(
        utterance_id="u2",
        events=[
            _ev("u2", "request", tons=150, evidence="We need 150 metric tons."),
            _ev("u2", "ask_price", evidence="What's your best rate?"),
        ],
    )
    l2 = Ledger(
        version=1,
        requested_tons=150,
        quantity=TermEntry(term="quantity", status="proposed", value=150, by="buyer"),
    )
    assert s.respond(u2, ex2, l2) == "For 150 metric tons, I can offer 480 dollars per ton."
    assert s.offered_price == 480

    # 3. Ask availability
    u4 = _utt("u4", "Can you deliver the full quantity?")
    ex4 = Extraction(
        utterance_id="u4",
        events=[_ev("u4", "ask_availability", evidence="Can you deliver the full quantity?")],
    )
    l4 = Ledger(
        version=2,
        requested_tons=150,
        quantity=TermEntry(term="quantity", status="proposed", value=150, by="buyer"),
        price=TermEntry(term="price", status="proposed", value=480, currency="USD", by="supplier", basis_tons=150),
    )
    assert (
        s.respond(u4, ex4, l4)
        == "I've just checked our warehouse. We only have 120 metric tons available."
    )
    assert s.said_availability is True

    # 4. Copilot answer after price_basis_changed
    l5 = Ledger(
        version=3,
        requested_tons=150,
        available_tons=120,
        quantity=TermEntry(term="quantity", status="stale", value=150, by="buyer"),
        price=TermEntry(term="price", status="stale", value=480, currency="USD", by="supplier", basis_tons=150),
    )
    assert s.answer_copilot("price_basis_changed", l5) == "I can offer 120 metric tons at 490 dollars per ton."
    assert s.offered_price == 490

    # 5. Buyer accepts both
    u6 = _utt("u6", "I accept 120 metric tons at 490 dollars per ton.")
    ex6 = Extraction(
        utterance_id="u6",
        events=[_ev("u6", "accept", tons=120, price=490, evidence=u6.text)],
    )
    l6 = Ledger(
        version=5,
        requested_tons=150,
        available_tons=120,
        quantity=TermEntry(term="quantity", status="agreed", value=120, by="supplier", accepted_by=["buyer"]),
        price=TermEntry(term="price", status="agreed", value=490, currency="USD", by="supplier", basis_tons=120, accepted_by=["buyer"]),
    )
    assert s.respond(u6, ex6, l6) == "Confirmed. Thank you."

    # 6. Goodbye and subsequent turn ignored
    u7 = _utt("u7", "Thanks. Goodbye.")
    ex7 = Extraction(utterance_id="u7")
    assert s.respond(u7, ex7, l6) == "Thank you. Goodbye."
    assert s.done is True
    assert s.respond(_utt("u8", "Wait one more thing"), Extraction(utterance_id="u8"), l6) is None


def test_counter_offers():
    s = Supplier(Scenario())
    l = Ledger(requested_tons=150, quantity=TermEntry(term="quantity", status="proposed", value=150, by="buyer"))

    u_low = _utt("u2", "Can you do 460 dollars per ton?")
    ex_low = Extraction(utterance_id="u2", events=[_ev("u2", "offer", price=460)])
    assert s.respond(u_low, ex_low, l) == "The best I can do is 470 dollars per ton."
    assert s.offered_price == 470

    u_ok = _utt("u3", "How about 475 dollars per ton?")
    ex_ok = Extraction(utterance_id="u3", events=[_ev("u3", "offer", price=475)])
    assert s.respond(u_ok, ex_ok, l) == "Agreed. 475 dollars per ton for 150 metric tons."
    assert s.offered_price == 475

    # Counter offer when live_tons is None
    u_none = _utt("u4", "How about 470 dollars per ton?")
    ex_none = Extraction(utterance_id="u4", events=[_ev("u4", "offer", price=470)])
    assert s.respond(u_none, ex_none, Ledger()) == "Agreed. 470 dollars per ton."


def test_unlimited_availability_and_missing_quantity():
    s = Supplier(Scenario(available_tons=None))
    u = _utt("u1", "Can you deliver the full quantity?")
    ex = Extraction(utterance_id="u1", events=[_ev("u1", "ask_availability")])

    # Need not known yet
    assert s.respond(u, ex, Ledger()) == "How many tons do you need?"

    # Full quantity available
    assert (
        s.respond(u, ex, Ledger(requested_tons=150))
        == "Yes, we can deliver the full 150 metric tons."
    )
    assert s.said_availability is False

    # Asking price with no quantity
    u_rate = _utt("u2", "What is your rate?")
    assert s.respond(u_rate, Extraction(utterance_id="u2"), Ledger()) == "What quantity are you looking for?"

    # Asking rate again after quoting repeats offered_price
    u_req = _utt("u3", "We need 150 metric tons, what's the price?")
    assert (
        s.respond(u_req, Extraction(utterance_id="u3"), Ledger(requested_tons=150))
        == "For 150 metric tons, I can offer 480 dollars per ton."
    )
    assert (
        s.respond(u_rate, Extraction(utterance_id="u4"), Ledger(requested_tons=150))
        == "Our rate is 480 dollars per ton."
    )


def test_inr_scenario_formats_plain_digits():
    sc = Scenario(currency="INR", list_price=48000, reduced_price=49500.5, floor_price=47000, available_tons=100)
    s = Supplier(sc)
    l = Ledger(requested_tons=150)

    u1 = _utt("u1", "We need 150 metric tons. What's the rate?")
    ex1 = Extraction(utterance_id="u1", events=[_ev("u1", "ask_price")])
    assert s.respond(u1, ex1, l) == "For 150 metric tons, I can offer 48000 rupees per ton."

    u2 = _utt("u2", "Do you have 150 tons?")
    ex2 = Extraction(utterance_id="u2", events=[_ev("u2", "ask_availability")])
    assert (
        s.respond(u2, ex2, l)
        == "I've just checked our warehouse. We only have 100 metric tons available."
    )

    u3 = _utt("u3", "What is your price now?")
    assert (
        s.respond(u3, Extraction(utterance_id="u3"), l)
        == "I can offer 100 metric tons at 49500.5 rupees per ton."
    )


def test_non_buyer_fallback_goodbye_and_copilot():
    s = Supplier(Scenario())
    l_short = Ledger(requested_tons=150)

    # Non-buyer utterance ignored
    assert s.respond(_utt("u1", "Hello", speaker="supplier"), Extraction(utterance_id="u1"), l_short) is None
    assert s.respond(_utt("u2", "Check price", speaker="copilot"), Extraction(utterance_id="u2"), l_short) is None

    # Fallback
    assert s.respond(_utt("u3", "Hmm"), Extraction(utterance_id="u3"), l_short) == "Sorry, could you repeat that?"

    # answer_copilot branches
    assert s.answer_copilot("price_not_agreed", l_short) is None
    assert s.answer_copilot("condition_open", l_short) is None
    assert s.answer_copilot("quantity_not_agreed", Ledger(requested_tons=100)) is None
    assert s.answer_copilot("quantity_not_agreed", l_short) == "I can offer 120 metric tons at 490 dollars per ton."
    assert s.answer_copilot("price_not_agreed", l_short) == "Our rate is 490 dollars per ton."

    # Alternate goodbye phrase
    assert s.respond(_utt("u4", "Great, talk soon."), Extraction(utterance_id="u4"), l_short) == "Thank you. Goodbye."
    assert s.done is True


def test_soundboard_lines():
    default_lines = soundboard_lines(Scenario())
    assert [row["id"] for row in default_lines] == [
        "open", "quote", "stock", "reduced", "floor", "expiry", "advance", "confirm", "bye",
    ]
    by_id = {row["id"]: row for row in default_lines}
    assert by_id["open"]["text"] == "Good morning. What quantity of steel are you looking for?"
    assert by_id["quote"]["text"] == "For 150 metric tons, I can offer 480 dollars per ton."
    assert by_id["stock"]["text"] == "I've just checked our warehouse. We only have 120 metric tons available."
    assert by_id["reduced"]["text"] == "I can offer 120 metric tons at 490 dollars per ton."
    assert by_id["floor"]["text"] == "The best I can do is 470 dollars per ton."
    assert by_id["expiry"]["text"] == "That rate is only valid until Friday."
    assert by_id["advance"]["text"] == "Only with 50% advance payment."
    assert by_id["confirm"]["text"] == "Confirmed. Thank you."
    assert by_id["bye"]["text"] == "Thank you. Goodbye."
    for row in default_lines:
        assert set(row.keys()) == {"id", "label", "text"}
        assert 1 <= len(row["label"].split()) <= 3

    unlimited_lines = soundboard_lines(Scenario(available_tons=None))
    assert [row["id"] for row in unlimited_lines] == [
        "open", "quote", "floor", "expiry", "advance", "confirm", "bye",
    ]


def test_over_stock_accept_and_request():
    sc = Scenario(available_tons=100, list_price=480, reduced_price=490, floor_price=470)
    s = Supplier(sc)
    u = _utt("u1", "Okay great, I accept 150 metric tons at 455 dollars per ton.")
    ex = Extraction(
        utterance_id="u1",
        events=[_ev("u1", "accept", tons=150, price=455, evidence=u.text)],
    )
    l = Ledger(requested_tons=150)
    assert (
        s.respond(u, ex, l)
        == "I'm sorry, we only have 100 metric tons available. "
        "For 100 metric tons, I can do 490 dollars per ton."
    )
    assert s.said_availability is True
    assert s.offered_price == 490

    # After an initial quote has been given, a later over-stock request reveals stock
    s2 = Supplier(sc)
    s2.offered_price = 480
    u_req = _utt("u2", "Actually we need 150 metric tons.")
    ex_req = Extraction(
        utterance_id="u2",
        events=[_ev("u2", "request", tons=150, evidence=u_req.text)],
    )
    assert (
        s2.respond(u_req, ex_req, l)
        == "I'm sorry, we only have 100 metric tons available. "
        "For 100 metric tons, I can do 490 dollars per ton."
    )
    assert s2.said_availability is True
    assert s2.offered_price == 490


def test_price_push_without_number():
    s = Supplier(Scenario(list_price=480, floor_price=470))
    l = Ledger(requested_tons=100)
    u = _utt("u1", "Hmm, that's a bit steep. Can you sharpen your pencil?")
    ex = Extraction(utterance_id="u1")

    assert s.respond(u, ex, l) == "What quantity are you looking for?"

    s.offered_price = 480
    assert s.respond(u, ex, l) == "The best I can do is 470 dollars per ton."
    assert s.offered_price == 470

    assert s.respond(u, ex, l) == "That's already our best rate, 470 dollars per ton."


def test_delivery_question():
    u = _utt("u1", "Alright, and you can ship all of it by the end of the month?")
    ex = Extraction(utterance_id="u1")

    # Within stock
    s_ok = Supplier(Scenario(available_tons=120))
    assert (
        s_ok.respond(u, ex, Ledger(requested_tons=100))
        == "Yes, we can deliver the full 100 metric tons within 3 weeks of the order."
    )
    assert s_ok.said_availability is False

    # Short of stock
    s_short = Supplier(Scenario(available_tons=120))
    assert (
        s_short.respond(u, ex, Ledger(requested_tons=150))
        == "I've just checked our warehouse. We only have 120 metric tons available."
    )
    assert s_short.said_availability is True

    # Unknown quantity
    s_none = Supplier(Scenario(available_tons=120))
    assert s_none.respond(u, ex, Ledger()) == "How many tons do you need?"


def test_intent_routing_and_keyword_fallback():
    sc = Scenario(available_tons=120, list_price=480, reduced_price=490, floor_price=470)

    # asks_price without keyword
    s = Supplier(sc)
    u = _utt("u1", "Morning! What can you do on 150 tons of TMT bars?")
    ex = Extraction(utterance_id="u1", events=[_ev("u1", "request", tons=150, evidence=u.text)])
    l = Ledger(requested_tons=150)
    assert s.respond(u, ex, l, intent="asks_price") == "For 150 metric tons, I can offer 480 dollars per ton."

    # accepts with values on the table
    l_table = Ledger(
        requested_tons=120,
        available_tons=120,
        quantity=TermEntry(term="quantity", status="proposed", value=120, by="supplier"),
        price=TermEntry(term="price", status="proposed", value=490, currency="USD", by="supplier"),
    )
    assert (
        s.respond(_utt("u2", "Deal, book it."), Extraction(utterance_id="u2"), l_table, intent="accepts")
        == "Confirmed: 120 metric tons at 490 dollars per ton."
    )

    # rejects steps down to floor
    s.offered_price = 480
    assert (
        s.respond(_utt("u3", "No thanks."), Extraction(utterance_id="u3"), l_table, intent="rejects")
        == "The best I can do is 470 dollars per ton."
    )

    # counter_offer with no extracted price
    assert (
        s.respond(_utt("u4", "How about a bit less?"), Extraction(utterance_id="u4"), l_table, intent="counter_offer")
        == "What rate did you have in mind, per ton?"
    )

    # other_question / small_talk -> catch-all
    assert (
        s.respond(_utt("u5", "How's the weather?"), Extraction(utterance_id="u5"), l_table, intent="small_talk")
        == "Sorry, could you repeat that?"
    )

    # intent=None falls back to keywords
    s_kw = Supplier(sc)
    assert (
        s_kw.respond(_utt("u6", "What's your price?"), Extraction(utterance_id="u6"), l, intent=None)
        == "For 150 metric tons, I can offer 480 dollars per ton."
    )


def test_need_falls_back_to_quantity_on_table_and_copilot_answer_restates_terms():
    from app.model import Ledger, Scenario, TermEntry, Utterance, Extraction, TermEvent
    from app.supplier import Supplier
    sup = Supplier(Scenario())
    led = Ledger(quantity=TermEntry(term="quantity", status="proposed", value=150, by="supplier"),
                 price=TermEntry(term="price", status="proposed", value=480, currency="USD", by="supplier", basis_tons=150))
    sup.offered_price = 480
    u = Utterance(id="u5", speaker="buyer", text="Can you ship all of it this month?")
    ex = Extraction(utterance_id="u5", events=[TermEvent(utterance_id="u5", speaker="buyer", act="ask_availability", evidence=u.text)])
    assert "only have 120 metric tons" in sup.respond(u, ex, led, intent="asks_availability")
    sup2 = Supplier(Scenario(available_tons=None))
    assert sup2.answer_copilot("quantity_not_agreed", led) == "Yes, 150 metric tons at 480 dollars per ton."


def test_rule_supplier_quotes_when_buyer_only_names_a_quantity():
    from app.extract import extract
    from app.ledger import build
    from app.model import Scenario, Utterance
    from app.supplier import Supplier
    sup = Supplier(Scenario())
    u = Utterance(id="u1", speaker="buyer", text="Morning! What can you do on 150 tons of TMT bars?")
    ex = extract(u)
    line = sup.respond(u, ex, build([ex]))
    assert "480" in line and "150" in line
