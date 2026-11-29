"""A typed prescription, one medicine per line, read into the same edit fields the Phase 2 typed edit takes (plan 02.1-04).

Pure: no I/O, no clock, nothing from the database, the routes or the providers. The sender types for example
"Dolo 650 1-0-1 after food 5 days"; `parse_medicine` finds the words it recognises (a timing, a food relation, a
duration) and takes the leading words before the first of them as the name. It returns only what it found, as the typed
text `machine.validate_edit` expects, so every value still goes through the same checks a typed edit does. What it does
not find stays missing and is asked later; nothing is guessed and nothing defaults to daily.
"""

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from app.rx.model import Ctx
from app.schedule.patterns import parse_pattern

MAX_TYPED_CHARS = 1000

_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_EDGE = re.compile(r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_POSITIONAL = re.compile(r"[\d.]+(?:[-/][\d.]+){2,3}")


@dataclass(frozen=True)
class _Span:
    start: int
    end: int
    category: str
    value: Any


def _tokens(text: str) -> list[str]:
    """Words of one typed line: Devanagari digits to ASCII, edge commas dropped, a letter-digit edge splits ("5d")."""
    text = unicodedata.normalize("NFKC", text.translate(_DEVANAGARI_DIGITS))
    tokens: list[str] = []
    for word in text.split():
        word = word.strip(",;:")
        if word:
            tokens.extend(part for part in _EDGE.split(word) if part)
    return tokens


def _key(token: str) -> str:
    """The comparison form of a word: lower case, dots removed from a word (never from a number)."""
    folded = token.casefold().strip("-")
    return folded if any(ch.isdigit() for ch in folded) else folded.replace(".", "")


def _phrases(ctx: Ctx) -> list[tuple[tuple[str, ...], str, Any]]:
    """(key words, category, value) for every phrase the line may carry, longest first."""
    shorthand = ctx.ref.shorthand
    found: list[tuple[tuple[str, ...], str, Any]] = []

    def add(phrases: list[str], category: str, value: Any) -> None:
        for phrase in phrases:
            words = tuple(_key(t) for t in _tokens(phrase))
            if words:
                found.append((words, category, value))

    for code, entry in shorthand.get("patterns", {}).items():
        add([code, *entry.get("aliases", [])], "pattern", code)
    for code, entry in shorthand.get("food", {}).items():
        add([*entry.get("aliases", [])], "food", code)
    add(list(shorthand.get("ongoing", [])), "ongoing", "ongoing")
    found.sort(key=lambda item: -len(item[0]))
    return found


def _claim(tokens: list[str], phrases: list[tuple[tuple[str, ...], str, Any]]) -> list[_Span]:
    keys = [_key(t) for t in tokens]
    taken = [False] * len(tokens)
    spans: list[_Span] = []
    for words, category, value in phrases:
        size = len(words)
        for start in range(len(tokens) - size + 1):
            if any(taken[start : start + size]) or tuple(keys[start : start + size]) != words:
                continue
            spans.append(_Span(start, start + size, category, value))
            for index in range(start, start + size):
                taken[index] = True
    return spans


def parse_medicine(chunk: str, ctx: Ctx) -> dict[str, str]:
    """The edit fields (brand, strength, pattern, food, duration) one typed medicine states, as typed text."""
    tokens = _tokens(chunk)
    spans = _claim(tokens, _phrases(ctx))
    taken = {index for span in spans for index in range(span.start, span.end)}

    # A timing written as digits (1-0-1) is read by the same parser the typed edit uses.
    for index, token in enumerate(tokens):
        if index in taken or _POSITIONAL.fullmatch(token) is None:
            continue
        if parse_pattern(token, ctx.ref.shorthand).status == "ok":
            spans.append(_Span(index, index + 1, "pattern", token))
            taken.add(index)

    # A number and a duration unit ("5 days") is a course length.
    for index in range(len(tokens) - 1):
        if index in taken or index + 1 in taken or _NUMBER.fullmatch(tokens[index]) is None:
            continue
        if _key(tokens[index + 1]) in ("d", "day", "days"):
            days = int(float(tokens[index]))
            if 1 <= days <= 365:
                spans.append(_Span(index, index + 2, "duration", str(days)))
                taken.update((index, index + 1))

    fields: dict[str, str] = {}
    first = min((span.start for span in spans), default=len(tokens))
    region = tokens[:first]
    if region and _NUMBER.fullmatch(region[-1]) and len(region) > 1:
        fields["strength"] = region[-1]
        region = region[:-1]
    brand = " ".join(region)
    if any(ch.isalpha() for ch in brand):
        fields["brand"] = brand
    for span in sorted(spans, key=lambda s: s.start):
        if span.category == "pattern":
            fields.setdefault("pattern", span.value)
        elif span.category == "food":
            fields.setdefault("food", span.value)
        elif span.category in ("duration", "ongoing"):
            fields.setdefault("duration", span.value)
    return fields


def split_medicines(text: str, ctx: Ctx) -> list[str]:
    """One chunk per medicine: a new line or a semicolon starts the next one."""
    chunks = [part.strip() for line in text.splitlines() for part in line.split(";")]
    return [chunk for chunk in chunks if chunk]
