"""AI-assisted fallback extractor with strict code-level grounding checks."""
from __future__ import annotations

import json
import math
import re
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Set, Tuple, get_args

from app.extract import extract
from app.model import Act, Currency, Extraction, Price, Quantity, TermEvent, Utterance
from app.numbers import words_to_digits

if TYPE_CHECKING:
    from app.llm import LLM

_ACTS: List[str] = list(get_args(Act))
_ACT_SET = frozenset(_ACTS)
_KEEP_RULE_ACTS = frozenset({"correct", "reject", "condition"})

_NUMBER_TOKEN_RE = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
_NORM_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?|[a-z]+")
_PLAIN_NUM_RE = re.compile(r"^\d+(?:\.\d+)?$")

_ACCEPT_LIKE_RE = re.compile(
    r"\b(?:ok|okay|fine|go\s+ahead|done|put\s+me\s+down|book\s+it|lock\s+it\s+in|"
    r"works|sounds\s+good|yes|yeah|sure)\b",
    re.IGNORECASE,
)

_ACCEPT_PHRASE_RE = re.compile(
    r"\b(?:put\s+me\s+down|book\s+it|book\s+that|lock\s+it\s+in|lock\s+that\s+in|"
    r"go\s+ahead|let['\u2019]s\s+do\s+it|let['\u2019]s\s+do\s+that|"
    r"we['\u2019]ll\s+take\s+it|i['\u2019]ll\s+take\s+it|we['\u2019]ll\s+take\s+that|"
    r"works\s+for\s+me|works\s+for\s+us|that\s+works|"
    r"done\s+deal|you['\u2019]ve\s+got\s+a\s+deal|sold|count\s+me\s+in|"
    r"ship\s+it|sign\s+me\s+up|go\s+for\s+it|"
    r"let['\u2019]s\s+proceed|proceed\s+with\s+that|deal)\b",
    re.IGNORECASE,
)

_NEGATION_RE = re.compile(
    r"\bnot\b|n['\u2019]t|\bno\s+deal\b|\bcannot\b",
    re.IGNORECASE,
)

_USD_RE = re.compile(r"\bdollars?\b|\$|\busd\b", re.IGNORECASE)
_INR_RE = re.compile(r"\brupees?\b|\brs\.?(?!\w)|₹|\binr\b", re.IGNORECASE)

_PLAIN_ACK_WORDS = frozenset(
    {
        "ok",
        "okay",
        "yes",
        "yeah",
        "sure",
        "fine",
        "thanks",
        "thank",
        "you",
        "sounds",
        "good",
        "great",
        "alright",
        "right",
    }
)

_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "events": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "act": {"type": "string", "enum": _ACTS},
                    "quantity_tons": {"type": ["number", "null"]},
                    "price_amount": {"type": ["number", "null"]},
                    "currency": {"type": ["string", "null"], "enum": ["USD", "INR", None]},
                    "price_per": {"type": ["string", "null"], "enum": ["ton", "kg", None]},
                    "price_basis_tons": {"type": ["number", "null"]},
                    "tentative": {"type": "boolean"},
                    "condition": {"type": ["string", "null"]},
                    "quote": {"type": "string"},
                },
                "required": [
                    "act",
                    "quantity_tons",
                    "price_amount",
                    "currency",
                    "price_per",
                    "price_basis_tons",
                    "tentative",
                    "condition",
                    "quote",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["events"],
    "additionalProperties": False,
}

_ACT_DEFINITIONS = """Acts:
- request: buyer states the quantity they need: "We need 150 metric tons."
- offer: a value put forward: supplier "I can offer $480 per ton"; buyer counter "Can you do $470?"
- available: supplier states stock or a supply limit: "We only have 120 tons available." Never an agreement.
- accept: explicit acceptance: "I accept", "agreed", "deal", "confirmed", optionally restating values
- reject: explicit refusal: "No, that's too high."
- correct: the speaker replaces their OWN earlier value: "Sorry, I meant 160 tons."
- condition: a condition attached to an offer: "only with 50% advance". Flagged for review, never reasoned about.
- ask_price: "What's your best rate?"
- ask_quantity: "What quantity do you need?"
- ask_availability: "Can you deliver the full quantity?" / "Do you have that in stock?" """


def _normalize(text: str) -> str:
    """Lowercase, convert number words to digits, strip punctuation, collapse spaces."""
    s = words_to_digits(text).lower()
    # Remove thousands commas inside numbers so "1,200" matches "1200".
    s = re.sub(r"(?<=\d),(?=\d)", "", s)
    # Strip punctuation while keeping decimal dots between digits.
    s = re.sub(r"(?<!\d)\.(?!\d)|[^\w.\s]|_", " ", s)
    return " ".join(s.split())


def _is_shorthand_pair(first: float, second: float) -> bool:
    return (
        first.is_integer()
        and second.is_integer()
        and 1 <= int(first) <= 9
        and 10 <= int(second) <= 99
    )


def _extract_grounded_numbers(norm_text: str) -> Set[float]:
    """Extract all numbers from normalised text, including spoken shorthand pairs."""
    tokens = _NORM_TOKEN_RE.findall(norm_text)
    nums: Set[float] = set()
    parsed: List[Optional[float]] = []
    for tok in tokens:
        if _PLAIN_NUM_RE.match(tok):
            val = float(tok)
            nums.add(val)
            parsed.append(val)
        else:
            parsed.append(None)

    for i in range(len(parsed) - 1):
        a, b = parsed[i], parsed[i + 1]
        if a is not None and b is not None and _is_shorthand_pair(a, b):
            nums.add(a * 100.0 + b)

    return nums


def _has_number(value: float, pool: Set[float]) -> bool:
    return any(math.isclose(value, p, rel_tol=0.0, abs_tol=1e-6) for p in pool)


def _as_positive_float(raw: Any) -> Optional[float]:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    val = float(raw)
    if not math.isfinite(val) or val <= 0:
        return None
    return val


def _currency_from_text(text: str) -> Optional[Currency]:
    has_usd = bool(_USD_RE.search(text))
    has_inr = bool(_INR_RE.search(text))
    if has_usd and not has_inr:
        return "USD"
    if has_inr and not has_usd:
        return "INR"
    return None


def _infer_currency(u: Utterance, amount: float, context: List[Utterance]) -> Optional[Currency]:
    direct = _currency_from_text(u.text)
    if direct is not None:
        return direct
    for prev in reversed(context):
        ext = extract(prev)
        for ev in ext.events:
            if ev.price is not None and math.isclose(ev.price.amount, amount, rel_tol=0.0, abs_tol=1e-6):
                return ev.price.currency
    return None


def _build_system_prompt(u: Utterance, context: List[Utterance]) -> str:
    ctx_lines = [f"- {c.speaker}: {c.text}" for c in context[-6:]]
    ctx_block = "\n".join(ctx_lines) if ctx_lines else "(none)"
    return (
        "Extract commercial negotiation term events from the latest utterance.\n"
        f"{_ACT_DEFINITIONS}\n\n"
        f"Speaker of THIS utterance: {u.speaker}\n"
        f"Recent context (use only to resolve references like 'that rate'):\n{ctx_block}\n\n"
        "Rules:\n"
        "- quote must be the exact words from THIS utterance the event comes from.\n"
        "- Only include numbers actually said in THIS utterance.\n"
        '- Plain "ok", "okay", "yes", "sure", "fine", "thanks", "sounds good" alone are NOT acceptance.\n'
        "- A question is never acceptance.\n"
        '- Availability ("we have 120 in stock") is never acceptance.\n'
        "- A total is not a unit price.\n"
        '- Return {"events": []} when nothing commercial was said.'
    )


def needs_ai(u: Utterance, rule: Extraction) -> bool:
    """Return True when the rule-based extractor likely missed something."""
    if u.speaker not in ("buyer", "supplier"):
        return False
    if rule.uncertain:
        return True
    digits_text = words_to_digits(u.text)
    has_number = bool(_NUMBER_TOKEN_RE.search(digits_text))
    if not has_number:
        has_accept = any(ev.act == "accept" for ev in rule.events)
        if not has_accept and not u.text.strip().endswith("?") and _ACCEPT_PHRASE_RE.search(u.text):
            return True
        return False
    has_qty_or_price = any(ev.quantity is not None or ev.price is not None for ev in rule.events)
    if not has_qty_or_price:
        return True
    if _ACCEPT_LIKE_RE.search(u.text):
        return True
    return False


def _validate_event(
    item: Any,
    u: Utterance,
    norm_text: str,
    grounded_nums: Set[float],
    context: List[Utterance],
) -> Optional[Tuple[TermEvent, Set[float]]]:
    """Validate one proposed event dict. Returns (TermEvent, covered_raw_nums) or None."""
    if not isinstance(item, dict):
        return None

    act = item.get("act")
    if not isinstance(act, str) or act not in _ACT_SET:
        return None

    # 3. Speaker-act restrictions.
    if act == "request" and u.speaker != "buyer":
        return None
    if act == "available" and u.speaker != "supplier":
        return None

    # 1. Quote grounding.
    raw_quote = item.get("quote")
    if not isinstance(raw_quote, str):
        return None
    quote = raw_quote.strip()
    norm_quote = _normalize(quote)
    if len(norm_quote) < 2 or norm_quote not in norm_text:
        return None

    # Parse optional numeric fields (reject malformed non-null values).
    raw_qty = item.get("quantity_tons")
    qty_tons: Optional[float] = None
    if raw_qty is not None:
        qty_tons = _as_positive_float(raw_qty)
        if qty_tons is None:
            return None

    raw_price = item.get("price_amount")
    price_amount: Optional[float] = None
    if raw_price is not None:
        price_amount = _as_positive_float(raw_price)
        if price_amount is None:
            return None

    raw_basis = item.get("price_basis_tons")
    basis_tons: Optional[float] = None
    if raw_basis is not None:
        basis_tons = _as_positive_float(raw_basis)
        if basis_tons is None:
            return None

    price_per = item.get("price_per")
    if price_per is not None and price_per not in ("ton", "kg"):
        return None

    model_currency = item.get("currency")
    if model_currency is not None and model_currency not in ("USD", "INR"):
        return None

    # 4. Accept safety checks.
    if act == "accept":
        if "?" in quote:
            return None
        if _NEGATION_RE.search(quote):
            return None
        if qty_tons is None and price_amount is None:
            words = re.findall(r"[a-z]+", quote.lower())
            if not words or all(w in _PLAIN_ACK_WORDS for w in words):
                return None

    # 2. Number grounding.
    covered: Set[float] = set()
    if qty_tons is not None:
        if _has_number(qty_tons, grounded_nums):
            covered.add(qty_tons)
        elif _has_number(qty_tons * 1000.0, grounded_nums):
            covered.add(qty_tons * 1000.0)
            covered.add(qty_tons)
        else:
            return None

    price_obj: Optional[Price] = None
    if price_amount is not None:
        if not _has_number(price_amount, grounded_nums):
            return None
        covered.add(price_amount)
        final_amount = price_amount * 1000.0 if price_per == "kg" else price_amount
        covered.add(final_amount)

        # 5. Currency resolution and contradiction check.
        inferred = _infer_currency(u, final_amount, context)
        if inferred is None:
            return None
        if model_currency is not None and model_currency != inferred:
            return None
        price_obj = Price(amount=final_amount, currency=inferred, said=quote)

    if basis_tons is not None:
        if _has_number(basis_tons, grounded_nums):
            covered.add(basis_tons)
        elif _has_number(basis_tons * 1000.0, grounded_nums):
            covered.add(basis_tons * 1000.0)
            covered.add(basis_tons)
        else:
            return None

    # 6. Condition validation.
    cond_text: Optional[str] = None
    if act == "condition":
        raw_cond = item.get("condition")
        if not isinstance(raw_cond, str):
            return None
        cond_text = raw_cond.strip()
        norm_cond = _normalize(cond_text)
        if not norm_cond or norm_cond not in norm_text:
            return None

    raw_tentative = item.get("tentative", False)
    tentative = raw_tentative if isinstance(raw_tentative, bool) else False

    qty_obj = Quantity(tons=qty_tons, said=quote) if qty_tons is not None else None
    basis_obj = (
        Quantity(tons=basis_tons, said=quote)
        if (basis_tons is not None and price_obj is not None)
        else None
    )

    event = TermEvent(
        utterance_id=u.id,
        speaker=u.speaker,  # type: ignore[arg-type]
        act=act,  # type: ignore[arg-type]
        quantity=qty_obj,
        price=price_obj,
        price_basis=basis_obj,
        tentative=tentative,
        condition=cond_text,
        evidence=quote,
    )
    return event, covered


def _reproduced(rule_ev: TermEvent, ai_events: List[TermEvent]) -> bool:
    for ai_ev in ai_events:
        if ai_ev.act != rule_ev.act:
            continue
        if rule_ev.act == "condition":
            rc = _normalize(rule_ev.condition or "")
            ac = _normalize(ai_ev.condition or "")
            if rc and ac and (rc in ac or ac in rc):
                return True
            continue
        qty_ok = rule_ev.quantity is None or (
            ai_ev.quantity is not None
            and math.isclose(ai_ev.quantity.tons, rule_ev.quantity.tons, rel_tol=0.0, abs_tol=1e-6)
        )
        price_ok = rule_ev.price is None or (
            ai_ev.price is not None
            and math.isclose(ai_ev.price.amount, rule_ev.price.amount, rel_tol=0.0, abs_tol=1e-6)
        )
        if qty_ok and price_ok:
            return True
    return False


def _phrase_numbers_covered(phrase: str, covered: Set[float]) -> bool:
    norm = _normalize(phrase)
    tokens = _NORM_TOKEN_RE.findall(norm)
    parsed: List[Optional[float]] = [float(t) if _PLAIN_NUM_RE.match(t) else None for t in tokens]
    i = 0
    while i < len(parsed):
        val = parsed[i]
        if val is None:
            i += 1
            continue
        if i + 1 < len(parsed):
            nxt = parsed[i + 1]
            if nxt is not None and _is_shorthand_pair(val, nxt):
                if _has_number(val * 100.0 + nxt, covered):
                    i += 2
                    continue
        if not _has_number(val, covered):
            return False
        i += 1
    return True


def extract_ai(u: Utterance, rule: Extraction, llm: LLM, context: List[Utterance]) -> Extraction:
    """Use the LLM to propose events when rules likely missed something, then ground-check all proposals."""
    if not needs_ai(u, rule):
        return rule

    messages = [
        {"role": "system", "content": _build_system_prompt(u, context)},
        {"role": "user", "content": u.text},
    ]

    try:
        raw = llm.chat(
            messages,
            schema=_SCHEMA,
            max_tokens=300,
            temperature=0,
            timeout=6,
        )
    except Exception:
        return rule

    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return rule

    if not isinstance(payload, dict):
        return rule
    raw_events = payload.get("events")
    if not isinstance(raw_events, list):
        return rule

    norm_text = _normalize(u.text)
    grounded_nums = _extract_grounded_numbers(norm_text)

    surviving: List[TermEvent] = []
    covered_nums: Set[float] = set()
    for item in raw_events:
        validated = _validate_event(item, u, norm_text, grounded_nums, context)
        if validated is not None:
            ev, ev_nums = validated
            surviving.append(ev)
            covered_nums.update(ev_nums)

    if not surviving:
        return rule

    merged_events = list(surviving)
    for rule_ev in rule.events:
        if rule_ev.act in _KEEP_RULE_ACTS and not _reproduced(rule_ev, surviving):
            merged_events.append(rule_ev)

    remaining_uncertain = [
        phrase for phrase in rule.uncertain if not _phrase_numbers_covered(phrase, covered_nums)
    ]

    return Extraction(utterance_id=u.id, events=merged_events, uncertain=remaining_uncertain)
