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


def _positional(tokens: list[str]) -> tuple[tuple[str, float], ...] | None:
    if len(tokens) not in (3, 4):
        return None
    counts: list[float] = []
    for token in tokens:
        if token not in ("0", "1", "2", "3"):
            return None
        counts.append(float(token))
    if not any(counts):
        return None
    return tuple((POSITION_MEALS[i], c) for i, c in enumerate(counts) if c)


def parse_pattern(text: str | None, shorthand: dict[str, Any]) -> ParsedPattern:
    if text is None or not text.strip():
        return ParsedPattern("missing", None, ())
    raw = text.strip()

    positional = _positional([t for t in _SEPARATORS.split(raw) if t])
    if positional is not None:
        code = "-".join(t for t in _SEPARATORS.split(raw) if t)
        return ParsedPattern("ok", code, positional)

    code = _alias_index(shorthand).get(_key(raw))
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
