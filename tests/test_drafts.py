"""Tests for app.drafts."""
from __future__ import annotations

from app.drafts import email, notes
from app.model import (
    Condition,
    Decision,
    Ledger,
    Previous,
    TermEntry,
    Utterance,
)


def _demo_transcript() -> list[Utterance]:
    return [
        Utterance(id="u1", speaker="supplier", text="Good morning. What quantity of steel are you looking for?", at=0.0),
        Utterance(id="u2", speaker="buyer", text="We need 150 metric tons. What's your best rate?", at=5.0),
        Utterance(id="u3", speaker="supplier", text="For 150 metric tons, I can offer 480 dollars per ton.", at=10.0),
        Utterance(id="u4", speaker="buyer", text="Can you deliver the full quantity?", at=15.0),
        Utterance(id="u5", speaker="supplier", text="We only have 120 metric tons available.", at=20.0),
        Utterance(id="u6", speaker="supplier", text="I can offer 120 metric tons at 490 dollars per ton.", at=28.0),
        Utterance(id="u7", speaker="buyer", text="I accept 120 metric tons at 490 dollars per ton.", at=34.0),
    ]


def _assert_no_banned_words(text: str) -> None:
    low = text.lower()
    assert "saved" not in low
    assert "savings" not in low


def test_agreed_demo_notes_and_approval_email():
    ledger = Ledger(
        version=6,
        requested_tons=150,
        available_tons=120,
        quantity=TermEntry(
            term="quantity",
            status="agreed",
            value=120,
            by="supplier",
            accepted_by=["buyer"],
            evidence=["u6", "u7"],
        ),
        price=TermEntry(
            term="price",
            status="agreed",
            value=490,
            currency="USD",
            by="supplier",
            basis_tons=120,
            accepted_by=["buyer"],
            evidence=["u6", "u7"],
            previous=[Previous(value=480, by="supplier", utterance_id="u3", why="superseded")],
        ),
    )
    decisions = [
        Decision(utterance_id="u2", cue="none", speak=False, why_silent="not a closing turn"),
        Decision(
            utterance_id="u5",
            cue="closing",
            speak=True,
            issue="price_basis_changed",
            question="Does the $480 rate still apply to 120 metric tons?",
            assumed_total=57600,
            currency="USD",
        ),
    ]
    tr = _demo_transcript()

    n = notes("call-1", ledger, tr, decisions)
    assert n.call_id == "call-1"
    assert n.ledger_version == 6
    assert n.currency == "USD"
    assert n.outcome == "agreed"
    assert n.assumed_total == 57600
    assert n.confirmed_total == 58800
    assert n.discrepancy == 1200
    assert n.intervention == "Does the $480 rate still apply to 120 metric tons?"
    assert n.open_items == []

    assert [t.label for t in n.terms] == ["Requested", "Available", "Quantity", "Unit price", "Total"]
    terms = {t.label: t for t in n.terms}
    assert terms["Requested"].value == "150 MT"
    assert terms["Requested"].status == "Buyer's stated need"
    assert terms["Requested"].quote == ""
    assert terms["Available"].value == "120 MT"
    assert terms["Available"].status == "Supplier's stated stock"
    assert terms["Available"].quote == ""
    assert terms["Quantity"].value == "120 MT"
    assert terms["Quantity"].status == "Agreed by both"
    assert terms["Quantity"].quote == "I accept 120 metric tons at 490 dollars per ton."
    assert terms["Quantity"].at == 34.0
    assert terms["Unit price"].value == "$490 / MT"
    assert terms["Unit price"].status == "Agreed by both"
    assert terms["Unit price"].quote == "I accept 120 metric tons at 490 dollars per ton."
    assert terms["Unit price"].at == 34.0
    assert terms["Total"].value == "$58,800"
    assert terms["Total"].status == "Confirmed"
    assert terms["Total"].quote == ""

    draft = email(n, ledger, product="steel")
    assert draft.kind == "approval_request"
    assert draft.ledger_version == 6
    assert draft.subject == "Approval needed: 120 MT steel at $490 / MT"
    assert (
        "- Note: the rate first quoted ($480 / MT) applied to 150 MT; "
        "the confirmed rate is $490 / MT."
    ) in draft.body
    assert "- Difference from the first assumption: $1,200" in draft.body
    assert "- Total: $58,800" in draft.body
    assert "Reply APPROVE, or reply with changes." in draft.body
    assert n.label in draft.body

    _assert_no_banned_words(n.model_dump_json())
    _assert_no_banned_words(draft.model_dump_json())


def test_stale_ledger_produces_open_items_and_email():
    ledger = Ledger(
        version=3,
        requested_tons=150,
        available_tons=120,
        quantity=TermEntry(
            term="quantity",
            status="stale",
            value=150,
            by="buyer",
            evidence=["u2"],
        ),
        price=TermEntry(
            term="price",
            status="stale",
            value=480,
            currency="USD",
            by="supplier",
            basis_tons=150,
            evidence=["u3"],
        ),
    )
    decisions = [
        Decision(
            utterance_id="u5",
            cue="closing",
            speak=True,
            issue="price_basis_changed",
            question="Does the $480 rate still apply to 120 metric tons?",
            assumed_total=57600,
            currency="USD",
        ),
    ]
    tr = _demo_transcript()[:5]

    n = notes("call-2", ledger, tr, decisions)
    assert n.outcome == "open_items"
    assert n.confirmed_total is None
    assert n.assumed_total == 57600
    assert n.discrepancy is None
    assert n.open_items == [
        "Quantity not agreed: Stale: only 120 MT available",
        "Unit price not agreed: Stale: quoted for 150 MT",
    ]
    terms = {t.label: t for t in n.terms}
    assert terms["Quantity"].quote == "We need 150 metric tons. What's your best rate?"
    assert terms["Quantity"].at == 5.0
    assert terms["Unit price"].quote == "For 150 metric tons, I can offer 480 dollars per ton."
    assert terms["Unit price"].at == 10.0
    assert terms["Total"].value == "$57,600"
    assert terms["Total"].status == "Not confirmed: the terms as they stand"

    draft = email(n, ledger, product="steel")
    assert draft.kind == "open_items"
    assert draft.ledger_version == 3
    assert draft.subject == "Open items from supplier call: steel"
    assert "- Quantity not agreed: Stale: only 120 MT available" in draft.body
    assert "- Unit price not agreed: Stale: quoted for 150 MT" in draft.body
    assert "Please confirm them in writing before any order is placed." in draft.body
    assert n.label in draft.body

    _assert_no_banned_words(n.model_dump_json())
    _assert_no_banned_words(draft.model_dump_json())


def test_conditions_tentative_uncertain_and_missing_evidence():
    ledger = Ledger(
        version=4,
        requested_tons=120,
        quantity=TermEntry(
            term="quantity",
            status="proposed",
            value=120,
            by="buyer",
            tentative=True,
            evidence=["u99"],
        ),
        price=TermEntry(
            term="price",
            status="proposed",
            value=48000,
            currency="INR",
            by="supplier",
            evidence=[],
        ),
        conditions=[
            Condition(text="50% advance payment", by="supplier", utterance_id="u3", accepted=False),
            Condition(text="delivery within 7 days", by="buyer", utterance_id="u4", accepted=True),
        ],
        uncertain=["about a couple hundred", "four eighty-ish"],
    )

    n = notes("call-3", ledger, [], [])
    assert n.outcome == "open_items"
    assert n.currency == "INR"
    assert n.assumed_total is None
    assert n.discrepancy is None
    assert n.intervention is None
    assert [t.label for t in n.terms] == ["Requested", "Quantity", "Unit price", "Total"]

    terms = {t.label: t for t in n.terms}
    assert terms["Quantity"].status == "Proposed by buyer, not accepted (tentative)"
    assert terms["Quantity"].quote == ""
    assert terms["Quantity"].at is None
    assert terms["Unit price"].value == "₹48,000 / MT"
    assert terms["Unit price"].status == "Offered by supplier, not accepted"
    assert terms["Unit price"].quote == ""
    assert terms["Unit price"].at is None

    assert n.conditions == [
        "Supplier: 50% advance payment (not accepted)",
        "Buyer: delivery within 7 days (accepted)",
    ]
    assert n.uncertain == [
        'Number not read: "about a couple hundred"',
        'Number not read: "four eighty-ish"',
    ]
    assert n.open_items == [
        "Quantity not agreed: Proposed by buyer, not accepted (tentative)",
        "Unit price not agreed: Offered by supplier, not accepted",
        "Condition not accepted: 50% advance payment",
    ]


def test_agreed_with_unaccepted_condition_is_open_items():
    ledger = Ledger(
        version=5,
        quantity=TermEntry(term="quantity", status="agreed", value=120, by="supplier", accepted_by=["buyer"]),
        price=TermEntry(term="price", status="agreed", value=490, currency="USD", by="supplier", accepted_by=["buyer"]),
        conditions=[Condition(text="50% advance payment", by="supplier", utterance_id="u3", accepted=False)],
    )
    n = notes("call-4", ledger, [], [])
    assert n.confirmed_total == 58800
    assert n.outcome == "open_items"
    assert n.open_items == ["Condition not accepted: 50% advance payment"]
    draft = email(n, ledger)
    assert draft.kind == "open_items"
    assert "- Condition not accepted: 50% advance payment" in draft.body
    _assert_no_banned_words(draft.model_dump_json())


def test_agreed_email_omits_note_and_difference_when_unchanged():
    ledger = Ledger(
        version=3,
        requested_tons=150,
        quantity=TermEntry(term="quantity", status="agreed", value=150, by="buyer", accepted_by=["supplier"]),
        price=TermEntry(
            term="price",
            status="agreed",
            value=480,
            currency="USD",
            by="supplier",
            accepted_by=["buyer"],
            previous=[Previous(value=480, by="supplier", utterance_id="u2", why="corrected")],
        ),
    )
    n = notes("call-5", ledger, [], [])
    assert n.outcome == "agreed"
    assert n.discrepancy is None
    draft = email(n, ledger, product="rebar")
    assert draft.subject == "Approval needed: 150 MT rebar at $480 / MT"
    assert "- Note:" not in draft.body
    assert "- Difference from the first assumption:" not in draft.body
    _assert_no_banned_words(draft.model_dump_json())
