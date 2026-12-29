"""Tests for app.ledger.build."""
from __future__ import annotations

from app.ledger import build
from app.model import (
    Currency,
    Extraction,
    Ledger,
    Party,
    Price,
    Quantity,
    TermEvent,
)


def _qty(tons: float, said: str | None = None) -> Quantity:
    return Quantity(tons=tons, said=said or f"{tons} tons")


def _price(amount: float, currency: Currency = "USD", said: str | None = None) -> Price:
    return Price(amount=amount, currency=currency, said=said or f"{amount} {currency}")


def _ev(
    utterance_id: str,
    speaker: Party,
    act: str,
    *,
    quantity: float | None = None,
    price: float | None = None,
    currency: Currency = "USD",
    price_basis: float | None = None,
    tentative: bool = False,
    condition: str | None = None,
    evidence: str = "clause",
) -> TermEvent:
    return TermEvent(
        utterance_id=utterance_id,
        speaker=speaker,
        act=act,  # type: ignore[arg-type]
        quantity=_qty(quantity) if quantity is not None else None,
        price=_price(price, currency=currency) if price is not None else None,
        price_basis=_qty(price_basis) if price_basis is not None else None,
        tentative=tentative,
        condition=condition,
        evidence=evidence,
    )


def _ext(utterance_id: str, *events: TermEvent, uncertain: list[str] | None = None) -> Extraction:
    return Extraction(
        utterance_id=utterance_id,
        events=list(events),
        uncertain=uncertain or [],
    )


def test_1_demo_call() -> None:
    u1 = _ext(
        "u1",
        _ev("u1", "buyer", "request", quantity=150),
        _ev("u1", "buyer", "ask_price"),
    )
    u2 = _ext(
        "u2",
        _ev("u2", "supplier", "offer", price=480, price_basis=150, quantity=150),
    )
    u3 = _ext("u3", _ev("u3", "buyer", "ask_availability"))
    u4 = _ext("u4", _ev("u4", "supplier", "available", quantity=120))

    mid = build([u1, u2, u3, u4])
    assert mid.requested_tons == 150
    assert mid.available_tons == 120
    assert mid.quantity.value == 150
    assert mid.quantity.status == "stale"
    assert mid.price.value == 480
    assert mid.price.basis_tons == 150
    assert mid.price.status == "stale"
    assert mid.live_tons() == 120
    assert mid.assumed_total() == 57600
    assert mid.confirmed_total() is None
    assert mid.version == 3  # u1 request, u2 price offer, u4 available

    u5 = _ext("u5", _ev("u5", "supplier", "offer", quantity=120, price=490, price_basis=120))
    after_u5 = build([u1, u2, u3, u4, u5])
    assert after_u5.quantity.value == 120
    assert after_u5.quantity.status == "proposed"
    assert after_u5.quantity.by == "supplier"
    assert len(after_u5.quantity.previous) == 1
    assert after_u5.quantity.previous[0].value == 150
    assert after_u5.quantity.previous[0].by == "buyer"
    assert after_u5.quantity.previous[0].why == "countered"
    assert after_u5.price.value == 490
    assert after_u5.price.status == "proposed"
    assert after_u5.price.basis_tons == 120
    assert len(after_u5.price.previous) == 1
    assert after_u5.price.previous[0].value == 480
    assert after_u5.price.previous[0].by == "supplier"
    assert after_u5.price.previous[0].why == "superseded"
    assert after_u5.version == 4

    u6 = _ext("u6", _ev("u6", "buyer", "accept", quantity=120, price=490))
    after_u6 = build([u1, u2, u3, u4, u5, u6])
    assert after_u6.quantity.status == "agreed"
    assert after_u6.price.status == "agreed"
    assert after_u6.confirmed_total() == 58800
    assert after_u6.version == 5

    u7 = _ext("u7", _ev("u7", "supplier", "accept"))
    after_u7 = build([u1, u2, u3, u4, u5, u6, u7])
    assert after_u7.quantity.status == "agreed"
    assert after_u7.price.status == "agreed"
    assert after_u7.confirmed_total() == 58800
    assert after_u7.version == after_u6.version


def test_2_negative_control() -> None:
    ledger = build([
        _ext("u1", _ev("u1", "buyer", "request", quantity=150)),
        _ext("u2", _ev("u2", "supplier", "available", quantity=120)),
        _ext("u3", _ev("u3", "supplier", "offer", quantity=120, price=490, price_basis=120)),
        _ext("u4", _ev("u4", "buyer", "accept", quantity=120, price=490)),
    ])
    assert ledger.quantity.status == "agreed"
    assert ledger.price.status == "agreed"
    assert ledger.confirmed_total() == 58800
    assert ledger.quantity.status != "stale"
    assert ledger.price.status != "stale"


def test_3_availability_alone_is_never_agreement() -> None:
    ledger = build([
        _ext("u1", _ev("u1", "buyer", "request", quantity=150)),
        _ext("u2", _ev("u2", "supplier", "available", quantity=150)),
    ])
    assert ledger.quantity.value == 150
    assert ledger.quantity.status == "proposed"
    assert ledger.quantity.accepted_by == ["buyer"]
    assert ledger.available_tons == 150
    assert ledger.confirmed_total() is None


def test_4_restating_is_not_accepting() -> None:
    ledger = build([
        _ext("u1", _ev("u1", "supplier", "offer", price=480, price_basis=150)),
        _ext("u2", _ev("u2", "buyer", "offer", price=480)),
    ])
    assert ledger.price.status == "proposed"
    assert ledger.price.by == "supplier"
    assert ledger.price.accepted_by == ["supplier"]
    assert ledger.price.basis_tons == 150
    assert ledger.price.evidence == ["u1", "u2"]
    assert ledger.version == 1  # evidence-only update does not bump version


def test_5_bare_accept_of_stale_price_does_nothing() -> None:
    before_accept = build([
        _ext("u1", _ev("u1", "buyer", "request", quantity=150)),
        _ext("u2", _ev("u2", "supplier", "offer", price=480, price_basis=150)),
        _ext("u3", _ev("u3", "supplier", "available", quantity=120)),
    ])
    after_accept = build([
        _ext("u1", _ev("u1", "buyer", "request", quantity=150)),
        _ext("u2", _ev("u2", "supplier", "offer", price=480, price_basis=150)),
        _ext("u3", _ev("u3", "supplier", "available", quantity=120)),
        _ext("u4", _ev("u4", "buyer", "accept")),
    ])
    assert after_accept.price.status == "stale"
    assert "buyer" not in after_accept.price.accepted_by
    assert after_accept.quantity.status == "stale"
    assert after_accept.version == before_accept.version


def test_6_correction_undoes_agreement() -> None:
    before = build([
        _ext("u1", _ev("u1", "buyer", "request", quantity=120)),
        _ext("u2", _ev("u2", "supplier", "offer", price=490, price_basis=120)),
        _ext("u3", _ev("u3", "supplier", "accept")),
        _ext("u4", _ev("u4", "buyer", "accept")),
    ])
    assert before.quantity.status == "agreed"
    assert before.price.status == "agreed"
    assert before.requested_tons == 120
    assert before.confirmed_total() == 120 * 490

    after = build([
        _ext("u1", _ev("u1", "buyer", "request", quantity=120)),
        _ext("u2", _ev("u2", "supplier", "offer", price=490, price_basis=120)),
        _ext("u3", _ev("u3", "supplier", "accept")),
        _ext("u4", _ev("u4", "buyer", "accept")),
        _ext("u5", _ev("u5", "buyer", "correct", quantity=110)),
    ])
    assert after.quantity.value == 110
    assert after.quantity.status == "proposed"
    assert after.quantity.by == "buyer"
    assert after.quantity.accepted_by == ["buyer"]
    assert len(after.quantity.previous) == 1
    assert after.quantity.previous[0].value == 120
    assert after.quantity.previous[0].why == "corrected"
    assert after.requested_tons == 110
    assert after.confirmed_total() is None
    assert after.version == before.version + 1
    assert after.price.status == "stale"  # basis 120 != live 110


def test_6b_correcting_other_sides_value_is_counter() -> None:
    ledger = build([
        _ext("u1", _ev("u1", "supplier", "offer", quantity=120)),
        _ext("u2", _ev("u2", "buyer", "correct", quantity=110)),
    ])
    assert ledger.quantity.value == 110
    assert ledger.quantity.by == "buyer"
    assert ledger.quantity.status == "proposed"
    assert len(ledger.quantity.previous) == 1
    assert ledger.quantity.previous[0].value == 120
    assert ledger.quantity.previous[0].by == "supplier"
    assert ledger.quantity.previous[0].why == "countered"
    assert ledger.requested_tons is None


def test_7_counter_offer() -> None:
    ledger = build([
        _ext("u1", _ev("u1", "supplier", "offer", price=480, price_basis=150)),
        _ext("u2", _ev("u2", "buyer", "offer", price=470)),
        _ext("u3", _ev("u3", "supplier", "accept")),
    ])
    assert ledger.price.value == 470
    assert ledger.price.by == "buyer"
    assert ledger.price.status == "agreed"
    assert ledger.price.accepted_by == ["buyer", "supplier"]
    assert len(ledger.price.previous) == 1
    assert ledger.price.previous[0].value == 480
    assert ledger.price.previous[0].by == "supplier"
    assert ledger.price.previous[0].why == "countered"


def test_8_accept_with_different_price_is_counter() -> None:
    ledger = build([
        _ext("u1", _ev("u1", "supplier", "offer", price=480, price_basis=150)),
        _ext("u2", _ev("u2", "buyer", "accept", price=470)),
    ])
    assert ledger.price.value == 470
    assert ledger.price.by == "buyer"
    assert ledger.price.status == "proposed"
    assert ledger.price.accepted_by == ["buyer"]
    assert ledger.price.basis_tons == 150
    assert len(ledger.price.previous) == 1
    assert ledger.price.previous[0].value == 480
    assert ledger.price.previous[0].why == "countered"


def test_9_tentative_accept_agrees_nothing() -> None:
    before = build([
        _ext("u1", _ev("u1", "supplier", "offer", price=480, price_basis=150, quantity=150)),
    ])
    after = build([
        _ext("u1", _ev("u1", "supplier", "offer", price=480, price_basis=150, quantity=150)),
        _ext("u2", _ev("u2", "buyer", "accept", tentative=True)),
    ])
    assert after.quantity.status == "proposed"
    assert after.price.status == "proposed"
    assert after.quantity.accepted_by == ["supplier"]
    assert after.price.accepted_by == ["supplier"]
    assert after.confirmed_total() is None
    assert after.version == before.version


def test_10_condition_accepted_by_other() -> None:
    ledger = build([
        _ext("u1", _ev("u1", "supplier", "offer", price=48000, currency="INR")),
        _ext("u2", _ev("u2", "supplier", "condition", condition="only with 50% advance")),
        _ext("u3", _ev("u3", "buyer", "accept")),
    ])
    assert ledger.price.status == "agreed"
    assert ledger.price.currency == "INR"
    assert len(ledger.conditions) == 1
    assert ledger.conditions[0].text == "only with 50% advance"
    assert ledger.conditions[0].by == "supplier"
    assert ledger.conditions[0].accepted is True


def test_11_reject_restated_price() -> None:
    ledger = build([
        _ext("u1", _ev("u1", "supplier", "offer", quantity=150, price=480)),
        _ext("u2", _ev("u2", "buyer", "accept")),
        _ext("u3", _ev("u3", "buyer", "reject", price=480)),
    ])
    assert ledger.quantity.status == "agreed"
    assert ledger.price.status == "proposed"
    assert ledger.price.accepted_by == ["supplier"]
    assert "u3" in ledger.price.evidence


def test_12_uncertain_phrase_kept_in_order_and_bumps_version() -> None:
    ledger = build([
        _ext("u1", _ev("u1", "buyer", "request", quantity=100), uncertain=["maybe 50?"]),
        _ext("u2", uncertain=["roughly twelve", "around 3k"]),
    ])
    assert ledger.uncertain == ["maybe 50?", "roughly twelve", "around 3k"]
    assert ledger.version == 4  # 1 request + 3 uncertain phrases


def test_13_empty_list() -> None:
    ledger = build([])
    assert ledger == Ledger()
    assert ledger.version == 0


def test_bare_reject_reverts_all_other_party_entries() -> None:
    ledger = build([
        _ext("u1", _ev("u1", "supplier", "offer", quantity=100, price=500)),
        _ext("u2", _ev("u2", "buyer", "accept")),
        _ext("u3", _ev("u3", "buyer", "reject")),
    ])
    assert ledger.quantity.status == "proposed"
    assert ledger.price.status == "proposed"
    assert ledger.quantity.accepted_by == ["supplier"]
    assert ledger.price.accepted_by == ["supplier"]


def test_offer_price_uses_live_tons_when_no_basis_or_qty() -> None:
    ledger = build([
        _ext("u1", _ev("u1", "buyer", "request", quantity=150)),
        _ext("u2", _ev("u2", "supplier", "available", quantity=120)),
        _ext("u3", _ev("u3", "supplier", "offer", price=495)),
    ])
    assert ledger.price.basis_tons == 120
    assert ledger.price.status == "proposed"


def test_correct_own_price_undoes_agreement() -> None:
    ledger = build([
        _ext("u1", _ev("u1", "buyer", "request", quantity=100)),
        _ext("u2", _ev("u2", "supplier", "offer", price=480, price_basis=100)),
        _ext("u3", _ev("u3", "buyer", "accept")),
        _ext("u4", _ev("u4", "supplier", "correct", price=485)),
    ])
    assert ledger.price.value == 485
    assert ledger.price.status == "proposed"
    assert ledger.price.accepted_by == ["supplier"]
    assert ledger.price.basis_tons == 100
    assert len(ledger.price.previous) == 1
    assert ledger.price.previous[0].value == 480
    assert ledger.price.previous[0].why == "corrected"
    assert ledger.confirmed_total() is None


def test_ask_events_do_not_bump_version() -> None:
    ledger = build([
        _ext(
            "u1",
            _ev("u1", "buyer", "ask_price"),
            _ev("u1", "buyer", "ask_quantity"),
            _ev("u1", "buyer", "ask_availability"),
        ),
    ])
    assert ledger == Ledger()
    assert ledger.version == 0


def test_tentative_restated_accept_only_adds_evidence() -> None:
    ledger = build([
        _ext("u1", _ev("u1", "supplier", "offer", quantity=100, price=480, price_basis=100)),
        _ext("u2", _ev("u2", "buyer", "accept", quantity=100, price=470, tentative=True)),
    ])
    assert ledger.quantity.accepted_by == ["supplier"]
    assert ledger.price.value == 480
    assert ledger.price.accepted_by == ["supplier"]
    assert "u2" in ledger.quantity.evidence
    assert "u2" in ledger.price.evidence
    assert ledger.version == 1


def test_currency_mismatch_in_restated_accept_is_counter() -> None:
    ledger = build([
        _ext("u1", _ev("u1", "supplier", "offer", price=480, currency="USD", price_basis=100)),
        _ext("u2", _ev("u2", "buyer", "accept", price=480, currency="INR")),
    ])
    assert ledger.price.status == "proposed"
    assert ledger.price.by == "buyer"
    assert ledger.price.currency == "INR"
    assert ledger.price.accepted_by == ["buyer"]
    assert len(ledger.price.previous) == 1
    assert ledger.price.previous[0].why == "countered"


def test_buyer_condition_not_accepted_by_buyer_own_accept() -> None:
    ledger = build([
        _ext("u1", _ev("u1", "buyer", "condition", condition="delivery by Friday")),
        _ext("u2", _ev("u2", "supplier", "offer", price=480, price_basis=100)),
        _ext("u3", _ev("u3", "buyer", "accept")),
    ])
    assert ledger.conditions[0].accepted is False


def test_accept_with_different_price_updates_basis_when_given() -> None:
    ledger = build([
        _ext("u1", _ev("u1", "supplier", "offer", price=480, price_basis=150)),
        _ext("u2", _ev("u2", "buyer", "accept", price=470, price_basis=120)),
    ])
    assert ledger.price.value == 470
    assert ledger.price.basis_tons == 120
    assert ledger.price.by == "buyer"
    assert ledger.price.status == "proposed"


def test_buyer_price_question_with_quantity_states_the_need():
    from app.model import Extraction, Quantity, TermEvent
    ev = TermEvent(utterance_id="u1", speaker="buyer", act="ask_price", quantity=Quantity(tons=150, said="150 tons"),
                   evidence="What can you do on 150 tons?")
    led = build([Extraction(utterance_id="u1", events=[ev])])
    assert led.requested_tons == 150 and led.quantity.value == 150 and led.quantity.status == "proposed"
    # once a quantity is on the table, a later price question does not move it
    ev2 = ev.model_copy(update={"utterance_id": "u2", "quantity": Quantity(tons=120, said="120 tons")})
    led = build([Extraction(utterance_id="u1", events=[ev]), Extraction(utterance_id="u2", events=[ev2])])
    assert led.quantity.value == 150


def test_accepting_an_offer_agrees_the_quantity_it_repeats():
    """Supplier quotes on the buyer's own quantity; the buyer accepts: both terms are agreed (offer and acceptance)."""
    from app.model import Extraction, Price, Quantity, TermEvent
    q = Quantity(tons=100, said="100 metric tons")
    evs = [
        TermEvent(utterance_id="u1", speaker="buyer", act="request", quantity=q, evidence="We need 100 metric tons."),
        TermEvent(utterance_id="u2", speaker="supplier", act="offer", quantity=q, price_basis=q,
                  price=Price(amount=500, currency="USD", said="500 dollars per ton"), evidence="For 100 ..."),
    ]
    exs = [Extraction(utterance_id=e.utterance_id, events=[e]) for e in evs]
    before = build(exs)
    assert before.quantity.status == "proposed"          # a quote is not agreement
    exs.append(Extraction(utterance_id="u3", events=[TermEvent(utterance_id="u3", speaker="buyer", act="accept", evidence="Deal.")]))
    led = build(exs)
    assert led.quantity.status == "agreed" and led.price.status == "agreed" and led.confirmed_total() == 50000
