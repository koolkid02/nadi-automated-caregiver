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
from app.schedule.patterns import DOSE_COUNTS, parse_pattern

MAX_TYPED_CHARS = 1000

_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_HALF_AFTER_DIGIT = re.compile(r"(\d)\u00bd")  # "1½" is 1.5; "650 ½" is 650 and a half
_EDGE = re.compile(r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_POSITIONAL = re.compile(r"[\d.]+(?:[-/][\d.]+){2,3}")
_STRENGTH_UNITS = frozenset({"mg", "mcg", "g", "ml", "iu"})
_TRAILING_FILLER = frozenset({"for", "x"})  # "Dolo 650 for 10 days", "Dolo 650 x 5 days"
_SHORT_UNITS = {"d": 1, "w": 7, "wk": 7, "wks": 7}  # "5d", "2w"; an "m" is left alone (a month or a minute)


@dataclass(frozen=True)
class _Span:
    start: int
    end: int
    category: str
    value: Any


def _tokens(text: str) -> list[str]:
    """Words of one typed line: Devanagari digits to ASCII, edge commas dropped, a letter-digit edge splits ("5d")."""
    text = _HALF_AFTER_DIGIT.sub(r"\1.5", text).replace("\u00bd", " half ")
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
    """(key words, category, value) for every phrase a line may carry, longest first.

    The vocabulary is data: data/shorthand.json (patterns, food, forms, ongoing words, the unsupported keywords and
    forms) and data/lexicon.json (the Hindi and Hinglish food, form, half and ongoing words).
    """
    shorthand = ctx.ref.shorthand
    lexicon = ctx.ref.lexicon
    found: list[tuple[tuple[str, ...], str, Any]] = []

    def add(phrases: list[str], category: str, value: Any) -> None:
        for phrase in phrases:
            words = tuple(_key(t) for t in _tokens(phrase))
            if words:
                found.append((words, category, value))

    for code, entry in shorthand.get("patterns", {}).items():
        add([code, *entry.get("aliases", [])], "pattern", code)
    for reason, keywords in shorthand.get("unsupported", {}).items():
        add(list(keywords), "unsupported_pattern", reason)
    for code, entry in shorthand.get("food", {}).items():
        add(list(entry.get("aliases", [])), "food", code)
    for code, names in lexicon.get("food", {}).items():
        add(list(names), "food", code)
    for alias, canonical in shorthand.get("forms", {}).items():
        add([alias], "form", canonical)
    for canonical, names in lexicon.get("forms", {}).items():
        add(list(names), "form", canonical)
    for reason, keywords in shorthand.get("forms_unsupported", {}).items():
        add(list(keywords), "unsupported_form", reason)
    add([*shorthand.get("ongoing", []), *lexicon.get("ongoing", [])], "ongoing", "ongoing")
    for count, names in lexicon.get("half", {}).items():
        add(list(names), "dose", float(count))
    found.sort(key=lambda item: -len(item[0]))
    return found


def _duration_units(ctx: Ctx) -> dict[str, int]:
    units = dict(_SHORT_UNITS)
    for days, names in ctx.ref.lexicon.get("duration_units", {}).items():
        for name in names:
            units[_key(name)] = int(days)
    return units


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


def _count_text(count: float) -> str:
    return f"{count:g}"


def parse_medicine(chunk: str, ctx: Ctx) -> dict[str, str]:
    """The edit fields one typed medicine states (brand, strength, form, dose_count, pattern, food, duration), as typed text.

    Only what is found is returned. Two different timings, food relations or course lengths in one medicine are a
    contradiction, not a choice: that field is left out and asked. An unsupported keyword or form is returned in
    `pattern` or `form` so the typed-edit check routes it to the unsupported turn (never to a daily schedule).
    """
    tokens = _tokens(chunk)
    keys = [_key(t) for t in tokens]
    spans = _claim(tokens, _phrases(ctx))
    taken = {index for span in spans for index in range(span.start, span.end)}
    consumed: set[int] = set()  # form words that only name the unit of a dose ("2 tablets"), not the form

    # A dose is a number or a "half" followed by a form word: "2 tablets", "half tablet".
    form_at = {span.start: span for span in spans if span.category == "form"}
    for index, token in enumerate(tokens):
        if index in taken or index + 1 not in form_at or _NUMBER.fullmatch(token) is None:
            continue
        if float(token) in DOSE_COUNTS:
            spans.append(_Span(index, index + 1, "dose", float(token)))
            taken.add(index)
            consumed.add(index + 1)
    for span in [s for s in spans if s.category == "dose"]:
        if span.end in form_at:
            consumed.add(span.end)

    # A timing written as digits (1-0-1) is read by the same parser the typed edit uses.
    shorthand = ctx.ref.shorthand
    for index, token in enumerate(tokens):
        if index in taken or _POSITIONAL.fullmatch(token) is None:
            continue
        if parse_pattern(token, shorthand).status == "ok":
            spans.append(_Span(index, index + 1, "pattern", token))
            taken.add(index)

    # A number and a duration unit ("5 days", "1 week", "5d") is a course length.
    units = _duration_units(ctx)
    for index in range(len(tokens) - 1):
        if index in taken or index + 1 in taken or _NUMBER.fullmatch(tokens[index]) is None:
            continue
        unit = units.get(keys[index + 1])
        if unit is not None and float(tokens[index]).is_integer():
            days = int(float(tokens[index])) * unit
            if 1 <= days <= 365:
                spans.append(_Span(index, index + 2, "duration", str(days)))
                taken.update((index, index + 1))

    # "Tab. Pan 40": a form word in front of the name belongs to the medicine.
    spans.sort(key=lambda s: s.start)
    begin = 0
    for span in spans:
        if span.start == begin and span.category == "form":
            begin = span.end
        else:
            break
    first = min((span.start for span in spans if span.start >= begin), default=len(tokens))
    region = tokens[begin:first]
    while region and _key(region[-1]) in _TRAILING_FILLER:
        region = region[:-1]
    fields: dict[str, str] = {}
    if len(region) > 2 and _key(region[-1]) in _STRENGTH_UNITS and _NUMBER.fullmatch(region[-2]):
        unit = _key(region[-1])
        fields["strength"] = region[-2] if unit == "mg" else region[-2] + unit
        region = region[:-2]
    elif len(region) > 1 and _NUMBER.fullmatch(region[-1]):
        fields["strength"] = region[-1]
        region = region[:-1]
    brand = " ".join(region)
    if any(ch.isalpha() for ch in brand):
        fields["brand"] = brand
    else:
        fields.pop("strength", None)

    def agreed(found: list[str]) -> str | None:
        return found[0] if len(set(found)) == 1 else None

    def of(category: str) -> list[_Span]:
        return [s for s in spans if s.category == category]

    unsupported = of("unsupported_pattern")
    if unsupported:
        pattern: str | None = " ".join(tokens[unsupported[0].start : unsupported[0].end])
    else:
        pattern = agreed([str(s.value) for s in of("pattern")])
    forms = of("unsupported_form")
    if forms:
        form: str | None = " ".join(tokens[forms[0].start : forms[0].end])
    else:
        form = agreed([str(s.value) for s in of("form") if s.start not in consumed])
        if begin and form is None:
            form = agreed([str(s.value) for s in spans if s.category == "form" and s.end <= begin])
    food = agreed([str(s.value) for s in of("food")])
    duration = agreed([str(s.value) for s in [*of("duration"), *of("ongoing")]])
    dose = agreed([_count_text(float(s.value)) for s in of("dose")])
    for name, value in (("form", form), ("dose_count", dose), ("pattern", pattern), ("food", food), ("duration", duration)):
        if value is not None:
            fields[name] = value
    return fields


def split_medicines(text: str, ctx: Ctx) -> list[str]:
    """One chunk per medicine: a new line or a semicolon starts the next one, and so does a comma where a brand starts.

    A comma piece is a new medicine only when its leading words are a drugs.csv brand family (an exact or a near
    match); "Dolo 650, 1-0-1, after food" stays one medicine.
    """
    chunks: list[str] = []
    for line in text.splitlines():
        for part in line.split(";"):
            pieces = [piece.strip() for piece in part.split(",") if piece.strip()]
            current: list[str] = []
            for piece in pieces:
                brand = parse_medicine(piece, ctx).get("brand")
                if current and brand is not None and ctx.matcher.match(brand).tier != "none":
                    chunks.append(", ".join(current))
                    current = []
                current.append(piece)
            if current:
                chunks.append(", ".join(current))
    return chunks
