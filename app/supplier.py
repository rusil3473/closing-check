"""Simulated supplier for solo demo calls and fixed soundboard lines.

All spoken lines state numbers plainly with digits and units so the text reader
parses them the same way as human speech.
"""
from __future__ import annotations

from app.model import Currency, Extraction, Ledger, Scenario, Utterance

_GOODBYE_PHRASES = (
    "goodbye",
    "bye",
    "that's everything",
    "that's all",
    "talk soon",
)

_PRICE_PUSH_PHRASES = (
    "steep",
    "too high",
    "too much",
    "expensive",
    "better price",
    "better rate",
    "lower",
    "discount",
    "sharpen",
    "come down",
    "best you can do",
    "any flexibility",
    "wiggle room",
    "do better",
)

_DELIVERY_PHRASES = (
    "ship",
    "deliver",
    "delivery",
    "dispatch",
    "lead time",
    "by when",
    "how soon",
    "end of the month",
)

_CATCH_ALL = "Sorry, could you repeat that?"


def _fmt_num(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return f"{value:f}".rstrip("0").rstrip(".")


def _currency_word(currency: Currency) -> str:
    return "dollars" if currency == "USD" else "rupees"


class Supplier:
    def __init__(self, scenario: Scenario) -> None:
        self.scenario = scenario
        self.done: bool = False
        self.offered_price: float | None = None
        self.said_availability: bool = False

    @staticmethod
    def _need(ledger: Ledger) -> float | None:
        """What the buyer wants: their stated request, else the quantity on the table (a question like
        "what can you do on 150 tons?" may leave no request on record)."""
        return ledger.requested_tons if ledger.requested_tons is not None else ledger.quantity.value

    def _is_short(self, ledger: Ledger) -> bool:
        avail = self.scenario.available_tons
        need = self._need(ledger)
        return avail is not None and need is not None and need > avail

    def _reduced_offer_line(self) -> str:
        avail = self.scenario.available_tons
        assert avail is not None
        cur = _currency_word(self.scenario.currency)
        return (
            f"I can offer {_fmt_num(avail)} metric tons at "
            f"{_fmt_num(self.scenario.reduced_price)} {cur} per ton."
        )

    def _availability_line(self) -> str:
        avail = self.scenario.available_tons
        assert avail is not None
        return (
            f"I've just checked our warehouse. We only have "
            f"{_fmt_num(avail)} metric tons available."
        )

    def _over_stock_line(self) -> str:
        avail = self.scenario.available_tons
        assert avail is not None
        cur = _currency_word(self.scenario.currency)
        self.said_availability = True
        self.offered_price = self.scenario.reduced_price
        return (
            f"I'm sorry, we only have {_fmt_num(avail)} metric tons available. "
            f"For {_fmt_num(avail)} metric tons, I can do "
            f"{_fmt_num(self.scenario.reduced_price)} {cur} per ton."
        )

    def _counter_move(self, offer_price: float, ledger: Ledger) -> str:
        cur = _currency_word(self.scenario.currency)
        if offer_price >= self.scenario.floor_price:
            self.offered_price = offer_price
            live = ledger.live_tons()
            if live is not None:
                return (
                    f"Agreed. {_fmt_num(offer_price)} {cur} per ton "
                    f"for {_fmt_num(live)} metric tons."
                )
            return f"Agreed. {_fmt_num(offer_price)} {cur} per ton."
        self.offered_price = self.scenario.floor_price
        return f"The best I can do is {_fmt_num(self.scenario.floor_price)} {cur} per ton."

    def _price_push_move(self) -> str:
        cur = _currency_word(self.scenario.currency)
        if self.offered_price is None:
            return "What quantity are you looking for?"
        if self.offered_price > self.scenario.floor_price:
            self.offered_price = self.scenario.floor_price
            return f"The best I can do is {_fmt_num(self.scenario.floor_price)} {cur} per ton."
        return f"That's already our best rate, {_fmt_num(self.offered_price)} {cur} per ton."

    def _availability_move(self, need: float | None, short: bool, *, with_lead_time: bool) -> str:
        if short:
            self.said_availability = True
            return self._availability_line()
        if need is not None:
            if with_lead_time:
                return (
                    f"Yes, we can deliver the full {_fmt_num(need)} metric tons "
                    "within 3 weeks of the order."
                )
            return f"Yes, we can deliver the full {_fmt_num(need)} metric tons."
        return "How many tons do you need?"

    def _rate_wanted_move(
        self,
        ex: Extraction,
        ledger: Ledger,
        need: float | None,
        short: bool,
    ) -> str:
        cur = _currency_word(self.scenario.currency)
        avail = self.scenario.available_tons
        event_qty = next((e.quantity.tons for e in ex.events if e.quantity is not None), None)
        if need is None and event_qty is None:
            return "What quantity are you looking for?"
        if short and self.said_availability:
            self.offered_price = self.scenario.reduced_price
            return self._reduced_offer_line()
        if self.offered_price is None:
            self.offered_price = self.scenario.list_price
            qty = need if need is not None else event_qty
            assert qty is not None
            return (
                f"For {_fmt_num(qty)} metric tons, I can offer "
                f"{_fmt_num(self.scenario.list_price)} {cur} per ton."
            )
        over_stock_request = avail is not None and any(
            e.act == "request" and e.quantity is not None and e.quantity.tons > avail
            for e in ex.events
        )
        if over_stock_request:
            return self._over_stock_line()
        return f"Our rate is {_fmt_num(self.offered_price)} {cur} per ton."

    def _accept_move(self, ex: Extraction, ledger: Ledger) -> str:
        avail = self.scenario.available_tons
        accepted_qty = next(
            (e.quantity.tons for e in ex.events if e.act == "accept" and e.quantity is not None),
            None,
        )
        if accepted_qty is None:
            accepted_qty = ledger.quantity.value
        if accepted_qty is None:
            accepted_qty = ledger.requested_tons
        if avail is not None and accepted_qty is not None and accepted_qty > avail:
            return self._over_stock_line()
        if ledger.quantity.status == ledger.price.status == "agreed":
            return "Confirmed. Thank you."
        if ledger.quantity.value is not None and ledger.price.value is not None:
            cur = _currency_word(ledger.price.currency or self.scenario.currency)
            self.offered_price = ledger.price.value
            return (
                f"Confirmed: {_fmt_num(ledger.quantity.value)} metric tons at "
                f"{_fmt_num(ledger.price.value)} {cur} per ton."
            )
        return "What quantity are you looking for?"

    def opening(self) -> str:
        return f"Good morning. What quantity of {self.scenario.product} are you looking for?"

    def respond(
        self,
        u: Utterance,
        ex: Extraction,
        ledger: Ledger,
        intent: str | None = None,
    ) -> str | None:
        if self.done or u.speaker != "buyer":
            return None

        acts = {e.act for e in ex.events}
        need = self._need(ledger)
        avail = self.scenario.available_tons
        short = self._is_short(ledger)
        text_low = u.text.lower()

        offer_price: float | None = None
        for e in ex.events:
            if e.act == "offer" and e.speaker == "buyer" and e.price is not None:
                offer_price = e.price.amount

        # Rule-ordering safety: explicit agreed acceptance and over-stock acceptance always win first.
        if "accept" in acts and ledger.quantity.status == ledger.price.status == "agreed":
            return "Confirmed. Thank you."

        if avail is not None and any(
            e.act == "accept" and e.quantity is not None and e.quantity.tons > avail
            for e in ex.events
        ):
            return self._over_stock_line()

        # Intent-driven routing when the AI layer classified the turn.
        if intent is not None:
            if intent == "goodbye":
                self.done = True
                return "Thank you. Goodbye."
            if intent == "accepts":
                return self._accept_move(ex, ledger)
            if intent == "counter_offer":
                if offer_price is not None:
                    return self._counter_move(offer_price, ledger)
                return "What rate did you have in mind, per ton?"
            if intent in ("gives_quantity", "asks_price"):
                return self._rate_wanted_move(ex, ledger, need, short)
            if intent == "asks_availability":
                with_lead = any(phrase in text_low for phrase in _DELIVERY_PHRASES)
                return self._availability_move(need, short, with_lead_time=with_lead)
            if intent == "pushes_price":
                return self._price_push_move()
            if intent == "rejects":
                return self._price_push_move()
            if intent in ("other_question", "small_talk"):
                return _CATCH_ALL

        # Keyword fallback path (when intent is None or unrecognized).
        if any(phrase in text_low for phrase in _GOODBYE_PHRASES):
            self.done = True
            return "Thank you. Goodbye."

        if offer_price is not None:
            return self._counter_move(offer_price, ledger)

        if any(phrase in text_low for phrase in _PRICE_PUSH_PHRASES):
            return self._price_push_move()

        if "ask_availability" in acts:
            return self._availability_move(need, short, with_lead_time=False)

        if any(phrase in text_low for phrase in _DELIVERY_PHRASES):
            return self._availability_move(need, short, with_lead_time=True)

        names_quantity = any(e.act == "offer" and e.quantity is not None for e in ex.events)
        if (names_quantity or "request" in acts or "ask_price" in acts
                or "rate" in text_low or "price" in text_low):
            return self._rate_wanted_move(ex, ledger, need, short)

        return _CATCH_ALL

    def answer_copilot(self, issue: str, ledger: Ledger) -> str | None:
        if issue in ("price_basis_changed", "quantity_not_agreed") and self._is_short(ledger):
            self.said_availability = True
            self.offered_price = self.scenario.reduced_price
            return self._reduced_offer_line()
        cur = _currency_word(self.scenario.currency)
        q, p = ledger.quantity.value, ledger.price.value
        if issue in ("quantity_not_agreed", "price_not_agreed") and q is not None and p is not None:
            # The supplier stands by the terms on the table; the buyer still has to accept them.
            self.offered_price = p
            return f"Yes, {_fmt_num(q)} metric tons at {_fmt_num(p)} {cur} per ton."
        if issue == "price_not_agreed" and self.offered_price is not None:
            return f"Our rate is {_fmt_num(self.offered_price)} {cur} per ton."
        return None


def soundboard_lines(scenario: Scenario) -> list[dict]:
    cur = _currency_word(scenario.currency)
    avail = scenario.available_tons
    supplier = Supplier(scenario)

    lines: list[dict] = [
        {"id": "open", "label": "Open", "text": supplier.opening()},
        {
            "id": "quote",
            "label": "Quote",
            "text": (
                f"For 150 metric tons, I can offer "
                f"{_fmt_num(scenario.list_price)} {cur} per ton."
            ),
        },
    ]
    if avail is not None:
        lines.append({
            "id": "stock",
            "label": "Check stock",
            "text": (
                f"I've just checked our warehouse. We only have "
                f"{_fmt_num(avail)} metric tons available."
            ),
        })
        lines.append({
            "id": "reduced",
            "label": "Reduced offer",
            "text": (
                f"I can offer {_fmt_num(avail)} metric tons at "
                f"{_fmt_num(scenario.reduced_price)} {cur} per ton."
            ),
        })
    lines.extend([
        {
            "id": "floor",
            "label": "Floor price",
            "text": f"The best I can do is {_fmt_num(scenario.floor_price)} {cur} per ton.",
        },
        {
            "id": "expiry",
            "label": "Expiry",
            "text": "That rate is only valid until Friday.",
        },
        {
            "id": "advance",
            "label": "Advance",
            "text": "Only with 50% advance payment.",
        },
        {
            "id": "confirm",
            "label": "Confirm",
            "text": "Confirmed. Thank you.",
        },
        {
            "id": "bye",
            "label": "Goodbye",
            "text": "Thank you. Goodbye.",
        },
    ])
    return lines
