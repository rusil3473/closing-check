"""Deterministic call notes and email drafts produced from the ledger."""
from __future__ import annotations

from app.model import (
    CallNotes,
    Currency,
    Decision,
    EmailDraft,
    Ledger,
    NoteTerm,
    TermEntry,
    Utterance,
    fmt_money,
    fmt_tons,
)


def _evidence_quote(entry: TermEntry, by_id: dict[str, Utterance]) -> tuple[str, float | None]:
    if not entry.evidence:
        return "", None
    utt = by_id.get(entry.evidence[-1])
    if utt is None:
        return "", None
    return utt.text, utt.at


def _quantity_status(ledger: Ledger) -> str:
    q = ledger.quantity
    if q.status == "agreed":
        base = "Agreed by both"
    elif q.status == "proposed":
        base = f"Proposed by {q.by}, not accepted"
    elif q.status == "stale":
        if ledger.available_tons is not None:
            base = f"Stale: only {fmt_tons(ledger.available_tons)} MT available"
        else:
            base = "Stale"
    else:
        base = "Open"
    if q.tentative:
        return f"{base} (tentative)"
    return base


def _price_status(ledger: Ledger) -> str:
    p = ledger.price
    if p.status == "agreed":
        return "Agreed by both"
    if p.status == "proposed":
        return f"Offered by {p.by}, not accepted"
    if p.status == "stale":
        basis = p.basis_tons if p.basis_tons is not None else ledger.requested_tons
        if basis is not None:
            return f"Stale: quoted for {fmt_tons(basis)} MT"
        return "Stale"
    return "Open"


def notes(
    call_id: str,
    ledger: Ledger,
    transcript: list[Utterance],
    decisions: list[Decision],
) -> CallNotes:
    currency: Currency | None = ledger.price.currency
    fmt_cur: Currency = currency or "USD"
    confirmed = ledger.confirmed_total()
    outcome = (
        "agreed"
        if confirmed is not None and all(c.accepted for c in ledger.conditions)
        else "open_items"
    )

    intervention: str | None = None
    assumed_total: float | None = None
    for d in decisions:
        if d.speak:
            intervention = d.question
            assumed_total = d.assumed_total
            break

    discrepancy = (
        confirmed - assumed_total
        if confirmed is not None and assumed_total is not None
        else None
    )

    by_id = {u.id: u for u in transcript}
    terms: list[NoteTerm] = []

    if ledger.requested_tons is not None:
        terms.append(NoteTerm(
            label="Requested",
            value=f"{fmt_tons(ledger.requested_tons)} MT",
            status="Buyer's stated need",
        ))

    if ledger.available_tons is not None:
        terms.append(NoteTerm(
            label="Available",
            value=f"{fmt_tons(ledger.available_tons)} MT",
            status="Supplier's stated stock",
        ))

    q_status = _quantity_status(ledger)
    if ledger.quantity.value is not None:
        q_quote, q_at = _evidence_quote(ledger.quantity, by_id)
        terms.append(NoteTerm(
            label="Quantity",
            value=f"{fmt_tons(ledger.quantity.value)} MT",
            status=q_status,
            quote=q_quote,
            at=q_at,
        ))

    p_status = _price_status(ledger)
    if ledger.price.value is not None:
        p_quote, p_at = _evidence_quote(ledger.price, by_id)
        terms.append(NoteTerm(
            label="Unit price",
            value=f"{fmt_money(ledger.price.value, fmt_cur)} / MT",
            status=p_status,
            quote=p_quote,
            at=p_at,
        ))

    if confirmed is not None:
        terms.append(NoteTerm(
            label="Total",
            value=fmt_money(confirmed, fmt_cur),
            status="Confirmed",
        ))
    elif ledger.assumed_total() is not None:
        # The order as it stands now, not the figure from the moment the copilot spoke.
        terms.append(NoteTerm(
            label="Total",
            value=fmt_money(ledger.assumed_total(), fmt_cur),
            status="Not confirmed: the terms as they stand",
        ))

    open_items: list[str] = []
    if ledger.quantity.status != "agreed":
        open_items.append(f"Quantity not agreed: {q_status}")
    if ledger.price.status != "agreed":
        open_items.append(f"Unit price not agreed: {p_status}")
    for c in ledger.conditions:
        if not c.accepted:
            open_items.append(f"Condition not accepted: {c.text}")

    conditions = [
        f"{c.by.capitalize()}: {c.text} ({'accepted' if c.accepted else 'not accepted'})"
        for c in ledger.conditions
    ]
    uncertain = [f'Number not read: "{phrase}"' for phrase in ledger.uncertain]

    return CallNotes(
        call_id=call_id,
        ledger_version=ledger.version,
        outcome=outcome,
        terms=terms,
        open_items=open_items,
        conditions=conditions,
        uncertain=uncertain,
        currency=currency,
        assumed_total=assumed_total,
        confirmed_total=confirmed,
        discrepancy=discrepancy,
        intervention=intervention,
    )


def email(notes: CallNotes, ledger: Ledger, product: str = "steel") -> EmailDraft:
    cur: Currency = notes.currency or ledger.price.currency or "USD"

    if notes.outcome == "agreed":
        assert ledger.quantity.value is not None
        assert ledger.price.value is not None
        assert notes.confirmed_total is not None
        qty = fmt_tons(ledger.quantity.value)
        price = fmt_money(ledger.price.value, cur)
        confirmed = fmt_money(notes.confirmed_total, cur)
        subject = f"Approval needed: {qty} MT {product} at {price} / MT"
        lines = [
            "Hello,",
            "",
            "Please approve this purchase agreed on the supplier call:",
            f"- Quantity: {qty} MT",
            f"- Unit price: {price} / MT",
            f"- Total: {confirmed}",
        ]
        if ledger.price.previous and ledger.price.previous[-1].value != ledger.price.value:
            old_money = fmt_money(ledger.price.previous[-1].value, cur)
            old_basis_val = (
                ledger.requested_tons
                if ledger.requested_tons is not None
                else ledger.price.basis_tons
            )
            old_basis = fmt_tons(old_basis_val) if old_basis_val is not None else "unknown"
            lines.append(
                f"- Note: the rate first quoted ({old_money} / MT) applied to {old_basis} MT; "
                f"the confirmed rate is {price} / MT."
            )
        if notes.discrepancy:
            lines.append(
                f"- Difference from the first assumption: {fmt_money(notes.discrepancy, cur)}"
            )
        lines.extend([
            "",
            "Reply APPROVE, or reply with changes.",
            "",
            notes.label,
        ])
        return EmailDraft(
            kind="approval_request",
            subject=subject,
            body="\n".join(lines),
            ledger_version=notes.ledger_version,
        )

    subject = f"Open items from supplier call: {product}"
    lines = [
        "Hello,",
        "",
        "These points were not settled on the call:",
    ]
    lines.extend(f"- {item}" for item in notes.open_items)
    lines.extend([
        "",
        "Please confirm them in writing before any order is placed.",
        "",
        notes.label,
    ])
    return EmailDraft(
        kind="open_items",
        subject=subject,
        body="\n".join(lines),
        ledger_version=notes.ledger_version,
    )
