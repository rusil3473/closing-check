"""Tests for app.numbers and app.extract."""
from __future__ import annotations

import pytest

from app.extract import extract
from app.model import Utterance
from app.numbers import parse_number, words_to_digits


def _utt(speaker: str, text: str, uid: str = "u1") -> Utterance:
    return Utterance(id=uid, speaker=speaker, text=text)


# --- app/numbers.py ---


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("one hundred and fifty metric tons", "150 metric tons"),
        ("a hundred and twenty", "120"),
        ("four hundred eighty dollars", "480 dollars"),
        ("forty-eight", "48"),
        ("twelve hundred", "1200"),
        ("two thousand five hundred", "2500"),
        ("fifty", "50"),
        ("150 metric tons", "150 metric tons"),
        ("a ton", "a ton"),
    ],
)
def test_words_to_digits(raw: str, expected: str) -> None:
    assert words_to_digits(raw) == expected


@pytest.mark.parametrize(
    "token,expected",
    [
        ("1,200", 1200),
        ("57,600", 57600),
        ("480.50", 480.5),
        ("$480", 480),
        ("₹48", 48),
        ("Rs. 48", 48),
        ("USD 480", 480),
        ("480 USD", 480),
        ("not-a-number", None),
        ("", None),
    ],
)
def test_parse_number(token: str, expected: float | None) -> None:
    assert parse_number(token) == expected


# --- app/extract.py (required cases) ---


def test_buyer_request_then_ask_price() -> None:
    res = extract(_utt("buyer", "We need 150 metric tons. What's your best rate?"))
    assert [e.act for e in res.events] == ["request", "ask_price"]
    assert res.events[0].quantity is not None and res.events[0].quantity.tons == 150
    assert res.events[0].speaker == "buyer"
    assert res.events[1].speaker == "buyer"
    assert res.uncertain == []


def test_buyer_request_words() -> None:
    res = extract(_utt("buyer", "We need one hundred and fifty metric tons."))
    assert len(res.events) == 1
    assert res.events[0].act == "request"
    assert res.events[0].quantity is not None and res.events[0].quantity.tons == 150


def test_supplier_offer_digits_symbol() -> None:
    res = extract(_utt("supplier", "For 150 metric tons, I can offer $480 per ton."))
    assert len(res.events) == 1
    ev = res.events[0]
    assert ev.act == "offer"
    assert ev.price is not None and ev.price.amount == 480 and ev.price.currency == "USD"
    assert ev.price_basis is not None and ev.price_basis.tons == 150
    assert ev.quantity is not None and ev.quantity.tons == 150


def test_supplier_offer_words() -> None:
    res = extract(
        _utt("supplier", "For one hundred and fifty metric tons, I can offer four hundred and eighty dollars per ton.")
    )
    assert len(res.events) == 1
    ev = res.events[0]
    assert ev.act == "offer"
    assert ev.price is not None and ev.price.amount == 480 and ev.price.currency == "USD"
    assert ev.price_basis is not None and ev.price_basis.tons == 150
    assert ev.quantity is not None and ev.quantity.tons == 150


def test_buyer_ask_availability() -> None:
    res = extract(_utt("buyer", "Can you deliver the full quantity?"))
    assert [e.act for e in res.events] == ["ask_availability"]


def test_supplier_available_only_one_event() -> None:
    res = extract(_utt("supplier", "I've just checked our warehouse. We only have 120 metric tons available."))
    assert len(res.events) == 1
    ev = res.events[0]
    assert ev.act == "available"
    assert ev.quantity is not None and ev.quantity.tons == 120


def test_buyer_smalltalk_no_events() -> None:
    res = extract(_utt("buyer", "Okay, thanks. I think that's everything."))
    assert res.events == []
    assert res.uncertain == []


def test_supplier_offer_120_at_490() -> None:
    res = extract(_utt("supplier", "I can offer 120 metric tons at $490 per ton."))
    assert len(res.events) == 1
    ev = res.events[0]
    assert ev.act == "offer"
    assert ev.quantity is not None and ev.quantity.tons == 120
    assert ev.price is not None and ev.price.amount == 490 and ev.price.currency == "USD"
    assert ev.price_basis is not None and ev.price_basis.tons == 120


def test_buyer_accept_with_terms() -> None:
    res = extract(_utt("buyer", "I accept 120 metric tons at $490 per ton."))
    assert len(res.events) == 1
    ev = res.events[0]
    assert ev.act == "accept"
    assert ev.quantity is not None and ev.quantity.tons == 120
    assert ev.price is not None and ev.price.amount == 490 and ev.price.currency == "USD"


def test_supplier_confirmed_no_terms() -> None:
    res = extract(_utt("supplier", "Confirmed. Thank you."))
    assert len(res.events) == 1
    ev = res.events[0]
    assert ev.act == "accept"
    assert ev.quantity is None
    assert ev.price is None


def test_buyer_correction_with_unit() -> None:
    res = extract(_utt("buyer", "Sorry, I meant 160 tons."))
    assert len(res.events) == 1
    assert res.events[0].act == "correct"
    assert res.events[0].quantity is not None and res.events[0].quantity.tons == 160
    assert res.uncertain == []


def test_buyer_correction_bare_number_uncertain() -> None:
    res = extract(_utt("buyer", "Sorry, I meant 160."))
    assert res.events == []
    assert len(res.uncertain) == 1


def test_buyer_correction_not_x_y() -> None:
    res = extract(_utt("buyer", "Not 150, 160 tons."))
    assert len(res.events) == 1
    assert res.events[0].act == "correct"
    assert res.events[0].quantity is not None and res.events[0].quantity.tons == 160


def test_buyer_tentative_request() -> None:
    res = extract(_utt("buyer", "Maybe around 150 tons."))
    assert len(res.events) == 1
    ev = res.events[0]
    assert ev.act == "request"
    assert ev.quantity is not None and ev.quantity.tons == 150
    assert ev.tentative is True


def test_supplier_inr_per_kg_with_condition() -> None:
    res = extract(_utt("supplier", "₹48 per kg only with 50% advance."))
    assert len(res.events) == 2
    acts = {e.act: e for e in res.events}
    assert set(acts) == {"offer", "condition"}
    assert acts["offer"].price is not None
    assert acts["offer"].price.amount == 48000
    assert acts["offer"].price.currency == "INR"
    assert acts["condition"].condition == "only with 50% advance"


def test_buyer_kg_conversion() -> None:
    res = extract(_utt("buyer", "500 kg please."))
    assert len(res.events) == 1
    ev = res.events[0]
    assert ev.act == "request"
    assert ev.quantity is not None and ev.quantity.tons == 0.5


def test_supplier_range_uncertain() -> None:
    res = extract(_utt("supplier", "Between 470 and 480 dollars per ton."))
    assert all(e.price is None for e in res.events)
    assert len(res.uncertain) == 1


def test_supplier_total_uncertain() -> None:
    res = extract(_utt("supplier", "That's $57,600 in total."))
    assert all(e.price is None for e in res.events)
    assert len(res.uncertain) == 1


def test_buyer_reject_price() -> None:
    res = extract(_utt("buyer", "I can't accept $480."))
    assert len(res.events) == 1
    ev = res.events[0]
    assert ev.act == "reject"
    assert ev.price is not None and ev.price.amount == 480


def test_buyer_question_accept_is_offer() -> None:
    res = extract(_utt("buyer", "Do you accept $470?"))
    assert len(res.events) == 1
    ev = res.events[0]
    assert ev.act == "offer"
    assert ev.speaker == "buyer"
    assert ev.price is not None and ev.price.amount == 470


def test_buyer_counter_offer_question() -> None:
    res = extract(_utt("buyer", "Can you do $470 per ton?"))
    assert len(res.events) == 1
    ev = res.events[0]
    assert ev.act == "offer"
    assert ev.price is not None and ev.price.amount == 470


@pytest.mark.parametrize("text", ["Yes.", "Okay.", "Sounds good."])
def test_buyer_backchannels_no_events(text: str) -> None:
    res = extract(_utt("buyer", text))
    assert res.events == []


def test_buyer_agree_remark_no_accept() -> None:
    res = extract(_utt("buyer", "I agree that's a fair point."))
    assert res.events == []


def test_buyer_agreed_is_accept() -> None:
    res = extract(_utt("buyer", "Agreed."))
    assert len(res.events) == 1
    assert res.events[0].act == "accept"


def test_buyer_conditional_accept_no_accept() -> None:
    res = extract(_utt("buyer", "I accept if you deliver by Friday."))
    assert len(res.events) == 1
    ev = res.events[0]
    assert ev.act == "condition"
    assert ev.condition == "if you deliver by Friday"


def test_copilot_always_empty() -> None:
    res = extract(
        _utt(
            "copilot",
            "Before you finish, the $480 rate was for 150 tons. What rate applies to the 120 available?",
        )
    )
    assert res.events == []
    assert res.uncertain == []


def test_supplier_digits_with_dollars_word() -> None:
    res = extract(_utt("supplier", "For 150 metric tons, I can offer 480 dollars per ton."))
    assert len(res.events) == 1
    ev = res.events[0]
    assert ev.price is not None and ev.price.amount == 480 and ev.price.currency == "USD"


def test_supplier_decimal_price() -> None:
    res = extract(_utt("supplier", "I can offer 120 metric tons at 490.50 dollars per ton."))
    assert len(res.events) == 1
    ev = res.events[0]
    assert ev.price is not None and ev.price.amount == 490.5 and ev.price.currency == "USD"


# --- additional edge cases ---


def test_shorthand_words_refused() -> None:
    res = extract(_utt("buyer", "We need one twenty tons."))
    assert res.events == []
    assert len(res.uncertain) == 1

    res2 = extract(_utt("supplier", "I can offer four ninety dollars per ton."))
    assert res2.events == []
    assert len(res2.uncertain) == 1


def test_ranges_to_and_or_refused() -> None:
    for text in ("We need 150 to 160 tons.", "We need 150 or 160 tons."):
        res = extract(_utt("buyer", text))
        assert res.events == []
        assert len(res.uncertain) == 1


def test_buyer_asking_availability_not_available() -> None:
    res = extract(_utt("buyer", "Do you have 150 tons available?"))
    assert len(res.events) == 1
    assert res.events[0].act == "ask_availability"
    assert res.events[0].quantity is not None and res.events[0].quantity.tons == 150


def test_rs_dot_not_split() -> None:
    res = extract(_utt("supplier", "Rs. 48 per kg."))
    assert len(res.events) == 1
    assert res.events[0].price is not None
    assert res.events[0].price.amount == 48000
    assert res.events[0].price.currency == "INR"


def test_t_suffix_only_after_digits() -> None:
    res = extract(_utt("buyer", "We need 150t."))
    assert len(res.events) == 1
    assert res.events[0].quantity is not None and res.events[0].quantity.tons == 150

    res2 = extract(_utt("buyer", "We need 150 t."))
    assert len(res2.events) == 1
    assert res2.events[0].quantity is not None and res2.events[0].quantity.tons == 150


def test_supplier_ask_quantity() -> None:
    res = extract(_utt("supplier", "How many tons do you need?"))
    assert len(res.events) == 1
    assert res.events[0].act == "ask_quantity"


def test_bare_number_outside_correction_ignored() -> None:
    res = extract(_utt("buyer", "Call me back in 15 minutes."))
    assert res.events == []
    assert res.uncertain == []


def test_not_x_tons_y_tons_takes_last() -> None:
    res = extract(_utt("buyer", "Not 150 tons, 160 tons."))
    assert len(res.events) == 1
    assert res.events[0].act == "correct"
    assert res.events[0].quantity is not None and res.events[0].quantity.tons == 160


# --- lead corrections: bare numbers & unsafe accepts ---


def test_buyer_accept_bare_number_blocked() -> None:
    res = extract(_utt("buyer", "Let's go with 470 then."))
    assert res.events == []
    assert len(res.uncertain) == 1


def test_buyer_deal_shorthand_blocked() -> None:
    res = extract(_utt("buyer", "That's a deal at four ninety."))
    assert res.events == []
    assert len(res.uncertain) == 1


def test_supplier_bare_number_with_volume_uncertain() -> None:
    res = extract(_utt("supplier", "I can only do 490 for that volume."))
    assert res.events == []
    assert len(res.uncertain) == 1


def test_buyer_two_bare_numbers_with_at_uncertain() -> None:
    res = extract(_utt("buyer", "OK so 120 at 490, done."))
    assert res.events == []
    assert len(res.uncertain) == 1


def test_supplier_bare_numbers_with_condition_kept_and_uncertain() -> None:
    res = extract(_utt("supplier", "We can do 480 if you take all 150."))
    assert [e.act for e in res.events] == ["condition"]
    assert res.events[0].condition == "if you take all 150"
    assert len(res.uncertain) == 1


@pytest.mark.parametrize("text", ["I'll call you at 3.", "Let's speak on the 15th."])
def test_non_commercial_bare_numbers_ignored(text: str) -> None:
    res = extract(_utt("buyer", text))
    assert res.events == []
    assert res.uncertain == []


def test_buyer_accept_with_read_price_allowed() -> None:
    res = extract(_utt("buyer", "Let's go with $470 per ton."))
    assert len(res.events) == 1
    ev = res.events[0]
    assert ev.act == "accept"
    assert ev.price is not None and ev.price.amount == 470 and ev.price.currency == "USD"
    assert res.uncertain == []


def test_accept_with_total_or_range_blocked() -> None:
    for text in ("Agreed on $57,600 in total.", "Deal between 470 and 480 dollars."):
        res = extract(_utt("buyer", text))
        assert all(e.act != "accept" for e in res.events)
        assert len(res.uncertain) == 1



def test_what_can_you_do_on_a_quantity_is_a_price_question_that_states_the_need():
    from app.ledger import build
    from app.model import Utterance
    from app.extract import extract
    for text in ("Morning! What can you do on 150 tons of TMT bars?", "What would you charge for 150 tons?", "How much for 150 tons?"):
        ex = extract(Utterance(id="u1", speaker="buyer", text=text))
        assert [(e.act, e.quantity.tons if e.quantity else None) for e in ex.events] == [("ask_price", 150.0)], text
        assert build([ex]).requested_tons == 150.0
