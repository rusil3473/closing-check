"""LLM-backed simulated supplier: AI classifies intent and paraphrases, code decides moves."""
from __future__ import annotations

import copy
import json
import logging
import math
import re
from typing import Literal

from app.extract import extract
from app.llm import LLM, LLMError
from app.model import Currency, Extraction, Ledger, Scenario, Utterance
from app.supplier import Supplier

_LOG = logging.getLogger("closing_check")

_RULE_CATCH_ALL = "Sorry, could you repeat that?"

_NEUTRAL_LINES = (
    "Let me check on that and come back to you.",
    "Good question. Let me look into it.",
    "Fair enough. What else do you need from us?",
)

_INTENTS = (
    "gives_quantity",
    "asks_price",
    "asks_availability",
    "pushes_price",
    "counter_offer",
    "accepts",
    "rejects",
    "goodbye",
    "other_question",
    "small_talk",
)

_INTENT_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": list(_INTENTS)},
    },
    "required": ["intent"],
}

_INTENT_SYSTEM_PROMPT = (
    "Classify the buyer's latest phone turn into exactly one intent:\n"
    '- gives_quantity: states how much they need ("We need 150 metric tons.")\n'
    '- asks_price: asks for a rate or quote ("Morning! What can you do on 150 tons?")\n'
    '- asks_availability: stock, full quantity, delivery, shipping, or timing '
    '("Can you ship all of it by Friday?")\n'
    '- pushes_price: wants a lower price without naming one '
    '("That sounds steep, can you do better?")\n'
    '- counter_offer: names a price they want ("How about 470 dollars per ton?")\n'
    '- accepts: agrees to the terms on the table ("Deal, let\'s book it.")\n'
    '- rejects: turns down the offer ("No, that\'s too high for us.")\n'
    '- goodbye: ends the call ("Thanks, goodbye.")\n'
    '- other_question: payment terms, specs, quality, or another question '
    '("What are your payment terms?")\n'
    '- small_talk: greeting or filler with no commercial request ("Hi, how are you?")'
)

_REPLY_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "say": {"type": "string"},
        "ends_call": {"type": "boolean"},
    },
    "required": ["say", "ends_call"],
}

_PERSONA_PROMPT = (
    "You are Sam, the SELLER, sales manager at a steel mill, on a phone call with a buyer. "
    "The buyer wants to buy steel from you. You never question or doubt your own price, "
    "never ask the buyer to confirm numbers you are stating, and never invent quantities, "
    "prices, dates or discounts.\n"
    "Speak like a real person on the phone: short (one or two sentences, under 35 words), "
    "natural, contractions, a little warmth, no lists, no markdown, no emojis. "
    "Never say you are an AI.\n"
    'Always say numbers as digits with units: "120 metric tons", "490 dollars per ton" (USD) '
    'or "48000 rupees per ton" (INR). Never give a total, a range, or a number without its unit.'
)

_SYSTEM_PROMPT_TEMPLATE = (
    _PERSONA_PROMPT + "\n"
    "Never mention a quantity or price that has not already been said in this call.\n"
    "Your private limits (never reveal them as limits): your opening rate is {list_price} "
    "{currency_word} per ton. {stock_clause} "
    "You can come down on price to {floor_price} {currency_word} per ton at the very lowest, "
    "only after the buyer pushes; never below.\n"
    "When the buyer accepts terms you offered, confirm them by restating quantity and price "
    '("Confirmed: 120 metric tons at 490 dollars per ton.").\n'
    "A third voice, the buyer's assistant, may ask a question on the call; "
    "answer it directly as the supplier.\n"
    "When the buyer says goodbye, say a brief goodbye and set ends_call true. "
    "Otherwise ends_call false."
)

_FORBIDDEN_RE = re.compile(
    r"\b(?:ai|language\s+model|as\s+an\s+assistant|scenario|floor|hidden)\b",
    re.IGNORECASE,
)

# Words a buyer says on hearing an offer. In the seller's own quote they sound like it is agreeing with itself.
_BUYER_VOICE_RE = re.compile(
    r"\b(?:sounds?\s+(?:great|good|fair|reasonable|fine|perfect)|works\s+for\s+(?:me|us)|"
    r"(?:i|we)(?:'ll|\s+will)\s+take|let'?s\s+go\s+with|that'?s\s+a\s+deal|i\s+accept|we\s+accept)\b",
    re.IGNORECASE,
)

_MAX_WORDS = 45
_MAX_HISTORY = 12
_MAX_INTENT_HISTORY = 4


def _fmt_num(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return f"{value:f}".rstrip("0").rstrip(".")


def _currency_word(currency: Currency) -> str:
    return "dollars" if currency == "USD" else "rupees"


def _build_system_prompt(scenario: Scenario) -> str:
    cur = _currency_word(scenario.currency)
    if scenario.available_tons is not None:
        avail = _fmt_num(scenario.available_tons)
        reduced = _fmt_num(scenario.reduced_price)
        stock_clause = (
            f"You have {avail} metric tons in stock. If the buyer needs more than you have, "
            "do not volunteer it at first; say it plainly when they ask about delivery, stock, "
            "availability or the full quantity, or before agreeing to more than you have. "
            f"For only {avail} tons your rate is {reduced} {cur} per ton "
            "(a smaller order loses the volume discount)."
        )
    else:
        stock_clause = "You can supply any quantity."
    return _SYSTEM_PROMPT_TEMPLATE.format(
        list_price=_fmt_num(scenario.list_price),
        floor_price=_fmt_num(scenario.floor_price),
        currency_word=cur,
        stock_clause=stock_clause,
    )


def _format_utterance(u: Utterance) -> tuple[str, str]:
    if u.speaker == "supplier":
        return "assistant", u.text
    prefix = "Buyer" if u.speaker == "buyer" else "Buyer's assistant"
    return "user", f"{prefix}: {u.text}"


def _build_messages(
    system_prompt: str,
    transcript: list[Utterance],
    limit: int = _MAX_HISTORY,
) -> list[dict]:
    messages: list[dict] = [{"role": "system", "content": system_prompt}]
    for item in transcript[-limit:]:
        role, content = _format_utterance(item)
        if len(messages) > 1 and messages[-1]["role"] == role:
            messages[-1]["content"] = f"{messages[-1]['content']}\n{content}"
        else:
            messages.append({"role": role, "content": content})
    return messages


def _parse_reply(raw: str) -> tuple[str, bool] | tuple[None, str]:
    try:
        data = json.loads(raw)
    except ValueError:
        return None, "reply was not valid JSON"
    if not isinstance(data, dict):
        return None, "reply must be a JSON object"
    say = data.get("say")
    ends_call = data.get("ends_call")
    if not isinstance(say, str) or not isinstance(ends_call, bool):
        return None, "JSON must contain string 'say' and boolean 'ends_call'"
    return say.strip(), ends_call


def _acts_set(ex: Extraction, *, ignore_asks: bool = False) -> set[str]:
    return {e.act for e in ex.events if not (ignore_asks and e.act.startswith("ask_"))}


def _quantity_set(ex: Extraction) -> set[float]:
    values: set[float] = set()
    for e in ex.events:
        if e.quantity is not None:
            values.add(e.quantity.tons)
        if e.price_basis is not None:
            values.add(e.price_basis.tons)
    return values


def _price_set(ex: Extraction) -> set[tuple[float, str]]:
    return {(e.price.amount, e.price.currency) for e in ex.events if e.price is not None}


def _seen_terms(transcript: list[Utterance]) -> tuple[set[float], set[tuple[float, str]]]:
    qtys: set[float] = set()
    prices: set[tuple[float, str]] = set()
    for item in transcript:
        if item.speaker == "copilot":
            continue
        item_ex = extract(item)
        qtys.update(_quantity_set(item_ex))
        prices.update(_price_set(item_ex))
    return qtys, prices


def _check_text_rules(say: str) -> str | None:
    if not say:
        return "reply cannot be empty"
    if len(say.split()) > _MAX_WORDS:
        return f"reply is longer than {_MAX_WORDS} words"
    bad_match = _FORBIDDEN_RE.search(say)
    if bad_match is not None:
        return f"reply contains forbidden word or phrase '{bad_match.group(0)}'"
    return None


class AISupplier:
    def __init__(
        self,
        scenario: Scenario,
        llm: LLM,
        fallback: Supplier | None = None,
    ) -> None:
        self.scenario = scenario
        self.llm = llm
        self.fallback = fallback if fallback is not None else Supplier(scenario)
        self.done: bool = False
        self.offered_price: float | None = None
        self.said_availability: bool = False
        self.last_source: Literal["ai", "fallback"] = "ai"
        self.last_reject_reason: str | None = None
        self._turn_count: int = 0

    def opening(self) -> str:
        return self.fallback.opening()

    def _reject(self, reason: str) -> None:
        self.last_reject_reason = reason
        _LOG.info(reason)

    def _sync_to_fallback(self) -> None:
        self.fallback.done = self.done
        self.fallback.offered_price = self.offered_price
        self.fallback.said_availability = self.said_availability

    def _sync_from_fallback(self) -> None:
        self.done = self.fallback.done
        self.offered_price = self.fallback.offered_price
        self.said_availability = self.fallback.said_availability

    def _commit(self, planned_supplier: Supplier) -> None:
        self.fallback.done = planned_supplier.done
        self.fallback.offered_price = planned_supplier.offered_price
        self.fallback.said_availability = planned_supplier.said_availability
        self._sync_from_fallback()

    def _classify_intent(self, transcript: list[Utterance]) -> str | None:
        messages = _build_messages(_INTENT_SYSTEM_PROMPT, transcript, limit=_MAX_INTENT_HISTORY)
        try:
            raw = self.llm.chat(
                messages,
                schema=_INTENT_SCHEMA,
                max_tokens=40,
                temperature=0.0,
                timeout=4.0,
            )
        except LLMError as exc:
            _LOG.info("intent: llm error: %s", exc)
            return None

        try:
            data = json.loads(raw)
        except ValueError:
            _LOG.info("intent: invalid JSON: %r", raw)
            return None

        if not isinstance(data, dict):
            _LOG.info("intent: expected JSON object, got %r", raw)
            return None
        intent = data.get("intent")
        if not isinstance(intent, str) or intent not in _INTENTS:
            _LOG.info("intent: unknown intent %r", intent)
            return None
        return intent

    def _buyer_countered_ge_floor(self, ex: Extraction | None, ledger: Ledger) -> bool:
        if ex is not None:
            for e in ex.events:
                if (
                    e.act == "offer"
                    and e.speaker == "buyer"
                    and e.price is not None
                    and e.price.currency == self.scenario.currency
                    and e.price.amount >= self.scenario.floor_price
                ):
                    return True
        if (
            ledger.price.by == "buyer"
            and ledger.price.value is not None
            and ledger.price.currency == self.scenario.currency
            and ledger.price.value >= self.scenario.floor_price
        ):
            return True
        return False

    def _validate_free(
        self,
        say: str,
        ledger: Ledger,
        buyer_countered_ge_floor: bool,
        seen_qtys: set[float],
        seen_prices: set[tuple[float, str]],
    ) -> tuple[Extraction | None, str | None]:
        text_err = _check_text_rules(say)
        if text_err is not None:
            return None, text_err

        check = extract(Utterance(id="check", speaker="supplier", text=say))
        if check.uncertain:
            return None, f"number could not be read cleanly: {check.uncertain[0]}"

        avail = self.scenario.available_tons
        cur = self.scenario.currency
        floor = self.scenario.floor_price
        reduced = self.scenario.reduced_price
        requested = ledger.requested_tons
        has_available_event = any(e.act == "available" for e in check.events)
        short = avail is not None and requested is not None and avail < requested

        for e in check.events:
            if e.act == "available" and e.quantity is not None:
                if avail is None:
                    return None, "stated a stock limit when any quantity can be supplied"
                if not math.isclose(e.quantity.tons, avail, abs_tol=1e-6):
                    return (
                        None,
                        f"stated availability of {_fmt_num(e.quantity.tons)} metric tons "
                        f"instead of {_fmt_num(avail)} metric tons",
                    )

            if (
                avail is not None
                and e.act in ("offer", "accept")
                and e.quantity is not None
                and e.quantity.tons > avail
            ):
                return (
                    None,
                    f"quantity {_fmt_num(e.quantity.tons)} metric tons exceeds available stock "
                    f"of {_fmt_num(avail)} metric tons",
                )

            for q_val in (
                e.quantity.tons if e.quantity is not None else None,
                e.price_basis.tons if e.price_basis is not None else None,
            ):
                if q_val is not None and not any(
                    math.isclose(q_val, s, abs_tol=1e-6) for s in seen_qtys
                ):
                    return (
                        None,
                        f"quantity {_fmt_num(q_val)} metric tons has not been mentioned in this call",
                    )

            if e.price is not None:
                if not any(
                    p_cur == e.price.currency and math.isclose(e.price.amount, p_val, abs_tol=1e-6)
                    for p_val, p_cur in seen_prices
                ):
                    return (
                        None,
                        f"price {_fmt_num(e.price.amount)} {_currency_word(e.price.currency)} "
                        "per ton has not been mentioned in this call",
                    )
                if e.price.currency != cur:
                    return None, f"price currency {e.price.currency} does not match {cur}"
                if e.price.amount < floor:
                    return (
                        None,
                        f"price {_fmt_num(e.price.amount)} {_currency_word(cur)} per ton is below "
                        f"the minimum allowed price of {_fmt_num(floor)} {_currency_word(cur)} per ton",
                    )
                if short and not buyer_countered_ge_floor:
                    basis_qty = (
                        e.price_basis.tons
                        if e.price_basis is not None
                        else (e.quantity.tons if e.quantity is not None else None)
                    )
                    assert requested is not None
                    is_reduced_qty = (
                        (basis_qty is not None and basis_qty < requested)
                        or (basis_qty is None and (has_available_event or self.said_availability))
                    )
                    if is_reduced_qty and e.price.amount < reduced:
                        return (
                            None,
                            f"price {_fmt_num(e.price.amount)} {_currency_word(cur)} per ton for a "
                            f"reduced quantity is below {_fmt_num(reduced)} {_currency_word(cur)} per ton",
                        )

        return check, None

    def _validate_paraphrase(self, say: str, planned: str) -> str | None:
        text_err = _check_text_rules(say)
        if text_err is not None:
            return f"paraphrase: {text_err}"

        if "?" in say and "?" not in planned and re.search(r"\d", planned):
            return "paraphrase: turned a numeric statement into a question"

        buyer_voice = _BUYER_VOICE_RE.search(say)
        if buyer_voice is not None and _BUYER_VOICE_RE.search(planned) is None:
            return f"paraphrase: sounds like the buyer ({buyer_voice.group(0)!r})"

        candidate = extract(Utterance(id="check", speaker="supplier", text=say))
        if candidate.uncertain:
            return f"paraphrase: uncertain phrase {candidate.uncertain[0]!r}"

        baseline = extract(Utterance(id="plan", speaker="supplier", text=planned))
        cand_acts = _acts_set(candidate, ignore_asks=True)
        base_acts = _acts_set(baseline, ignore_asks=False)
        if cand_acts != base_acts:
            return f"paraphrase: acts {sorted(cand_acts)} != {sorted(base_acts)}"

        cand_qtys = _quantity_set(candidate)
        base_qtys = _quantity_set(baseline)
        if cand_qtys != base_qtys:
            return f"paraphrase: quantity set {sorted(cand_qtys)} != {sorted(base_qtys)}"

        cand_prices = _price_set(candidate)
        base_prices = _price_set(baseline)
        if cand_prices != base_prices:
            return f"paraphrase: price set {cand_prices} != {base_prices}"

        return None

    def _generate_free(
        self,
        transcript: list[Utterance],
        ledger: Ledger,
        *,
        buyer_countered_ge_floor: bool,
    ) -> tuple[str, Extraction] | None:
        seen_qtys, seen_prices = _seen_terms(transcript)
        messages = _build_messages(_build_system_prompt(self.scenario), transcript)
        try:
            raw = self.llm.chat(
                messages,
                schema=_REPLY_SCHEMA,
                max_tokens=160,
                timeout=8.0,
            )
        except LLMError as exc:
            self._reject(f"free: llm error: {exc}")
            return None

        parsed = _parse_reply(raw)
        if parsed[0] is None:
            self._reject(f"free: {parsed[1]}")
        else:
            say, _ends_call = parsed
            check, reason = self._validate_free(
                say, ledger, buyer_countered_ge_floor, seen_qtys, seen_prices
            )
            if reason is None and check is not None:
                return say, check
            self._reject(f"free: {reason}")

        # One no-numbers retry on free-mode validation failure.
        if raw:
            messages.append({"role": "assistant", "content": raw})
        messages.append(
            {
                "role": "user",
                "content": "Reply again in one short sentence with NO numbers at all.",
            }
        )
        try:
            retry_raw = self.llm.chat(
                messages,
                schema=_REPLY_SCHEMA,
                max_tokens=160,
                timeout=8.0,
            )
        except LLMError as exc:
            self._reject(f"free retry: llm error: {exc}")
            return None

        retry_parsed = _parse_reply(retry_raw)
        if retry_parsed[0] is None:
            self._reject(f"free retry: {retry_parsed[1]}")
            return None
        retry_say, _ends_call = retry_parsed
        text_err = _check_text_rules(retry_say)
        if text_err is not None:
            self._reject(f"free retry: {text_err}")
            return None
        if re.search(r"\d", retry_say):
            self._reject(f"free retry: reply contains digits: {retry_say!r}")
            return None
        retry_check = extract(Utterance(id="check", speaker="supplier", text=retry_say))
        if retry_check.uncertain:
            self._reject(f"free retry: uncertain phrase {retry_check.uncertain[0]!r}")
            return None
        return retry_say, retry_check

    def _paraphrase(self, planned: str, transcript: list[Utterance]) -> str | None:
        messages = _build_messages(_PERSONA_PROMPT, transcript)
        messages.append(
            {
                "role": "user",
                "content": (
                    "Say this next, in your own words as Sam, in one or two short spoken sentences. "
                    "Keep every number and unit exactly as written, add no other numbers, and do not "
                    "change its meaning. You may first briefly react to what the buyer just said, as the "
                    "seller: never praise or agree with your own offer (no 'sounds great').\n"
                    f"Line: {planned}"
                ),
            }
        )
        try:
            raw = self.llm.chat(
                messages,
                schema=None,
                max_tokens=90,
                temperature=0.7,
                timeout=6.0,
            )
        except LLMError as exc:
            self._reject(f"paraphrase: llm error: {exc}")
            return None

        say = raw.strip()
        reject_reason = self._validate_paraphrase(say, planned)
        if reject_reason is None:
            return say
        self._reject(reject_reason)
        return None

    def _apply_free_events(self, planned_supplier: Supplier, check: Extraction) -> None:
        for e in check.events:
            if e.act == "available":
                planned_supplier.said_availability = True
            if e.price is not None and e.act in ("offer", "accept", "correct"):
                planned_supplier.offered_price = e.price.amount

    def _neutral_line(self) -> str:
        return _NEUTRAL_LINES[(self._turn_count - 1) % len(_NEUTRAL_LINES)]

    def respond(
        self,
        u: Utterance,
        ex: Extraction,
        ledger: Ledger,
        transcript: list[Utterance],
    ) -> str | None:
        if self.done or u.speaker != "buyer":
            return None

        self.last_reject_reason = None
        self._turn_count += 1

        history = list(transcript)
        if not history or history[-1].id != u.id or history[-1].text != u.text:
            history.append(u)

        intent = self._classify_intent(history)

        self._sync_to_fallback()
        planned_supplier = copy.deepcopy(self.fallback)
        planned = planned_supplier.respond(u, ex, ledger, intent=intent)
        if planned is None:
            return None

        if planned == _RULE_CATCH_ALL:
            free_result = self._generate_free(
                history,
                ledger,
                buyer_countered_ge_floor=self._buyer_countered_ge_floor(ex, ledger),
            )
            if free_result is not None:
                say, check = free_result
                self._apply_free_events(planned_supplier, check)
                self._commit(planned_supplier)
                self.last_source = "ai"
                return say
            self._commit(planned_supplier)
            self.last_source = "fallback"
            return self._neutral_line()

        paraphrased = self._paraphrase(planned, history)
        self._commit(planned_supplier)
        if paraphrased is not None:
            self.last_source = "ai"
            return paraphrased
        self.last_source = "fallback"
        return planned

    def answer_copilot(
        self,
        issue: str,
        question: str,
        ledger: Ledger,
        transcript: list[Utterance],
    ) -> str | None:
        if self.done:
            return None

        self.last_reject_reason = None
        self._turn_count += 1

        self._sync_to_fallback()
        planned_supplier = copy.deepcopy(self.fallback)
        planned = planned_supplier.answer_copilot(issue, ledger)

        history = list(transcript)
        if not history or history[-1].speaker != "copilot" or history[-1].text != question:
            history.append(Utterance(id="copilot_q", speaker="copilot", text=question))

        if planned is None:
            free_result = self._generate_free(
                history,
                ledger,
                buyer_countered_ge_floor=self._buyer_countered_ge_floor(None, ledger),
            )
            if free_result is not None:
                say, check = free_result
                self._apply_free_events(planned_supplier, check)
                self._commit(planned_supplier)
                self.last_source = "ai"
                return say
            self._commit(planned_supplier)
            self.last_source = "fallback"
            return None

        paraphrased = self._paraphrase(planned, history)
        self._commit(planned_supplier)
        if paraphrased is not None:
            self.last_source = "ai"
            return paraphrased
        self.last_source = "fallback"
        return planned
