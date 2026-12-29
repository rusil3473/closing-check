"""Shared data shapes for the closing check. Every module reads and writes these; change them only here.

Units are fixed so that modules never disagree: quantities are always metric tons, prices are always per metric
ton in the stated currency. Words like "kg" are converted when they are read (see extract.py).
"""
from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

Speaker = Literal["buyer", "supplier", "copilot"]
Party = Literal["buyer", "supplier"]
Currency = Literal["USD", "INR"]


def fmt_tons(tons: float) -> str:
    """120.0 -> "120", 0.5 -> "0.5", 1200 -> "1,200"."""
    return f"{tons:,.0f}" if float(tons).is_integer() else f"{tons:,.2f}".rstrip("0").rstrip(".")


def fmt_money(amount: float, currency: Currency) -> str:
    """(480, "USD") -> "$480", (57600, "USD") -> "$57,600", (480.5, "USD") -> "$480.50", (48000, "INR") -> "₹48,000"."""
    sign = "$" if currency == "USD" else "₹"
    text = f"{amount:,.0f}" if float(amount).is_integer() else f"{amount:,.2f}"
    return ("-" if amount < 0 else "") + sign + text.lstrip("-")


class Utterance(BaseModel):
    """One finished turn of speech, in call order."""
    id: str                          # "u1", "u2", ... in call order
    speaker: Speaker
    text: str                        # the words as heard; an interrupted supplier line holds only the part that was played
    at: float = 0.0                  # seconds since the call started
    interrupted: bool = False


class Quantity(BaseModel):
    tons: float                      # always metric tons
    said: str                        # the words it came from, e.g. "150 metric tons"


class Price(BaseModel):
    amount: float                    # always per metric ton, in `currency`
    currency: Currency
    said: str                        # the words it came from, e.g. "$480 per ton"


Act = Literal[
    "request",           # buyer states the quantity they need: "We need 150 metric tons."
    "offer",             # a value put forward: supplier "I can offer $480 per ton"; buyer counter "Can you do $470?"
    "available",         # supplier states stock or a supply limit: "We only have 120 tons available." Never an agreement.
    "accept",            # explicit acceptance: "I accept", "agreed", "deal", "confirmed", optionally restating values
    "reject",            # explicit refusal: "No, that's too high."
    "correct",           # the speaker replaces their OWN earlier value: "Sorry, I meant 160 tons."
    "condition",         # a condition attached to an offer: "only with 50% advance". Flagged for review, never reasoned about.
    "ask_price",         # "What's your best rate?"
    "ask_quantity",      # "What quantity do you need?"
    "ask_availability",  # "Can you deliver the full quantity?" / "Do you have that in stock?"
]


class TermEvent(BaseModel):
    """One commercial fact read from one clause of one utterance."""
    utterance_id: str
    speaker: Party
    act: Act
    quantity: Optional[Quantity] = None
    price: Optional[Price] = None
    price_basis: Optional[Quantity] = None   # the quantity a price was quoted for, when said in the same utterance
    tentative: bool = False                  # "maybe", "around", "roughly", "could possibly": never confirms anything
    condition: Optional[str] = None          # act == "condition": the words of the condition
    evidence: str                            # the exact words of the clause it came from


class Extraction(BaseModel):
    """Everything read from one utterance."""
    utterance_id: str
    events: List[TermEvent] = Field(default_factory=list)
    uncertain: List[str] = Field(default_factory=list)   # phrases holding a number we refused to read


TermName = Literal["quantity", "price"]
# open: nothing on the table. proposed: one side put a value forward and the other has not accepted it.
# agreed: one side's value explicitly accepted by the other side. stale: it no longer holds; for quantity, the supplier
# said less is available; for price, it was quoted for a different quantity than the one now in play.
TermStatus = Literal["open", "proposed", "agreed", "stale"]


class Previous(BaseModel):
    value: float
    by: Party
    utterance_id: str
    why: Literal["corrected", "superseded", "countered"]


class TermEntry(BaseModel):
    term: TermName
    status: TermStatus = "open"
    value: Optional[float] = None            # tons for quantity; amount per ton for price
    currency: Optional[Currency] = None      # price only
    by: Optional[Party] = None               # who put the current value forward
    basis_tons: Optional[float] = None       # price only: the quantity this price was quoted for
    accepted_by: List[Party] = Field(default_factory=list)
    tentative: bool = False
    evidence: List[str] = Field(default_factory=list)   # ids of utterances that set, changed or accepted the value
    previous: List[Previous] = Field(default_factory=list)


class Condition(BaseModel):
    text: str
    by: Party
    utterance_id: str
    accepted: bool = False                   # the other side explicitly accepted an offer carrying this condition


class Ledger(BaseModel):
    version: int = 0                         # +1 for every event that changed any field below
    requested_tons: Optional[float] = None   # buyer's stated need
    available_tons: Optional[float] = None   # supplier's stated availability (never an agreement)
    quantity: TermEntry = Field(default_factory=lambda: TermEntry(term="quantity"))
    price: TermEntry = Field(default_factory=lambda: TermEntry(term="price"))
    conditions: List[Condition] = Field(default_factory=list)
    uncertain: List[str] = Field(default_factory=list)  # phrases with numbers that were refused, in order

    def live_tons(self) -> Optional[float]:
        """The quantity actually in play: the quantity on the table (else the request), capped by availability."""
        tons = self.quantity.value if self.quantity.value is not None else self.requested_tons
        if tons is None:
            return self.available_tons
        if self.available_tons is not None and self.available_tons < tons:
            return self.available_tons
        return tons

    def confirmed_total(self) -> Optional[float]:
        """Only when quantity and price are both agreed by both sides and the price is not tentative."""
        q, p = self.quantity, self.price
        if q.status == "agreed" and p.status == "agreed" and q.value is not None and p.value is not None \
                and not q.tentative and not p.tentative:
            return q.value * p.value
        return None

    def assumed_total(self) -> Optional[float]:
        """The order a buyer would carry forward if they hung up now: whatever price is on the table, whatever its
        status, times the live quantity. This is the counterfactual shown beside the intervention, never a saving."""
        tons = self.live_tons()
        if tons is None or self.price.value is None:
            return None
        return tons * self.price.value


class Check(BaseModel):
    """One line of the decision inspector: a deterministic fact from the ledger, never model reasoning."""
    label: str                               # "Closing intent detected", "Original quote applies to 150 MT"
    ok: bool


Issue = Literal["price_basis_changed", "quantity_not_agreed", "price_not_agreed", "condition_open"]
Cue = Literal["closing", "false_goodbye", "none"]


class Decision(BaseModel):
    """What the closing check decided after one finished buyer turn."""
    utterance_id: str
    cue: Cue
    speak: bool
    issue: Optional[Issue] = None
    question: Optional[str] = None           # the exact words to say when speak is True
    checks: List[Check] = Field(default_factory=list)
    assumed_total: Optional[float] = None    # ledger.assumed_total() at this moment
    currency: Optional[Currency] = None
    why_silent: Optional[str] = None         # when speak is False: "not a closing turn", "all terms agreed", ...


class Scenario(BaseModel):
    """The supplier's hidden hand, chosen before the call (the judge's blind challenge). Only supplier.py may read it:
    the ledger and the closing check never see it, so every intervention comes from what was said."""
    product: str = "steel"
    currency: Currency = "USD"
    list_price: float = 480                  # first rate per ton
    available_tons: Optional[float] = 120    # None: the supplier can supply any quantity
    reduced_price: float = 490               # rate per ton offered when only part of the quantity can be supplied
    floor_price: float = 470                 # lowest rate per ton the supplier accepts on a counter-offer


class Say(BaseModel):
    """A line the call should speak next."""
    role: Literal["copilot", "supplier"]
    text: str
    interruptible: bool = True


class NoteTerm(BaseModel):
    label: str                               # "Quantity", "Unit price", "Requested", "Available", "Total"
    value: str                               # "120 MT", "$490 / MT", "$58,800"
    status: str                              # "Agreed by both", "Offered by supplier, not accepted", ...
    quote: str = ""                          # the exact words that last set or accepted it
    at: Optional[float] = None               # seconds into the call of that quote


class CallNotes(BaseModel):
    call_id: str
    ledger_version: int
    outcome: Literal["agreed", "open_items"]
    terms: List[NoteTerm] = Field(default_factory=list)
    open_items: List[str] = Field(default_factory=list)
    conditions: List[str] = Field(default_factory=list)
    uncertain: List[str] = Field(default_factory=list)
    currency: Optional[Currency] = None
    assumed_total: Optional[float] = None    # from the first intervention, if there was one
    confirmed_total: Optional[float] = None
    discrepancy: Optional[float] = None      # confirmed - assumed, when both exist; "exposed", never "saved"
    intervention: Optional[str] = None       # the question the copilot asked, if any
    label: str = "Subject to contract. Draft notes for review, not a binding record."


class EmailDraft(BaseModel):
    kind: Literal["approval_request", "open_items"]
    subject: str
    body: str
    ledger_version: int                      # the draft is valid only while the ledger still has this version
