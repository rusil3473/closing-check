"""Context-free speech-to-terms extractor for a single call utterance."""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

from app.model import Currency, Extraction, Price, Quantity, TermEvent, Utterance
from app.numbers import parse_number, words_to_digits

_NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_KG_UNITS = r"kilograms?|kilos?|kgs?"
_TON_UNITS = r"metric\s+tonnes?|metric\s+tons?|tonnes?|tons?|MT|t"
_UNIT_ALT = rf"metric\s+tonnes?|metric\s+tons?|tonnes?|tons?|MT|{_KG_UNITS}|t"
_CURR_WORD = r"dollars?|rupees?|USD|INR"
_CURR_PRE = r"\$|₹|Rs\.?\s*|INR\s*|USD\s*"
_PER_TON_UNIT = r"metric\s+tonnes?|metric\s+tons?|tonnes?|tons?|MT|t"
_PER_KG_UNIT = _KG_UNITS
_PER_UNIT_SUFFIX = rf"(?:\s*(?:per\s+|a\s+|/\s*)(?P<per>{_PER_TON_UNIT}|{_PER_KG_UNIT})\b)?"

_QTY_RE = re.compile(
    rf"(?<![\$₹\w.])(?P<num>{_NUM})\s*(?P<unit>{_UNIT_ALT})\b",
    re.IGNORECASE,
)

# Match currency-prefixed or currency-suffixed amounts with optional per-unit tail.
_PRICE_RE = re.compile(
    rf"(?:(?<!\w)(?P<pre>₹|Rs\.?\s*|INR\s*|\$|USD\s*)(?P<num1>{_NUM}){_PER_UNIT_SUFFIX}"
    rf"|(?<![\$₹\w.])(?P<num2>{_NUM})\s*(?P<suf>dollars?|rupees?|USD|INR)\b"
    rf"(?:\s*(?:per\s+|a\s+|/\s*)(?P<per2>{_PER_TON_UNIT}|{_PER_KG_UNIT})\b)?)",
    re.IGNORECASE,
)

_UNIT_OR_CURR_TAIL = (
    rf"(?:\s*(?:{_CURR_WORD}|{_UNIT_ALT})\b)?"
    rf"(?:\s*(?:per\s+|a\s+|/\s*)(?:{_PER_TON_UNIT}|{_PER_KG_UNIT})\b)?"
)

_RANGE_RE = re.compile(
    rf"(?:\bbetween\s+(?:{_CURR_PRE})?{_NUM}(?:\s*(?:{_CURR_WORD}|{_UNIT_ALT})\b)?\s+and\s+(?:{_CURR_PRE})?{_NUM}"
    rf"|(?:{_CURR_PRE})?{_NUM}(?:\s*(?:{_CURR_WORD}|{_UNIT_ALT})\b)?\s+(?:to|or)\s+(?:{_CURR_PRE})?{_NUM})"
    rf"{_UNIT_OR_CURR_TAIL}",
    re.IGNORECASE,
)

# Two consecutive separate numbers (e.g. "one twenty" -> "1 20", "four ninety" -> "4 90").
_SHORTHAND_RE = re.compile(
    rf"(?<![\w.])\d+(?:\.\d+)?\s+\d+(?:\.\d+)?(?!\w){_UNIT_OR_CURR_TAIL}",
    re.IGNORECASE,
)

_BARE_NUMBER_RE = re.compile(
    rf"(?<![\w.$₹]){_NUM}(?!\w|%|\s*(?:minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?|am|pm|o'clock)\b)",
    re.IGNORECASE,
)

_COMMERCIAL_BARE_CUE_RE = re.compile(
    r"\b(?:do|at|rate|price|offer|quote|accept|deal|go\s+with|take|for|per|"
    r"metric\s+tonnes?|metric\s+tons?|tonnes?|tons?|dollars?|rupees?|volume)\b",
    re.IGNORECASE,
)

_TOTAL_RE = re.compile(
    r"\b(?:in\s+total|total|overall|altogether|for\s+everything)\b",
    re.IGNORECASE,
)

_TENTATIVE_RE = re.compile(
    r"\b(?:maybe|about|around|roughly|approximately|or\s+so|possibly|probably|might|"
    r"i\s+think\s+we\s+could|we\s+could\s+probably)\b|-ish\b",
    re.IGNORECASE,
)

_CORRECT_MARKER_RE = re.compile(
    r"\b(?:sorry\s*,\s*i\s+meant|i\s+meant|i\s+mean|correction|make\s+that|actually\s*,\s*make\s+it)\b",
    re.IGNORECASE,
)

_CORRECT_NOT_XY_RE = re.compile(
    rf"\bnot\s+(?:{_CURR_PRE})?{_NUM}(?:\s*(?:{_UNIT_ALT}|{_CURR_WORD})\b)?\s*,\s*"
    rf"(?:(?:make\s+(?:it|that)|i\s+mean|i\s+meant)\s+)?(?:{_CURR_PRE})?{_NUM}",
    re.IGNORECASE,
)

_CONDITION_RE = re.compile(
    r"\b(?:only\s+with|only\s+if|provided\s+that|provided|subject\s+to|"
    r"on\s+condition(?:\s+that)?|as\s+long\s+as|if\s+you)\b.*",
    re.IGNORECASE,
)

_REJECT_RE = re.compile(
    r"\b(?:too\s+high|can't\s+accept|cannot\s+accept|won't\s+accept|will\s+not\s+accept|"
    r"don't\s+accept|do\s+not\s+accept|not\s+acceptable|not\s+agreed|no\s+deal|"
    r"can't\s+agree|cannot\s+agree|don't\s+agree|do\s+not\s+agree|"
    r"we\s+can't\s+do\s+that|we\s+cannot\s+do\s+that|i\s+reject|we\s+reject)\b",
    re.IGNORECASE,
)

_AGREE_REMARK_RE = re.compile(
    r"\b(?:i|we)\s+agree\s+(?:that|it's|it\s+is|with\s+you\s+that)\b",
    re.IGNORECASE,
)

_ACCEPT_RE = re.compile(
    r"\b(?:i\s+accept|we\s+accept|accepted|agreed|i\s+agree|we\s+agree|"
    r"it's\s+a\s+deal|deal|confirmed|i\s+confirm|we\s+confirm|"
    r"we'll\s+take\s+it|we\s+will\s+take\s+it|let's\s+go\s+with|we'll\s+go\s+with|"
    r"that\s+works\s+for\s+us|let's\s+do\s+that)\b",
    re.IGNORECASE,
)

_AVAILABLE_RE = re.compile(
    r"\b(?:available|in\s+stock|we\s+only\s+have|we\s+have\s+only|only\s+have|"
    r"can\s+only\s+supply|can\s+supply\s+only|can\s+only\s+deliver|"
    r"maximum\s+we\s+can|up\s+to|stock\s+of)\b",
    re.IGNORECASE,
)

_ASK_AVAIL_RE = re.compile(
    r"\b(?:can\s+you\s+deliver\s+the\s+full|can\s+you\s+supply\s+the\s+full|"
    r"do\s+you\s+have|is\s+that\s+available|in\s+stock|"
    r"how\s+much\s+is\s+available|how\s+much\s+do\s+you\s+have|"
    r"can\s+you\s+deliver|can\s+you\s+supply)\b",
    re.IGNORECASE,
)

_ASK_PRICE_RE = re.compile(
    r"\b(?:best\s+rate|your\s+price|the\s+price|your\s+rate|what\s+rate|"
    r"how\s+much\s+per\s+(?:metric\s+ton|ton|tonne|mt|kg|kilo)|"
    r"how\s+much\s+a\s+(?:ton|tonne|kilo)|"
    r"your\s+quote|best\s+price|price\s+per\s+ton|rate\s+per\s+ton|"
    r"what\s+(?:is|'s)\s+(?:your|the)\s+(?:best\s+)?(?:rate|price|quote)|"
    r"quote\s+for|price\s+for|rate\s+for|"
    r"what\s+(?:can|could|would)\s+you\s+(?:do|offer|quote|charge)|how\s+much\s+for)\b",
    re.IGNORECASE,
)

_ASK_QTY_RE = re.compile(
    rf"\b(?:what\s+quantity|how\s+many\s+(?:{_UNIT_ALT})|"
    r"how\s+much\s+do\s+you\s+need|how\s+much\s+steel)\b",
    re.IGNORECASE,
)

_QUESTION_START_RE = re.compile(
    r"^\s*(?:what|what's|whats|how|can|could|would|will|do|does|is|are)\b",
    re.IGNORECASE,
)

_KG_SET = frozenset({"kg", "kgs", "kilo", "kilos", "kilogram", "kilograms"})


def _split_clauses(text: str) -> List[str]:
    """Split text on ., ?, !, ; without splitting decimal numbers or 'Rs.'."""
    clauses: List[str] = []
    start = 0
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch in "?;!":
            clause = text[start : i + 1].strip()
            if clause:
                clauses.append(clause)
            start = i + 1
        elif ch == ".":
            prev_is_digit = i > 0 and text[i - 1].isdigit()
            next_is_digit = i + 1 < n and text[i + 1].isdigit()
            is_rs = i >= 2 and text[i - 2 : i].lower() == "rs" and (i == 2 or not text[i - 3].isalpha())
            if not (prev_is_digit and next_is_digit) and not is_rs:
                clause = text[start : i + 1].strip()
                if clause:
                    clauses.append(clause)
                start = i + 1
        i += 1
    tail = text[start:].strip()
    if tail:
        clauses.append(tail)
    return clauses


def _overlaps(span: Tuple[int, int], blocked: List[Tuple[int, int]]) -> bool:
    s, e = span
    return any(s < be and bs < e for bs, be in blocked)


def _find_uncertain_spans(clause: str) -> List[Tuple[int, int]]:
    spans: List[Tuple[int, int]] = []
    for regex in (_RANGE_RE, _SHORTHAND_RE):
        for m in regex.finditer(clause):
            spans.append(m.span())
    return spans


def _extract_quantities(clause: str, blocked: List[Tuple[int, int]]) -> Tuple[List[Quantity], List[Tuple[int, int]]]:
    result: List[Quantity] = []
    spans: List[Tuple[int, int]] = []
    for m in _QTY_RE.finditer(clause):
        if _overlaps(m.span(), blocked):
            continue
        val = parse_number(m.group("num"))
        if val is None:
            continue
        unit = m.group("unit").lower()
        tons = val / 1000.0 if unit in _KG_SET else val
        result.append(Quantity(tons=tons, said=m.group(0).strip()))
        spans.append(m.span())
    return result, spans


def _currency_from_marker(marker: str) -> Currency:
    low = marker.strip().lower()
    if low.startswith(("₹", "rs", "inr", "rupee")):
        return "INR"
    return "USD"


def _extract_prices(clause: str, blocked: List[Tuple[int, int]]) -> Tuple[List[Price], List[Tuple[int, int]], bool]:
    """Return (prices, spans, rejected_as_total)."""
    is_total_clause = bool(_TOTAL_RE.search(clause))
    prices: List[Price] = []
    spans: List[Tuple[int, int]] = []
    rejected_total = False
    for m in _PRICE_RE.finditer(clause):
        if _overlaps(m.span(), blocked):
            continue
        if m.group("pre") is not None:
            marker = m.group("pre")
            num_str = m.group("num1")
            per_unit = m.group("per")
        else:
            marker = m.group("suf")
            num_str = m.group("num2")
            per_unit = m.group("per2")
        val = parse_number(num_str)
        if val is None:
            continue
        if per_unit is None and is_total_clause:
            rejected_total = True
            continue
        if per_unit is not None and per_unit.lower() in _KG_SET:
            val *= 1000.0
        currency = _currency_from_marker(marker)
        prices.append(Price(amount=val, currency=currency, said=m.group(0).strip()))
        spans.append(m.span())
    return prices, spans, rejected_total


def _find_bare_numbers(clause: str, covered: List[Tuple[int, int]]) -> List[float]:
    values: List[float] = []
    for m in _BARE_NUMBER_RE.finditer(clause):
        if _overlaps(m.span(), covered):
            continue
        val = parse_number(m.group(0))
        if val is not None:
            values.append(val)
    return values


def _is_acceptance(clause: str) -> bool:
    if clause.endswith("?"):
        return False
    cleaned = _AGREE_REMARK_RE.sub("", clause)
    return bool(_ACCEPT_RE.search(cleaned))


def _price_basis(qty: Optional[Quantity], price: Optional[Price]) -> Optional[Quantity]:
    return qty if (qty is not None and price is not None) else None


def extract(u: Utterance) -> Extraction:
    """Read one utterance on its own and return extracted term events and uncertain phrases."""
    if u.speaker == "copilot":
        return Extraction(utterance_id=u.id)

    speaker = u.speaker
    normalized = words_to_digits(u.text)
    events: List[TermEvent] = []
    uncertain: List[str] = []

    for clause in _split_clauses(normalized):
        blocked = _find_uncertain_spans(clause)
        clause_uncertain = bool(blocked)

        quantities, qty_spans = _extract_quantities(clause, blocked)
        prices, price_spans, rejected_total = _extract_prices(clause, blocked)
        if rejected_total:
            clause_uncertain = True

        bare_numbers = _find_bare_numbers(clause, qty_spans + price_spans)
        is_correction = bool(_CORRECT_MARKER_RE.search(clause) or _CORRECT_NOT_XY_RE.search(clause))

        # Flag bare numbers >= 10 in commercial clauses (corrections handle their own bare-number check).
        if (
            not is_correction
            and any(n >= 10 for n in bare_numbers)
            and _COMMERCIAL_BARE_CUE_RE.search(clause)
        ):
            clause_uncertain = True

        if clause_uncertain:
            uncertain.append(clause)

        tentative = bool(_TENTATIVE_RE.search(clause))
        is_question = clause.endswith("?") or bool(_QUESTION_START_RE.match(clause))

        # 1. Correction: overrides every other act in the clause.
        if is_correction:
            q = quantities[-1] if quantities else None
            p = prices[-1] if prices else None
            if q is not None or p is not None:
                events.append(
                    TermEvent(
                        utterance_id=u.id,
                        speaker=speaker,
                        act="correct",
                        quantity=q,
                        price=p,
                        price_basis=_price_basis(q, p),
                        tentative=tentative,
                        evidence=clause,
                    )
                )
            elif not clause_uncertain and bare_numbers:
                uncertain.append(clause)
            continue

        # 2. Condition: emitted alongside other acts, except it blocks accept.
        cond_match = _CONDITION_RE.search(clause)
        cond_event: Optional[TermEvent] = None
        if cond_match:
            cond_text = cond_match.group(0).strip().rstrip(".,;!")
            cond_event = TermEvent(
                utterance_id=u.id,
                speaker=speaker,
                act="condition",
                tentative=tentative,
                condition=cond_text,
                evidence=clause,
            )

        qty = quantities[-1] if quantities else None
        price = prices[-1] if prices else None
        basis = _price_basis(qty, price)

        primary: Optional[TermEvent] = None

        # 3. Reject (before accept so "can't accept" / "not agreed" / "no deal" classify as reject).
        if _REJECT_RE.search(clause):
            primary = TermEvent(
                utterance_id=u.id,
                speaker=speaker,
                act="reject",
                quantity=qty,
                price=price,
                price_basis=basis,
                tentative=tentative,
                evidence=clause,
            )
        # 4. Available (supplier only, with a quantity; never also offer or accept).
        elif speaker == "supplier" and qty is not None and not is_question and _AVAILABLE_RE.search(clause):
            primary = TermEvent(
                utterance_id=u.id,
                speaker=speaker,
                act="available",
                quantity=qty,
                tentative=tentative,
                evidence=clause,
            )
        # 5. Accept (suppressed on conditional acceptance, questions, remarks, or any unread number).
        elif _is_acceptance(clause):
            if clause_uncertain or bare_numbers:
                if not clause_uncertain:
                    uncertain.append(clause)
            elif cond_event is None:
                primary = TermEvent(
                    utterance_id=u.id,
                    speaker=speaker,
                    act="accept",
                    quantity=qty,
                    price=price,
                    price_basis=basis,
                    tentative=tentative,
                    evidence=clause,
                )
        # 6. Questions about availability, price, or quantity.
        elif is_question and _ASK_AVAIL_RE.search(clause):
            primary = TermEvent(
                utterance_id=u.id,
                speaker=speaker,
                act="ask_availability",
                quantity=qty,
                tentative=tentative,
                evidence=clause,
            )
        elif is_question and _ASK_PRICE_RE.search(clause):
            primary = TermEvent(
                utterance_id=u.id,
                speaker=speaker,
                act="ask_price",
                quantity=qty,
                tentative=tentative,
                evidence=clause,
            )
        elif is_question and _ASK_QTY_RE.search(clause):
            primary = TermEvent(
                utterance_id=u.id,
                speaker=speaker,
                act="ask_quantity",
                tentative=tentative,
                evidence=clause,
            )
        # 7. Request (buyer stating a quantity, not a question or price offer).
        elif speaker == "buyer" and qty is not None and price is None and not is_question:
            primary = TermEvent(
                utterance_id=u.id,
                speaker=speaker,
                act="request",
                quantity=qty,
                tentative=tentative,
                evidence=clause,
            )
        # 8. Offer (any remaining clause carrying a price or quantity).
        elif price is not None or qty is not None:
            primary = TermEvent(
                utterance_id=u.id,
                speaker=speaker,
                act="offer",
                quantity=qty,
                price=price,
                price_basis=basis,
                tentative=tentative,
                evidence=clause,
            )

        if primary is not None:
            events.append(primary)
        if cond_event is not None:
            events.append(cond_event)

    return Extraction(utterance_id=u.id, events=events, uncertain=uncertain)
