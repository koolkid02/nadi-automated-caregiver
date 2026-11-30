"""The doubt policy: which fields Nadi must ask as a closed choice (CONF-04, D-01).

One pure function, `doubts_for`, turns the extracted values, their confidences and the
brand match into an ordered list of `Doubt`s. A doubtful field is never stated as fact and
never covered by a bare "yes": each doubt carries a closed set of options that name their
values, and no option is ever "yes", "correct" or "haan".

Every extracted field below the confidence threshold is asked: brand (even an exact match),
strength (even a family with one strength), form, pattern, dose and food. A confidence of None
means "nothing to judge" here (a value filled from drugs.csv or settled by the caregiver);
`app.rx.extraction.medicine_doubts` passes 0.0 for a value that was read from the photo but came
with no confidence at all, so a missing score is doubtful, never confident (WR-06). Duration is
asked separately (CONF-05) by `app.rx.extraction.duration_doubt`, on the same threshold.
This module takes plain values and does not import the schedule package.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.rx.matcher import BrandMatcher, Match, normalise_brand
from app.samples import HIGH_AT

CONFIDENCE_AT = HIGH_AT  # one threshold for the card colour and the policy
MAX_BRAND_OPTIONS = 4
MAX_PATTERN_NEIGHBOURS = 4

PATTERN_CHOICES = ("1-0-0", "0-1-0", "0-0-1", "1-0-1", "1-1-1", "OD", "BD", "TDS", "QID", "HS", "SOS")
_POSITIONAL = re.compile(r"[01]-[01]-[01]")
_POSITIONAL_CHOICES = tuple(code for code in PATTERN_CHOICES if _POSITIONAL.fullmatch(code))
_FREQUENCY_ORDER = ("OD", "BD", "TDS", "QID")
_LETTER_NEIGHBOURS = {
    "OD": ("BD", "HS"),
    "BD": ("OD", "TDS"),
    "TDS": ("BD", "QID"),
    "QID": ("TDS",),
    "HS": ("OD",),
    "SOS": (),
}


@dataclass(frozen=True)
class Option:
    id: str
    label: str


@dataclass(frozen=True)
class Doubt:
    field: str
    reason: str
    options: tuple[Option, ...]


NONE_OF_THESE = Option("brand:__none__", "None of these")
DOSE_CHOICES = (Option("dose:0.5", "½"), Option("dose:1", "1"), Option("dose:2", "2"))
FOOD_CHOICES = (
    Option("food:AC", "before food"),
    Option("food:PC", "after food"),
    Option("food:none", "no food instruction"),
)
FORM_CHOICES = (Option("form:tablet", "tablet"), Option("form:capsule", "capsule"))


def pattern_neighbours(code: str) -> tuple[str, ...]:
    """The code first, then the codes one step away; at most four.

    Positional codes: the positional choices that differ in exactly one position. Letter
    codes: the adjacent codes in OD, BD, TDS, QID order (HS pairs with OD, SOS stands alone).
    """
    code = code.strip().upper()
    if _POSITIONAL.fullmatch(code):
        near = tuple(
            other
            for other in _POSITIONAL_CHOICES
            if other != code and sum(a != b for a, b in zip(code, other, strict=True)) == 1
        )
    else:
        near = _LETTER_NEIGHBOURS.get(code, ())
    return ((code,) + near)[:MAX_PATTERN_NEIGHBOURS]


def _pattern_options(code: str | None) -> tuple[Option, ...]:
    """Neighbours of the code, or every choice (code first) when fewer than two exist."""
    if code:
        near = pattern_neighbours(code)
        if len(near) >= 2:
            return tuple(Option(f"pattern:{c}", c) for c in near)
        first = near[0]
        rest = tuple(c for c in PATTERN_CHOICES if c != first)
        return tuple(Option(f"pattern:{c}", c) for c in (first, *rest))
    return tuple(Option(f"pattern:{c}", c) for c in PATTERN_CHOICES)


def _low(confidence: float | None) -> bool:
    return confidence is not None and confidence < CONFIDENCE_AT


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _dose_agrees(value: Any, counts: tuple[float, ...]) -> bool:
    """True when the separately read dose equals every per-slot count of the positional pattern."""
    try:
        wanted = float(_text(value))
    except ValueError:
        return False
    return all(count == wanted for count in counts)


def _brand_doubt(match: Match, matcher: BrandMatcher, conf: float | None = None) -> Doubt | None:
    if match.tier == "near":
        keys = list(match.candidates)
        for key in match.candidates:
            for partner in matcher.partners(key):
                if partner not in keys:
                    keys.append(partner)
        return Doubt("brand", "near", _brand_options(keys, matcher))
    if match.tier == "exact" and match.sound_alike and match.family is not None:
        return Doubt("brand", "sound_alike", _brand_options([match.family, *match.sound_alike], matcher))
    if match.tier == "exact" and match.family is not None and _low(conf):
        # An exact match of a name that was barely legible: the family and its sound-alike partners are offered (CR-02).
        return Doubt("brand", "low_confidence", _brand_options([match.family, *matcher.partners(match.family)], matcher))
    return None


def _brand_options(keys: list[str], matcher: BrandMatcher) -> tuple[Option, ...]:
    names = tuple(Option(f"brand:{key}", matcher.label(key)) for key in keys[:MAX_BRAND_OPTIONS])
    return (*names, NONE_OF_THESE)


def _row_numbers(match: Match) -> set[float]:
    drug = match.drug
    assert drug is not None
    out: set[float] = set()
    for text in (drug.brand, drug.strength):
        out.update(float(n) for n in normalise_brand(text)[1])
    return out


def _strength_doubt(values: Mapping[str, Any], conf: float | None, match: Match, matcher: BrandMatcher) -> Doubt | None:
    written_strength = normalise_brand(_text(values.get("strength")))[1]
    written_all = normalise_brand(_text(values.get("brand")))[1] + written_strength
    if match.drug is not None:
        known = _row_numbers(match)
        stray = [n for n in written_strength if float(n) not in known]
        if stray:
            row_label = matcher.strength_label(match.drug)
            other = stray[0]
            return Doubt(
                "strength",
                "not_in_family",
                (Option(f"strength:{row_label}", row_label), Option(f"strength:other:{other}", f"{other} (not in Nadi's list)")),
            )
    if len(match.strengths) > 1:
        options = tuple(Option(f"strength:{s}", s) for s in match.strengths)
        if match.drug is None:
            return Doubt("strength", "ambiguous" if written_all else "missing", options)
        if _low(conf):
            return Doubt("strength", "low_confidence", options)
    elif _low(conf) and match.drug is not None and _text(values.get("strength")):
        # A family with one strength: the number was still barely legible, so Nadi asks for it rather than assume (CR-02).
        row_label = matcher.strength_label(match.drug)
        return Doubt("strength", "low_confidence", (Option(f"strength:{row_label}", row_label),))
    return None


def _form_doubt(values: Mapping[str, Any], conf: float | None, match: Match) -> Doubt | None:
    form = _text(values.get("form")).casefold()
    if not form:
        return None  # a missing form is defaulted (drugs.csv form, else tablet), never asked
    if match.tier == "exact" and _low(conf):
        known = {match.drug.form.casefold()} if match.drug else {row.form.casefold() for row in match.rows}
        if form not in known:
            return Doubt("form", "low_confidence", FORM_CHOICES)
    return None


def doubts_for(
    values: Mapping[str, Any],
    confidences: Mapping[str, float | None],
    match: Match,
    matcher: BrandMatcher,
    *,
    pattern_status: str,
    pattern_code: str | None,
    letter_code: bool,
    food_state: str,
    positional_counts: tuple[float, ...] = (),
) -> list[Doubt]:
    """Doubts in field order: brand, strength, form, pattern, dose_count, food.

    values: plain extracted values (brand, strength, form, dose_count, food), written text.
    confidences: field -> 0..1 or None. match: BrandMatcher.match(brand, strength).
    pattern_status: "ok" | "missing" (anything else is the schedule's concern, not a doubt).
    letter_code: True when the pattern is a letter code such as BD (needs a dose count).
    food_state: "unknown" | "none" (no instruction) | "set" (AC or PC present).
    positional_counts: the tablets per dose written into a positional pattern such as 1-0-1 (empty for letter codes).
    """
    if match.tier == "none":
        return [Doubt("brand", "unmatched", ())]

    doubts: list[Doubt] = []
    brand = _brand_doubt(match, matcher, confidences.get("brand"))
    if brand:
        doubts.append(brand)

    if match.tier == "exact":
        strength = _strength_doubt(values, confidences.get("strength"), match, matcher)
        if strength:
            doubts.append(strength)

    form = _form_doubt(values, confidences.get("form"), match)
    if form:
        doubts.append(form)

    if pattern_status == "missing":
        doubts.append(Doubt("pattern", "missing", _pattern_options(None)))
    elif pattern_status == "ok" and _low(confidences.get("pattern")):
        doubts.append(Doubt("pattern", "low_confidence", _pattern_options(pattern_code)))

    if letter_code:
        if values.get("dose_count") in (None, ""):
            doubts.append(Doubt("dose_count", "missing", DOSE_CHOICES))
        elif _low(confidences.get("dose_count")):
            doubts.append(Doubt("dose_count", "low_confidence", DOSE_CHOICES))
    elif positional_counts and pattern_status == "ok" and not any(d.field == "pattern" for d in doubts):
        # A positional pattern carries its own dose (2-0-1 is two tablets in the morning). A separately read dose that
        # is barely legible and disagrees with it means one of the two is wrong: the timing is asked again (CR-02).
        if _text(values.get("dose_count")) and _low(confidences.get("dose_count")) and not _dose_agrees(
            values.get("dose_count"), positional_counts
        ):
            doubts.append(Doubt("pattern", "low_confidence", _pattern_options(pattern_code)))

    if food_state == "unknown":
        doubts.append(Doubt("food", "unknown", FOOD_CHOICES))
    elif food_state == "set" and _low(confidences.get("food")):
        doubts.append(Doubt("food", "low_confidence", FOOD_CHOICES))
    elif food_state == "none" and _text(values.get("food")) and _low(confidences.get("food")):
        doubts.append(Doubt("food", "low_confidence", FOOD_CHOICES))  # a written "none" that was barely legible

    return doubts
