"""Deterministic end-of-call closing check over the negotiation ledger."""
from __future__ import annotations

import re
from typing import Optional

from app.model import Check, Cue, Decision, Issue, Ledger, Utterance, fmt_money, fmt_tons

_LEAD_IN_FALSE_GOODBYE_RE = re.compile(
    r"\b(?:before\s+we\s+wrap\s+up|before\s+i\s+go|before\s+you\s+go)\b"
)

_CLOSING_PHRASE_RE = re.compile(
    r"\b(?:"
    r"i\s+think\s+we(?:'re|\s+are)\s+done"
    r"|that(?:'s|s)\s+everything"
    r"|that(?:'s|s)\s+all"
    r"|that(?:'s|s)\s+it"
    r"|that\s+is\s+all"
    r"|that\s+should\s+be\s+it"
    r"|we(?:'re|\s+are)\s+done"
    r"|let(?:'s|s)\s+wrap\s+this\s+up"
    r"|let(?:'s|s)\s+wrap\s+up"
    r"|bye[\s-]+bye"
    r"|bye\s+for\s+now"
    r"|goodbye"
    r"|bye"
    r"|see\s+you\s+soon"
    r"|see\s+you"
    r"|take\s+care"
    r"|catch\s+you\s+later"
    r"|talk\s+soon"
    r"|speak\s+soon"
    r"|have\s+a\s+good\s+day"
    r"|thanks\s+for\s+your\s+time"
    r"|i(?:'ll|ll|\s+will)\s+let\s+you\s+go"
    r"|nothing\s+else"
    r"|all\s+set"
    r")\b"
)

_POST_CONTINUATION_RE = re.compile(
    r"\b(?:"
    r"one\s+more\s+thing"
    r"|one\s+last\s+thing"
    r"|just\s+one\s+thing"
    r"|what\s+about"
    r"|oh[\s,]+and"
    r"|also"
    r"|but"
    r"|actually"
    r")\b"
)

_NEGATION_BEFORE_RE = re.compile(
    r"\b(?:not|never|don't|do\s+not|didn't|did\s+not|isn't|is\s+not|aren't|are\s+not|"
    r"won't|will\s+not|can't|cannot|shouldn't|should\s+not)"
    r"(?:\s+(?:really|quite|just|yet|think|sure|say|saying|ready\s+to|to|"
    r"we(?:'re|\s+are)|i(?:'m|\s+am)|that(?:'s|s)|it(?:'s|s)))*\s*$"
)

_QUESTION_BEFORE_RE = re.compile(
    r"^(?:(?:so|okay|ok|alright|well|and|wait)\s+)*"
    r"(?:is|are|was|were|isn't|aren't|do|does|did|should|would|could|will|can)"
    r"(?:\s+\S+){0,2}$"
)

_BARE_QUESTION_BEFORE_RE = re.compile(
    r"^(?:so|okay|ok|alright|well|and|we(?:'re|\s+are)|i(?:'m|\s+am)|then|really)?$"
)

_QUESTION_TAIL_RE = re.compile(
    r"^(?:yet|then|now|for\s+now|from\s+(?:you|your\s+side|me|my\s+side)|here|today|there|right|already|finally)?$"
)

_CLAUSE_SPLIT_RE = re.compile(r"[.?!,;:]")

_DISMISS_RE = re.compile(
    r"\b(?:"
    r"it(?:'s|s|\s+is)\s+fine"
    r"|that(?:'s|s|\s+is)\s+fine"
    r"|leave\s+it"
    r"|we(?:'ll|ll|\s+will)\s+sort\s+it\s+out\s+later"
    r"|we(?:'ll|ll|\s+will)\s+confirm\s+later"
    r"|i(?:'ll|ll|\s+will)\s+check\s+later"
    r"|not\s+now"
    r"|ignore\s+that"
    r"|never[\s-]+mind"
    r"|we(?:'ll|ll|\s+will)\s+follow\s+up\s+by\s+email"
    r")\b"
)


def _normalize(text: str) -> str:
    return text.lower().replace("\u2019", "'").replace("\u2018", "'")


def _clause_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    clause_start = 0
    for sep in _CLAUSE_SPLIT_RE.finditer(text, 0, start):
        clause_start = sep.end()
    next_sep = _CLAUSE_SPLIT_RE.search(text, end)
    clause_end = next_sep.start() if next_sep else len(text)
    return clause_start, clause_end


def _is_negated_or_question(text: str, match: re.Match[str]) -> bool:
    clause_start, clause_end = _clause_bounds(text, match.start(), match.end())
    before = text[clause_start : match.start()].strip()
    if _NEGATION_BEFORE_RE.search(before):
        return True
    if clause_end < len(text) and text[clause_end] == "?":
        after_in_clause = text[match.end() : clause_end].strip()
        if _QUESTION_TAIL_RE.match(after_in_clause) and (
            _QUESTION_BEFORE_RE.match(before) or _BARE_QUESTION_BEFORE_RE.match(before)
        ):
            return True
    return False


def closing_cue(text: str) -> Cue:
    """Classify a turn as a closing statement, a false goodbye, or neither."""
    norm = _normalize(text)
    if _LEAD_IN_FALSE_GOODBYE_RE.search(norm):
        return "false_goodbye"

    closing_match: Optional[re.Match[str]] = None
    for match in _CLOSING_PHRASE_RE.finditer(norm):
        if not _is_negated_or_question(norm, match):
            closing_match = match
            break

    if closing_match is None:
        return "none"

    after = norm[closing_match.end() :]
    if "?" in norm or _POST_CONTINUATION_RE.search(after) or re.search(r"\d", after):
        return "false_goodbye"
    return "closing"


def dismisses(text: str) -> bool:
    """Return True when the buyer waves off the agent's question without giving a number."""
    norm = _normalize(text)
    if re.search(r"\d", norm):
        return False
    return bool(_DISMISS_RE.search(norm))


def find_issue(ledger: Ledger) -> tuple[Issue | None, str | None]:
    """Return the highest-priority unresolved issue and its exact prompt question."""
    q = ledger.quantity
    p = ledger.price
    live = ledger.live_tons()
    cur = p.currency or "USD"

    if p.status == "stale":
        rate_str = fmt_money(p.value, cur) if p.value is not None else "quoted"
        basis_str = f"{fmt_tons(p.basis_tons)} tons" if p.basis_tons is not None else "a different quantity"
        if ledger.available_tons is not None and live == ledger.available_tons:
            return (
                "price_basis_changed",
                f"Before you finish, the {rate_str} rate was for {basis_str}. "
                f"What rate applies to the {fmt_tons(live)} available?",
            )
        target_str = f"{fmt_tons(live)} tons" if live is not None else "the current quantity"
        return (
            "price_basis_changed",
            f"Before you finish, the {rate_str} rate was for {basis_str}. "
            f"What rate applies to {target_str}?",
        )

    if q.status != "agreed" or q.tentative:
        if q.status == "open" or q.value is None:
            return (
                "quantity_not_agreed",
                "Before you finish, no quantity has been agreed. How many tons is the order?",
            )
        if q.status == "stale" and ledger.available_tons is not None:
            return (
                "quantity_not_agreed",
                f"Before you finish, only {fmt_tons(ledger.available_tons)} tons are available, "
                f"not {fmt_tons(q.value)}. What quantity are you ordering?",
            )
        return (
            "quantity_not_agreed",
            f"Before you finish, {fmt_tons(q.value)} tons hasn't been confirmed by both sides. "
            f"Is {fmt_tons(q.value)} tons final?",
        )

    if p.status != "agreed" or p.tentative:
        if p.status == "open" or p.value is None:
            if live is None:
                return (
                    "price_not_agreed",
                    "Before you finish, no price has been agreed. What's the final rate?",
                )
            return (
                "price_not_agreed",
                f"Before you finish, no price has been agreed for the {fmt_tons(live)} tons. "
                f"What's the final rate?",
            )
        rate_str = fmt_money(p.value, cur)
        return (
            "price_not_agreed",
            f"Before you finish, the {rate_str} rate hasn't been accepted yet. "
            f"Is {rate_str} per ton final?",
        )

    for condition in ledger.conditions:
        if not condition.accepted:
            return (
                "condition_open",
                f'Before you finish, the condition "{condition.text}" is still open. Is it agreed?',
            )

    return None, None


def checks(ledger: Ledger, cue: Cue) -> list[Check]:
    """Build the ordered list of deterministic decision-inspector facts."""
    q = ledger.quantity
    p = ledger.price
    live = ledger.live_tons()

    result: list[Check] = [Check(label="Closing intent detected", ok=(cue == "closing"))]
    if p.basis_tons is not None:
        result.append(Check(label=f"Quoted rate applies to {fmt_tons(p.basis_tons)} MT", ok=True))
    if ledger.available_tons is not None:
        result.append(Check(label=f"Available quantity is {fmt_tons(ledger.available_tons)} MT", ok=True))
    if live is not None:
        result.append(
            Check(
                label=f"Valid price for {fmt_tons(live)} MT",
                ok=(p.value is not None and p.status != "stale"),
            )
        )
    result.append(Check(label="Quantity accepted by both sides", ok=(q.status == "agreed" and not q.tentative)))
    result.append(Check(label="Price accepted by both sides", ok=(p.status == "agreed" and not p.tentative)))
    if ledger.conditions:
        result.append(Check(label="Conditions accepted", ok=all(c.accepted for c in ledger.conditions)))
    return result


def prepare(ledger: Ledger) -> Decision:
    """Precompute the next closing question after a ledger change without speaking."""
    issue, question = find_issue(ledger)
    return Decision(
        utterance_id="prepared",
        cue="none",
        speak=False,
        issue=issue,
        question=question,
        checks=checks(ledger, "none"),
        assumed_total=ledger.assumed_total(),
        currency=ledger.price.currency,
        why_silent="prepared only",
    )


def decide(
    u: Utterance,
    ledger: Ledger,
    asked: list[Issue],
    interventions: int,
    dismissed: bool,
) -> Decision:
    """Decide whether the agent speaks on a finished turn and why."""
    issue, question = find_issue(ledger)
    assumed = ledger.assumed_total()
    currency = ledger.price.currency

    def _silent(cue: Cue, why: str) -> Decision:
        return Decision(
            utterance_id=u.id,
            cue=cue,
            speak=False,
            issue=issue,
            question=None,
            checks=checks(ledger, cue),
            assumed_total=assumed,
            currency=currency,
            why_silent=why,
        )

    if u.speaker != "buyer":
        return _silent("none", "not a buyer turn")

    cue = closing_cue(u.text)
    if cue == "false_goodbye":
        return _silent(cue, "goodbye was followed by more")
    if cue == "none":
        return _silent(cue, "not a closing turn")
    if dismissed:
        return _silent(cue, "buyer chose to leave it open")
    if issue is None:
        return _silent(cue, "all terms agreed")
    if issue in asked:
        return _silent(cue, "already asked about this")
    if interventions >= 2:
        return _silent(cue, "intervention limit reached")

    return Decision(
        utterance_id=u.id,
        cue=cue,
        speak=True,
        issue=issue,
        question=question,
        checks=checks(ledger, cue),
        assumed_total=assumed,
        currency=currency,
        why_silent=None,
    )
