"""Number word conversion and numeric token parsing for call transcripts."""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

_UNITS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
}

_TEENS = {
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
}

_TENS = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}

_LARGE_SCALES = {
    "thousand": 1_000,
    "million": 1_000_000,
}

_NON_NUMERIC_ONE_PREV = frozenset(
    {"no", "any", "every", "some", "which", "this", "that", "another", "each", "other", "same"}
)

# Split into alternating word / non-word tokens while keeping exact positions.
_WORD_RE = re.compile(r"[A-Za-z]+")

_CURRENCY_PREFIX_RE = re.compile(r"^(?:\$|₹|rs\.?|usd|inr)\s*", re.IGNORECASE)
_CURRENCY_SUFFIX_RE = re.compile(r"\s*(?:usd|inr|dollars?|rupees?)$", re.IGNORECASE)
_NUMERIC_RE = re.compile(r"^-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")


def _word_kind(word: str) -> Optional[str]:
    if word in _UNITS:
        return "unit"
    if word in _TEENS:
        return "teen"
    if word in _TENS:
        return "tens"
    if word == "hundred":
        return "hundred"
    if word in _LARGE_SCALES:
        return "large_scale"
    return None


def _is_valid_number_word(word: str) -> bool:
    return _word_kind(word) is not None


def _parse_word_span(tokens: List[Tuple[int, int, str]], start: int, text: str) -> Optional[Tuple[int, int, str]]:
    """Try to parse a valid English compound number starting at tokens[start].

    Returns (next_token_index, end_char_offset, formatted_digits) or None.
    Shorthand pairs like "one twenty" or "four ninety" deliberately stop after
    the first word so they are NOT merged into a guessed number.
    """
    _, w_start, w_raw = tokens[start]
    w = w_raw.lower()

    prev_word = tokens[start - 1][2].lower() if start > 0 else ""
    if w == "one" and prev_word in _NON_NUMERIC_ONE_PREV:
        # Only leave pronoun "one" alone when it is not followed by a scale word.
        next_word = tokens[start + 1][2].lower() if start + 1 < len(tokens) else ""
        if next_word not in ("hundred", "thousand", "million"):
            return None

    # "a" only acts as 1 immediately before a scale word ("a hundred", "a thousand").
    if w == "a":
        if start + 1 >= len(tokens):
            return None
        sep = text[tokens[start][1]:tokens[start + 1][0]]
        nxt = tokens[start + 1][2].lower()
        if not (sep.isspace() or sep == "-") or nxt not in ("hundred", "thousand", "million"):
            return None
        total = 0
        current = 1
        last_kind = "unit"
        last_large_scale = float("inf")
        idx = start + 1
        end_pos = tokens[start][1]
    else:
        kind = _word_kind(w)
        if kind is None or kind in ("hundred", "large_scale"):
            return None
        total = 0
        if kind == "unit":
            current = _UNITS[w]
        elif kind == "teen":
            current = _TEENS[w]
        else:
            current = _TENS[w]
        last_kind = kind
        last_large_scale = float("inf")
        idx = start + 1
        end_pos = tokens[start][1]

    while idx < len(tokens):
        t_start, t_end, t_raw = tokens[idx]
        sep = text[end_pos:t_start]
        nxt = t_raw.lower()

        if not (sep.isspace() or sep == "-"):
            break

        # Allow optional "and" after a scale word when followed by a sub-scale number.
        after_and = False
        if nxt == "and":
            if sep != "-" and last_kind in ("hundred", "large_scale") and idx + 1 < len(tokens):
                and_end = t_end
                next_t_start, next_t_end, next_t_raw = tokens[idx + 1]
                and_sep = text[and_end:next_t_start]
                after_word = next_t_raw.lower()
                after_kind = _word_kind(after_word)
                if and_sep.isspace() and after_kind in ("unit", "teen", "tens"):
                    # Avoid merging "one hundred and two hundred".
                    following_is_hundred = (
                        last_kind == "hundred"
                        and idx + 2 < len(tokens)
                        and text[next_t_end:tokens[idx + 2][0]].isspace()
                        and tokens[idx + 2][2].lower() == "hundred"
                    )
                    if not following_is_hundred:
                        idx += 1
                        t_start, t_end, t_raw = next_t_start, next_t_end, next_t_raw
                        sep = and_sep
                        nxt = after_word
                        after_and = True
                    else:
                        break
                else:
                    break
            else:
                break

        nxt_kind = _word_kind(nxt)
        if nxt_kind is None:
            break

        if sep == "-" and not (last_kind == "tens" and nxt_kind == "unit"):
            break

        if nxt_kind == "unit":
            if last_kind in ("tens", "hundred", "large_scale"):
                current += _UNITS[nxt]
                last_kind = "unit"
            else:
                break
        elif nxt_kind == "teen":
            if last_kind in ("hundred", "large_scale"):
                current += _TEENS[nxt]
                last_kind = "teen"
            else:
                break
        elif nxt_kind == "tens":
            if last_kind in ("hundred", "large_scale"):
                current += _TENS[nxt]
                last_kind = "tens"
            else:
                break
        elif nxt_kind == "hundred":
            if not after_and and last_kind in ("unit", "teen", "tens") and 0 < current < 100:
                current *= 100
                last_kind = "hundred"
            else:
                break
        elif nxt_kind == "large_scale":
            scale_val = _LARGE_SCALES[nxt]
            if not after_and and current > 0 and scale_val < last_large_scale:
                total += current * scale_val
                current = 0
                last_large_scale = scale_val
                last_kind = "large_scale"
            else:
                break

        end_pos = t_end
        idx += 1

    # Do not swallow a trailing "point" unless handled cleanly below.
    value = total + current
    return idx, end_pos, str(value)


def words_to_digits(text: str) -> str:
    """Convert English number words inside text to digits, leaving everything else untouched."""
    tokens = [(m.start(), m.end(), m.group(0)) for m in _WORD_RE.finditer(text)]
    if not tokens:
        return text

    out: List[str] = []
    cursor = 0
    idx = 0
    while idx < len(tokens):
        parsed = _parse_word_span(tokens, idx, text)
        if parsed is None:
            idx += 1
            continue
        next_idx, end_pos, digits = parsed
        start_pos = tokens[idx][1] - len(tokens[idx][2])
        out.append(text[cursor:start_pos])
        out.append(digits)
        cursor = end_pos
        idx = next_idx

    out.append(text[cursor:])
    return "".join(out)


def parse_number(token: str) -> Optional[float]:
    """Parse a numeric or currency token like '1,200', '57,600', '480.50', or '$480'."""
    if not token:
        return None
    s = token.strip()
    if not s:
        return None

    negative = False
    if s.startswith("-"):
        negative = True
        s = s[1:].strip()

    s = _CURRENCY_PREFIX_RE.sub("", s, count=1).strip()
    s = _CURRENCY_SUFFIX_RE.sub("", s, count=1).strip()

    if not _NUMERIC_RE.match(s):
        return None

    cleaned = s.replace(",", "")
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return -value if negative else value
