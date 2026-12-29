"""Unit tests for the deterministic end-of-call closing check."""
from __future__ import annotations

import pytest

from app.closing import checks, closing_cue, decide, dismisses, find_issue, prepare
from app.model import Check, Condition, Ledger, TermEntry, Utterance


def _demo_ledger() -> Ledger:
    return Ledger(
        version=3,
        requested_tons=150,
        available_tons=120,
        quantity=TermEntry(term="quantity", status="stale", value=150, by="buyer"),
        price=TermEntry(
            term="price",
            status="stale",
            value=480,
            currency="USD",
            basis_tons=150,
            by="supplier",
        ),
    )


def _agreed_ledger() -> Ledger:
    return Ledger(
        version=5,
        requested_tons=150,
        available_tons=120,
        quantity=TermEntry(
            term="quantity",
            status="agreed",
            value=120,
            by="supplier",
            accepted_by=["buyer"],
        ),
        price=TermEntry(
            term="price",
            status="agreed",
            value=490,
            currency="USD",
            basis_tons=120,
            by="supplier",
            accepted_by=["buyer"],
        ),
    )


def _buyer(text: str, uid: str = "u1") -> Utterance:
    return Utterance(id=uid, speaker="buyer", text=text)


def test_demo_moment_speaks_with_exact_question_and_checks() -> None:
    ledger = _demo_ledger()
    d = decide(_buyer("Okay, thanks. I think that's everything."), ledger, [], 0, False)

    assert d.speak is True
    assert d.cue == "closing"
    assert d.issue == "price_basis_changed"
    assert (
        d.question
        == "Before you finish, the $480 rate was for 150 tons. What rate applies to the 120 available?"
    )
    assert d.assumed_total == 57600
    assert d.currency == "USD"
    assert d.why_silent is None
    assert d.checks == [
        Check(label="Closing intent detected", ok=True),
        Check(label="Quoted rate applies to 150 MT", ok=True),
        Check(label="Available quantity is 120 MT", ok=True),
        Check(label="Valid price for 120 MT", ok=False),
        Check(label="Quantity accepted by both sides", ok=False),
        Check(label="Price accepted by both sides", ok=False),
    ]


def test_demo_false_goodbye_stays_silent() -> None:
    ledger = _demo_ledger()
    d = decide(_buyer("Before we wrap up, what about delivery?"), ledger, [], 0, False)

    assert d.speak is False
    assert d.cue == "false_goodbye"
    assert d.issue == "price_basis_changed"
    assert d.question is None
    assert d.why_silent == "goodbye was followed by more"


def test_demo_supplier_turn_stays_silent() -> None:
    ledger = _demo_ledger()
    u = Utterance(id="u2", speaker="supplier", text="Thank you. Goodbye.")
    d = decide(u, ledger, [], 0, False)

    assert d.speak is False
    assert d.cue == "none"
    assert d.issue == "price_basis_changed"
    assert d.question is None
    assert d.why_silent == "not a buyer turn"


def test_demo_suppression_rules() -> None:
    ledger = _demo_ledger()
    u = _buyer("Okay, thanks. I think that's everything.")

    already_asked = decide(u, ledger, ["price_basis_changed"], 0, False)
    assert already_asked.speak is False
    assert already_asked.issue == "price_basis_changed"
    assert already_asked.question is None
    assert already_asked.why_silent == "already asked about this"

    limit_hit = decide(u, ledger, [], 2, False)
    assert limit_hit.speak is False
    assert limit_hit.issue == "price_basis_changed"
    assert limit_hit.question is None
    assert limit_hit.why_silent == "intervention limit reached"

    was_dismissed = decide(u, ledger, [], 0, True)
    assert was_dismissed.speak is False
    assert was_dismissed.issue == "price_basis_changed"
    assert was_dismissed.question is None
    assert was_dismissed.why_silent == "buyer chose to leave it open"


def test_agreed_ledger_stays_silent_all_checks_ok() -> None:
    ledger = _agreed_ledger()
    d = decide(_buyer("Thanks. Goodbye."), ledger, [], 0, False)

    assert d.speak is False
    assert d.cue == "closing"
    assert d.issue is None
    assert d.question is None
    assert d.why_silent == "all terms agreed"
    assert d.checks
    assert all(c.ok for c in d.checks)


def test_quantity_agreed_price_proposed() -> None:
    ledger = Ledger(
        quantity=TermEntry(term="quantity", status="agreed", value=120, by="buyer", accepted_by=["supplier"]),
        price=TermEntry(term="price", status="proposed", value=490, currency="USD", basis_tons=120, by="supplier"),
    )
    d = decide(_buyer("That's all, bye."), ledger, [], 0, False)

    assert d.speak is True
    assert d.issue == "price_not_agreed"
    assert d.question == "Before you finish, the $490 rate hasn't been accepted yet. Is $490 per ton final?"


def test_empty_ledger_asks_for_quantity() -> None:
    d = decide(_buyer("Goodbye."), Ledger(), [], 0, False)

    assert d.speak is True
    assert d.issue == "quantity_not_agreed"
    assert d.question == "Before you finish, no quantity has been agreed. How many tons is the order?"


def test_condition_open_when_terms_agreed() -> None:
    ledger = _agreed_ledger()
    ledger.conditions.append(
        Condition(text="only with 50% advance", by="supplier", utterance_id="u4", accepted=False)
    )
    d = decide(_buyer("All set, bye."), ledger, [], 0, False)

    assert d.speak is True
    assert d.issue == "condition_open"
    assert d.question == 'Before you finish, the condition "only with 50% advance" is still open. Is it agreed?'
    assert d.checks[-1] == Check(label="Conditions accepted", ok=False)


def test_inr_ledger_formats_rupee_symbol() -> None:
    ledger = Ledger(
        requested_tons=100,
        available_tons=80,
        quantity=TermEntry(term="quantity", status="stale", value=100, by="buyer"),
        price=TermEntry(term="price", status="stale", value=48000, currency="INR", basis_tons=100, by="supplier"),
    )
    issue, question = find_issue(ledger)

    assert issue == "price_basis_changed"
    assert question == "Before you finish, the ₹48,000 rate was for 100 tons. What rate applies to the 80 available?"


def test_price_basis_changed_without_available_match() -> None:
    ledger = Ledger(
        requested_tons=200,
        quantity=TermEntry(term="quantity", status="proposed", value=200, by="buyer"),
        price=TermEntry(term="price", status="stale", value=480, currency="USD", basis_tons=150, by="supplier"),
    )
    issue, question = find_issue(ledger)

    assert issue == "price_basis_changed"
    assert question == "Before you finish, the $480 rate was for 150 tons. What rate applies to 200 tons?"


def test_quantity_stale_and_tentative_variants() -> None:
    stale_q = Ledger(
        available_tons=120,
        quantity=TermEntry(term="quantity", status="stale", value=150, by="buyer"),
    )
    assert find_issue(stale_q) == (
        "quantity_not_agreed",
        "Before you finish, only 120 tons are available, not 150. What quantity are you ordering?",
    )

    proposed_q = Ledger(quantity=TermEntry(term="quantity", status="proposed", value=120, by="buyer"))
    assert find_issue(proposed_q) == (
        "quantity_not_agreed",
        "Before you finish, 120 tons hasn't been confirmed by both sides. Is 120 tons final?",
    )

    tentative_q = Ledger(
        quantity=TermEntry(term="quantity", status="agreed", value=120, by="buyer", tentative=True)
    )
    assert find_issue(tentative_q) == (
        "quantity_not_agreed",
        "Before you finish, 120 tons hasn't been confirmed by both sides. Is 120 tons final?",
    )


def test_price_open_with_and_without_live_tons() -> None:
    with_live = Ledger(
        quantity=TermEntry(term="quantity", status="agreed", value=120, by="buyer", accepted_by=["supplier"]),
    )
    assert find_issue(with_live) == (
        "price_not_agreed",
        "Before you finish, no price has been agreed for the 120 tons. What's the final rate?",
    )

    without_live = Ledger(
        quantity=TermEntry(term="quantity", status="agreed", value=None, by="buyer", accepted_by=["supplier"]),
    )
    assert find_issue(without_live) == (
        "price_not_agreed",
        "Before you finish, no price has been agreed. What's the final rate?",
    )

    # Verify checks omit basis/available/live rows on an empty ledger.
    assert checks(Ledger(), "none") == [
        Check(label="Closing intent detected", ok=False),
        Check(label="Quantity accepted by both sides", ok=False),
        Check(label="Price accepted by both sides", ok=False),
    ]


def test_prepare_matches_decide_issue_and_question_without_speaking() -> None:
    ledger = _demo_ledger()
    pre = prepare(ledger)
    dec = decide(_buyer("Okay, thanks. I think that's everything."), ledger, [], 0, False)

    assert pre.utterance_id == "prepared"
    assert pre.cue == "none"
    assert pre.speak is False
    assert pre.why_silent == "prepared only"
    assert pre.issue == dec.issue
    assert pre.question == dec.question
    assert pre.assumed_total == dec.assumed_total
    assert pre.currency == dec.currency
    assert pre.checks == checks(ledger, "none")


@pytest.mark.parametrize(
    "text",
    [
        "that's everything",
        "that's all",
        "that's it",
        "that is all",
        "I think we're done",
        "we're done",
        "let's wrap up",
        "let's wrap this up",
        "goodbye",
        "bye",
        "bye-bye",
        "talk soon",
        "speak soon",
        "have a good day",
        "thanks for your time",
        "I'll let you go",
        "that should be it",
        "nothing else",
        "all set",
        "I'll pay by the 15th. Bye.",
        "Okay, thanks! HAVE A GOOD DAY.",
        "We also noted delivery. Goodbye.",
        "I'm not complaining, we're all set.",
        "No, nothing else.",
        "Great, see you.",
        "See you.",
        "See you soon.",
        "Cheers, bye.",
        "Take care.",
        "Catch you later.",
        "Thanks, that's it from my side.",
        "Perfect, cheers, bye for now",
    ],
)
def test_closing_cue_closing(text: str) -> None:
    assert closing_cue(text) == "closing"


@pytest.mark.parametrize(
    "text",
    [
        "Before we wrap up, what about delivery?",
        "Before I go, can you send the sheet?",
        "Before you go, check freight.",
        "Bye. Actually, can you do 470?",
        "Goodbye, one more thing",
        "That's all, one last thing",
        "All set, just one thing",
        "We're done, what about shipping?",
        "Thanks for your time, oh and send the invoice",
        "Bye-bye, also check lead time",
        "Talk soon, but confirm payment terms",
        "Goodbye, 120 tons",
        "That's everything. Do we have a deal?",
        "That's all, right?",
        "See you. Actually, what about delivery?",
        "Take care, one more thing",
        "Catch you later, 120 tons",
        "Bye for now, but check lead time",
    ],
)
def test_closing_cue_false_goodbye(text: str) -> None:
    assert closing_cue(text) == "false_goodbye"


@pytest.mark.parametrize(
    "text",
    [
        "Is that everything?",
        "That's not everything.",
        "We're not done yet.",
        "The byelaw says so.",
        "We'll drop by tomorrow.",
        "I foresee you needing more.",
        "We can't see you tomorrow.",
        "Are we all set?",
        "Is that all?",
        "That's everything?",
        "That's all?",
        "I don't think we're done.",
        "We're not all set yet.",
        "Can you do $480 per ton?",
        "",
    ],
)
def test_closing_cue_none(text: str) -> None:
    assert closing_cue(text) == "none"


@pytest.mark.parametrize(
    "text",
    [
        "it's fine",
        "that's fine",
        "leave it",
        "we'll sort it out later",
        "we'll confirm later",
        "I'll check later",
        "not now",
        "ignore that",
        "never mind",
        "we'll follow up by email",
        "IT'S FINE, leave it.",
    ],
)
def test_dismisses_true(text: str) -> None:
    assert dismisses(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "That's fine, I accept 120 tons at $490.",
        "What rate?",
        "Leave it at 120 tons.",
        "I'll check later on the 15th.",
        "Okay, let's proceed.",
        "",
    ],
)
def test_dismisses_false(text: str) -> None:
    assert dismisses(text) is False
