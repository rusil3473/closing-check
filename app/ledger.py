"""Pure commercial ledger fold over extracted TermEvents.

No network, no AI model, no imports from extract.py. A term is agreed only when
one party puts a value forward and the other party explicitly accepts that same
value.
"""
from __future__ import annotations

from typing import Literal, Optional

from app.model import (
    Condition,
    Currency,
    Extraction,
    Ledger,
    Party,
    Previous,
    TermEntry,
    TermEvent,
)

_EXCLUDE_FROM_VERSION = {
    "version": True,
    "quantity": {"evidence"},
    "price": {"evidence"},
}


def _other(speaker: Party) -> Party:
    return "supplier" if speaker == "buyer" else "buyer"


def _add_evidence(entry: TermEntry, utterance_id: str) -> None:
    if utterance_id not in entry.evidence:
        entry.evidence.append(utterance_id)


def _snapshot(ledger: Ledger) -> dict:
    return ledger.model_dump(exclude=_EXCLUDE_FROM_VERSION)


def _put(
    entry: TermEntry,
    value: float,
    by: Party,
    utterance_id: str,
    why: Literal["corrected", "superseded", "countered"],
    tentative: bool = False,
    currency: Optional[Currency] = None,
) -> bool:
    """Put a value on an entry.

    Returns True when the entry's value was set or replaced, False when the
    entry already held the same value (in which case only evidence is added).
    """
    same_currency = currency is None or entry.currency is None or entry.currency == currency
    if entry.value is not None and entry.value == value and same_currency:
        _add_evidence(entry, utterance_id)
        return False

    if entry.value is not None and entry.by is not None:
        entry.previous.append(
            Previous(
                value=entry.value,
                by=entry.by,
                utterance_id=entry.evidence[-1] if entry.evidence else utterance_id,
                why=why,
            )
        )

    entry.value = value
    entry.by = by
    entry.accepted_by = [by]
    entry.tentative = tentative
    entry.status = "proposed"
    if currency is not None:
        entry.currency = currency
    _add_evidence(entry, utterance_id)
    return True


def _recompute_statuses(ledger: Ledger) -> None:
    q = ledger.quantity
    if ledger.available_tons is not None and q.value is not None and q.value > ledger.available_tons:
        q.status = "stale"
    elif "buyer" in q.accepted_by and "supplier" in q.accepted_by:
        q.status = "agreed"
    elif q.value is not None:
        q.status = "proposed"
    else:
        q.status = "open"

    p = ledger.price
    live = ledger.live_tons()
    if p.value is not None and p.basis_tons is not None and live is not None and p.basis_tons != live:
        p.status = "stale"
    elif "buyer" in p.accepted_by and "supplier" in p.accepted_by:
        p.status = "agreed"
    elif p.value is not None:
        p.status = "proposed"
    else:
        p.status = "open"


def _apply_request(ledger: Ledger, event: TermEvent) -> None:
    if event.quantity is None:
        return
    ledger.requested_tons = event.quantity.tons
    _put(
        ledger.quantity,
        event.quantity.tons,
        event.speaker,
        event.utterance_id,
        why="superseded",
        tentative=event.tentative,
    )


def _apply_offer(ledger: Ledger, event: TermEvent) -> None:
    s = event.speaker
    if event.quantity is not None:
        why: Literal["superseded", "countered"] = (
            "superseded" if ledger.quantity.by == s else "countered"
        )
        _put(
            ledger.quantity,
            event.quantity.tons,
            s,
            event.utterance_id,
            why=why,
            tentative=event.tentative,
        )

    if event.price is not None:
        why = "superseded" if ledger.price.by == s else "countered"
        basis: Optional[float]
        if event.price_basis is not None:
            basis = event.price_basis.tons
        elif event.quantity is not None:
            basis = event.quantity.tons
        else:
            basis = ledger.live_tons()

        changed = _put(
            ledger.price,
            event.price.amount,
            s,
            event.utterance_id,
            why=why,
            tentative=event.tentative,
            currency=event.price.currency,
        )
        if changed:
            ledger.price.basis_tons = basis


def _apply_available(ledger: Ledger, event: TermEvent) -> None:
    if event.quantity is None:
        return
    ledger.available_tons = event.quantity.tons


def _apply_accept(ledger: Ledger, event: TermEvent) -> None:
    s = event.speaker
    other = _other(s)
    has_qty = event.quantity is not None
    has_price = event.price is not None

    if event.tentative:
        if has_qty and ledger.quantity.value is not None:
            _add_evidence(ledger.quantity, event.utterance_id)
        if has_price and ledger.price.value is not None:
            _add_evidence(ledger.price, event.utterance_id)
        if not has_qty and not has_price:
            for entry in (ledger.quantity, ledger.price):
                if entry.value is not None and entry.by == other and entry.status == "proposed":
                    _add_evidence(entry, event.utterance_id)
        return

    if has_qty:
        q = ledger.quantity
        assert event.quantity is not None
        if q.value is not None and q.value == event.quantity.tons:
            if s not in q.accepted_by:
                q.accepted_by.append(s)
            _add_evidence(q, event.utterance_id)
        else:
            _put(q, event.quantity.tons, s, event.utterance_id, why="countered", tentative=False)

    if has_price:
        p = ledger.price
        assert event.price is not None
        same_currency = p.currency is None or p.currency == event.price.currency
        if p.value is not None and p.value == event.price.amount and same_currency:
            if s not in p.accepted_by:
                p.accepted_by.append(s)
            _add_evidence(p, event.utterance_id)
        else:
            if event.price_basis is not None:
                basis = event.price_basis.tons
            elif event.quantity is not None:
                basis = event.quantity.tons
            else:
                basis = p.basis_tons
            if _put(
                p,
                event.price.amount,
                s,
                event.utterance_id,
                why="countered",
                tentative=False,
                currency=event.price.currency,
            ):
                p.basis_tons = basis

    if not has_qty and not has_price:
        for entry in (ledger.quantity, ledger.price):
            if entry.value is not None and entry.by == other and entry.status == "proposed":
                if s not in entry.accepted_by:
                    entry.accepted_by.append(s)
                _add_evidence(entry, event.utterance_id)

    for cond in ledger.conditions:
        if not cond.accepted and cond.by == other:
            cond.accepted = True


def _apply_reject(ledger: Ledger, event: TermEvent) -> None:
    s = event.speaker
    other = _other(s)
    has_qty = event.quantity is not None
    has_price = event.price is not None

    if has_qty or has_price:
        if has_qty and ledger.quantity.value is not None:
            assert event.quantity is not None
            if ledger.quantity.value == event.quantity.tons:
                if s in ledger.quantity.accepted_by:
                    ledger.quantity.accepted_by.remove(s)
                _add_evidence(ledger.quantity, event.utterance_id)
        if has_price and ledger.price.value is not None:
            assert event.price is not None
            same_currency = ledger.price.currency is None or ledger.price.currency == event.price.currency
            if ledger.price.value == event.price.amount and same_currency:
                if s in ledger.price.accepted_by:
                    ledger.price.accepted_by.remove(s)
                _add_evidence(ledger.price, event.utterance_id)
    else:
        for entry in (ledger.quantity, ledger.price):
            if entry.value is not None and entry.by == other:
                if s in entry.accepted_by:
                    entry.accepted_by.remove(s)
                _add_evidence(entry, event.utterance_id)


def _apply_correct(ledger: Ledger, event: TermEvent) -> None:
    s = event.speaker
    if event.quantity is not None:
        q = ledger.quantity
        old_value = q.value
        old_by = q.by
        why: Literal["corrected", "countered"] = "corrected" if old_by == s else "countered"
        changed = _put(
            q,
            event.quantity.tons,
            s,
            event.utterance_id,
            why=why,
            tentative=event.tentative,
        )
        if changed and s == "buyer" and old_by == "buyer" and old_value is not None and ledger.requested_tons == old_value:
            ledger.requested_tons = event.quantity.tons
    elif event.price is not None:
        p = ledger.price
        why = "corrected" if p.by == s else "countered"
        changed = _put(
            p,
            event.price.amount,
            s,
            event.utterance_id,
            why=why,
            tentative=event.tentative,
            currency=event.price.currency,
        )
        if changed and event.price_basis is not None:
            p.basis_tons = event.price_basis.tons


def _apply_condition(ledger: Ledger, event: TermEvent) -> None:
    if event.condition is None:
        return
    ledger.conditions.append(
        Condition(
            text=event.condition,
            by=event.speaker,
            utterance_id=event.utterance_id,
        )
    )


def _apply_event(ledger: Ledger, event: TermEvent) -> None:
    act = event.act
    if act == "request":
        _apply_request(ledger, event)
    elif act == "offer":
        _apply_offer(ledger, event)
    elif act == "available":
        _apply_available(ledger, event)
    elif act == "accept":
        _apply_accept(ledger, event)
    elif act == "reject":
        _apply_reject(ledger, event)
    elif act == "correct":
        _apply_correct(ledger, event)
    elif act == "condition":
        _apply_condition(ledger, event)
    elif act == "ask_price" and event.speaker == "buyer" and event.quantity is not None \
            and ledger.requested_tons is None and ledger.quantity.value is None:
        # "What can you do on 150 tons?" states the need as plainly as "We need 150 tons".
        _apply_request(ledger, event)
    # otherwise ask_price, ask_quantity, ask_availability: no change


def _note_offer(offers: dict, event: TermEvent) -> None:
    """Remember the terms of each party's latest offer, including a quantity it repeats from the other side
    ("For 100 tons, I can offer $500" commits the supplier to 100 tons as much as to $500)."""
    terms: dict = {}
    tons = event.quantity or event.price_basis
    if tons is not None:
        terms["quantity"] = (tons.tons, None)
    if event.price is not None:
        terms["price"] = (event.price.amount, event.price.currency)
    if terms:
        offers[event.speaker] = terms


def _accept_offer(ledger: Ledger, offers: dict, event: TermEvent) -> None:
    """Offer and acceptance: accepting the other side's offer agrees every term of that offer that still stands,
    and the offering side is bound by its own offer."""
    other = _other(event.speaker)
    for name, entry in (("quantity", ledger.quantity), ("price", ledger.price)):
        term = offers.get(other, {}).get(name)
        if term is None or entry.value is None or entry.value != term[0] or entry.status == "stale":
            continue
        if term[1] is not None and entry.currency not in (None, term[1]):
            continue
        if event.speaker not in entry.accepted_by:
            continue  # this acceptance did not reach that entry (e.g. it countered it)
        if other not in entry.accepted_by:
            entry.accepted_by.append(other)


def build(extractions: list[Extraction]) -> Ledger:
    """Fold every TermEvent and uncertain phrase into a deterministic Ledger."""
    ledger = Ledger()
    offers: dict = {}
    for extraction in extractions:
        for event in extraction.events:
            before = _snapshot(ledger)
            _apply_event(ledger, event)
            if event.act == "offer":
                _note_offer(offers, event)
            elif event.act == "accept" and not event.tentative:
                _accept_offer(ledger, offers, event)
            _recompute_statuses(ledger)
            if _snapshot(ledger) != before:
                ledger.version += 1
        for phrase in extraction.uncertain:
            before = _snapshot(ledger)
            ledger.uncertain.append(phrase)
            if _snapshot(ledger) != before:
                ledger.version += 1
    return ledger
