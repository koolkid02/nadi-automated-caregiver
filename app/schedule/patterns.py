"""Prescription shorthand to meal slots. Pure functions, no I/O.

The slot mapping (D-06) lives here; the vocabulary (aliases) lives in
data/shorthand.json and is passed in as `shorthand`.
"""

import re
from dataclasses import dataclass
from typing import Any, Literal

POSITION_MEALS = ("breakfast", "lunch", "dinner", "bedtime")

# D-06: letter codes and the meals they ring at.
LETTER_SLOTS: dict[str, tuple[str, ...]] = {
    "OD": ("breakfast",),
    "BD": ("breakfast", "dinner"),
    "TDS": ("breakfast", "lunch", "dinner"),
    "QID": ("breakfast", "lunch", "dinner", "bedtime"),
    "HS": ("bedtime",),
}

DOSE_COUNTS = (0.5, 1.0, 1.5, 2.0, 2.5, 3.0)

UNSUPPORTED_REASONS = (
    "pattern_unreadable",
    "weekly",
    "alternate_days",
    "taper",
    "stat",
    "hourly",
    "syrup",
    "drops",
    "injection",
    "insulin",
    "form",
)
# Only an unreadable pattern can be fixed by a caregiver edit. The clinical reasons allow
# Keep-without-reminders or Remove, never a hurried "OD" that turns weekly into daily.
CORRECTABLE_REASONS = frozenset({"pattern_unreadable"})

Status = Literal["ok", "sos", "missing", "unsupported"]


@dataclass(frozen=True)
class ParsedPattern:
    status: Status
    code: str | None
    # (meal, count). count is None for letter codes: the caller must supply dose_count.
    slots: tuple[tuple[str, float | None], ...]
    reason: str | None = None


_SEPARATORS = re.compile(r"[\s\-–—/]+")


def _key(text: str) -> str:
    """Alias comparison key: lowercase, dots and spaces removed."""
    return re.sub(r"[.\s]+", "", text).lower()


def _alias_index(shorthand: dict[str, Any]) -> dict[str, str]:
    index: dict[str, str] = {}
    for code, entry in shorthand.get("patterns", {}).items():
        index[_key(code)] = code
        for alias in entry.get("aliases", []):
            index[_key(alias)] = code
    return index


def _count_token(token: str) -> float | None:
    """One positional digit: 0, 0.5, 1, 1.5 ... 3 written as digits, a vulgar half or a decimal."""
    if token == "\u00bd":
        value = 0.5
    else:
        match = re.fullmatch(r"(\d)\u00bd", token)
        if match:
            value = int(match.group(1)) + 0.5
        else:
            try:
                value = float(token)
            except ValueError:
                return None
    if value == 0.0 or value in DOSE_COUNTS:
        return value
    return None


def _positional(tokens: list[str]) -> tuple[tuple[str, float], ...] | None:
    if len(tokens) not in (3, 4):
        return None
    counts: list[float] = []
    for token in tokens:
        count = _count_token(token)
        if count is None:
            return None
        counts.append(count)
    if not any(counts):
        return None
    return tuple((POSITION_MEALS[i], c) for i, c in enumerate(counts) if c)


def _contains_keyword(text: str, keywords: list[str]) -> bool:
    for keyword in keywords:
        if re.search(rf"(?<![a-z0-9]){re.escape(keyword.lower())}(?![a-z0-9])", text):
            return True
    return False


def _unsupported_pattern_reason(text: str, shorthand: dict[str, Any]) -> str | None:
    lowered = re.sub(r"\s+", " ", text.lower()).strip()
    for reason, keywords in shorthand.get("unsupported", {}).items():
        if _contains_keyword(lowered, keywords):
            return reason
    return None


def parse_pattern(text: str | None, shorthand: dict[str, Any]) -> ParsedPattern:
    if text is None or not text.strip():
        return ParsedPattern("missing", None, ())
    raw = text.strip()

    # Clinical keywords first, so "1-0-1 x 3d then 0-0-1" is a taper, never 1-0-1.
    reason = _unsupported_pattern_reason(raw, shorthand)
    if reason is not None:
        return ParsedPattern("unsupported", None, (), reason)

    tokens = [t for t in _SEPARATORS.split(raw) if t]
    positional = _positional(tokens)
    if positional is not None:
        return ParsedPattern("ok", "-".join(tokens), positional)

    code = _alias_index(shorthand).get(_key(raw))
    if code == "SOS":
        return ParsedPattern("sos", "SOS", ())
    if code in LETTER_SLOTS:
        return ParsedPattern("ok", code, tuple((m, None) for m in LETTER_SLOTS[code]))
    if code is not None:
        # A named positional code reached through an alias, e.g. "morning only".
        positional = _positional([t for t in _SEPARATORS.split(code) if t])
        if positional is not None:
            return ParsedPattern("ok", code, positional)

    return ParsedPattern("unsupported", None, (), "pattern_unreadable")


def resolve_slots(pattern: ParsedPattern, dose_count: float | None) -> tuple[tuple[str, float], ...]:
    """Concrete (meal, count) pairs. Positional counts win; letter codes need dose_count.

    Raises ValueError rather than defaulting: a missing count is a question for the caregiver.
    """
    if pattern.status == "sos":
        return ()
    if pattern.status != "ok":
        raise ValueError(f"pattern status {pattern.status!r} has no schedule")
    resolved: list[tuple[str, float]] = []
    for meal, count in pattern.slots:
        if count is None:
            if dose_count is None:
                raise ValueError("dose_count is required for a letter pattern")
            count = dose_count
        resolved.append((meal, count))
    return tuple(resolved)


# What the extraction schema's food enum ("AC", "PC", "none") and a caregiver write for "no food instruction".
_NO_FOOD_INSTRUCTION = frozenset({"none", "no", "na", "n/a", "nofoodinstruction", "nil"})


def parse_food(text: str | None, shorthand: dict[str, Any]) -> str:
    """AC, PC, "none" (no instruction) or "unknown" (text that is not a known food relation).

    Document AI's own enum value "none" means the prescription gives no food instruction: it is food-independent,
    not unknown (WR-05), so it is not asked about.
    """
    if text is None or not text.strip():
        return "none"
    wanted = _key(text)
    if wanted in _NO_FOOD_INSTRUCTION or text.strip().lower() in _NO_FOOD_INSTRUCTION:
        return "none"
    for code, entry in shorthand.get("food", {}).items():
        names = [code, *entry.get("aliases", [])]
        if any(_key(name) == wanted for name in names):
            return code
    return "unknown"


_DURATION = re.compile(r"(?:x\s*)?(\d+)\s*(d|days?|w|wks?|weeks?|m|months?)?")
_UNIT_DAYS = {"d": 1, "w": 7, "m": 30}  # a month is 30 days (assumption A6)


def parse_duration(value: Any, shorthand: dict[str, Any]) -> int | str | None:
    """Days (1..365), "ongoing", or None when missing or unreadable (the caller asks)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 1 <= value <= 365 else None
    if not isinstance(value, str):
        return None
    text = re.sub(r"\s+", " ", value.lower()).strip()
    if not text:
        return None
    ongoing = {re.sub(r"[.\s]+", "", word).lower() for word in shorthand.get("ongoing", [])}
    if re.sub(r"[.\s]+", "", text) in ongoing:
        return "ongoing"
    match = _DURATION.fullmatch(text)
    if match is None:
        return None
    days = int(match.group(1)) * _UNIT_DAYS[(match.group(2) or "d")[0]]
    return days if 1 <= days <= 365 else None


_COUNT_WORDS = {
    "one": 1.0,
    "two": 2.0,
    "three": 3.0,
    "half": 0.5,
    "a half": 0.5,
    "one and a half": 1.5,
    "one and half": 1.5,
    "two and a half": 2.5,
}


def parse_dose_count(value: Any) -> float | None:
    """Tablets per dose for a letter pattern: 0.5 to 3 in half steps, else None (English only)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = re.sub(r"\s+", " ", value.lower()).strip()
        if text in _COUNT_WORDS:
            number = _COUNT_WORDS[text]
        elif text in ("\u00bd", "1/2"):
            number = 0.5
        else:
            match = re.fullmatch(r"(\d)\s*(?:\u00bd|1/2)", text)
            if match:
                number = int(match.group(1)) + 0.5
            else:
                try:
                    number = float(text)
                except ValueError:
                    return None
    else:
        return None
    return number if number in DOSE_COUNTS else None


def normalise_form(text: str | None, shorthand: dict[str, Any]) -> str | None:
    """tablet, capsule, or the lowercased text; None when blank."""
    if text is None or not text.strip():
        return None
    wanted = _key(text)
    for alias, canonical in shorthand.get("forms", {}).items():
        if _key(alias) == wanted:
            return canonical
    return text.strip().lower()


def _words(text: str) -> set[str]:
    return set(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


def unsupported_reason(
    *,
    form: str | None,
    pattern: str | None,
    brand: str | None,
    ingredients: tuple[str, ...] | list[str],
    shorthand: dict[str, Any],
) -> str | None:
    """Why Nadi will not schedule this medicine, or None. Order: insulin, form, pattern.

    Callers pass the matched drugs.csv ingredients, so a Lantus row is caught through its
    ingredient even when the brand text and the form look harmless. A missing pattern is a
    question elsewhere, not a reason.
    """
    if "insulin" in (brand or "").lower() or any("insulin" in name.lower() for name in ingredients):
        return "insulin"
    if form and form.strip():
        form_words = _words(form)
        for reason, keywords in shorthand.get("forms_unsupported", {}).items():
            if form_words & {k.lower() for k in keywords}:
                return reason
    if pattern and pattern.strip():
        parsed = parse_pattern(pattern, shorthand)
        if parsed.status == "unsupported":
            return parsed.reason
    return None
