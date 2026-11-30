"""From extraction cards to Medicines, and what is known or doubtful about each one (RX-02, RX-04).

`to_medicines` turns the cards of app.samples.cards_from_response into Medicines. Every
field keeps its value, confidence, source and original value. `refresh` re-derives
everything that follows from the brand, strength, form and pattern (matched row, generic
ingredients, SOS, unsupported reason) and is the only place that does so, so a caregiver
correction can never leave a stale match behind. `medicine_doubts` is the doubt policy of
app.rx.doubt applied to one medicine, minus every field the caregiver has already settled.

Pure: no I/O, no clock.
"""

import dataclasses
from dataclasses import dataclass
from typing import Any

from app.rx.doubt import CONFIDENCE_AT, Doubt, doubts_for
from app.rx.ingredients import ingredient_names
from app.rx.matcher import Match, normalise_brand
from app.rx.model import Ctx, FieldState, Medicine
from app.samples import FIELDS, MedicineCard
from app.schedule.patterns import (
    ParsedPattern,
    normalise_form,
    parse_dose_count,
    parse_duration,
    parse_food,
    parse_pattern,
    unsupported_reason,
)

SOURCE_MATCH = "match"
SOURCE_EXTRACTED = "extracted"


@dataclass(frozen=True)
class Facts:
    """The schedule-relevant meaning of a medicine's current field values."""

    pattern: ParsedPattern
    food: str  # "AC" | "PC" | "none" | "unknown"
    duration: int | str | None  # days, "ongoing", or None (missing or unreadable)
    dose_count: float | None
    form: str | None


def text_of(value: Any) -> str:
    return "" if value is None else str(value).strip()


def values_of(med: Medicine) -> dict[str, Any]:
    return {name: med.fields[name].value for name in FIELDS}


def kept_unmatched(med: Medicine) -> bool:
    """The caregiver looked at Nadi's suggestions (or none were possible) and kept the name as written."""
    return med.fields["brand"].by_caregiver and med.matched_family is None


def facts(med: Medicine, ctx: Ctx) -> Facts:
    shorthand = ctx.ref.shorthand
    return Facts(
        pattern=parse_pattern(text_of(med.fields["pattern"].value), shorthand),
        food=parse_food(text_of(med.fields["food"].value), shorthand),
        duration=parse_duration(med.fields["duration_days"].value, shorthand),
        dose_count=parse_dose_count(med.fields["dose_count"].value),
        form=normalise_form(text_of(med.fields["form"].value), shorthand),
    )


def match_for(med: Medicine, ctx: Ctx) -> Match:
    """The brand match for the medicine as it stands now.

    A brand the caregiver chose is resolved straight to that family (no fuzzy re-score that
    could demote it to "near" again); a name the caregiver kept as written stays unmatched.
    """
    matcher = ctx.matcher
    brand = text_of(med.fields["brand"].value)
    strength = text_of(med.fields["strength"].value) or None
    brand_state = med.fields["brand"]
    if brand_state.by_caregiver and med.matched_family in matcher.keys:
        key = med.matched_family
        rows = matcher.family(key)
        written = normalise_brand(strength or "")[1]
        if len(rows) == 1:
            drug = rows[0]
        else:
            hits = [row for row in rows if matcher.strength_label(row) in written]
            drug = hits[0] if len(hits) == 1 else None
        return Match(
            tier="exact",
            query=normalise_brand(brand)[0],
            family=key,
            label=matcher.label(key),
            rows=rows,
            strengths=matcher.strengths(key),
            drug=drug,
            candidates=(),
            sound_alike=matcher.partners(key),
            score=100.0,
            margin=100.0,
        )
    found = matcher.match(brand, strength)
    if brand_state.by_caregiver:
        return dataclasses.replace(found, tier="none", family=None, label="", rows=(), strengths=(), drug=None, candidates=())
    return found


def row_numbers(drug: Any) -> set[float]:
    out: set[float] = set()
    for text in (drug.brand, drug.strength):
        out.update(float(n) for n in normalise_brand(text)[1])
    return out


def written_numbers(value: Any) -> set[float]:
    """The number tokens in a written strength or brand, e.g. "625" or "400 mg"."""
    return {float(n) for n in normalise_brand(text_of(value))[1]}


def strength_outside_list(med: Medicine, ctx: Ctx) -> bool:
    """True when a caregiver-settled strength is not one of the matched family's strengths."""
    state = med.fields["strength"]
    if med.matched_family is None or not state.by_caregiver or state.value in (None, ""):
        return False
    written = written_numbers(state.value)
    if not written:
        return False
    known: set[float] = set()
    for row in ctx.matcher.family(med.matched_family):
        known |= row_numbers(row)
    return not written <= known


def refresh(med: Medicine, ctx: Ctx) -> None:
    """Re-derive match data, filled strength and form, SOS and the unsupported reason (in place)."""
    match = match_for(med, ctx)
    med.match_tier = match.tier
    med.matched_family = match.family
    drug = match.drug
    if drug is not None and strength_outside_list(med, ctx):
        drug = None  # the written strength is not this row's: its composition is not shown
    med.matched_brand = drug.brand if drug is not None else None
    med.generic_ingredients = drug.generic_ingredients if drug is not None else None
    if drug is not None:
        med.ingredients = list(ingredient_names(drug.generic_ingredients))
    elif match.rows:
        sets = {ingredient_names(row.generic_ingredients) for row in match.rows}
        med.ingredients = list(next(iter(sets))) if len(sets) == 1 else []
    else:
        med.ingredients = []

    if match.tier == "exact":
        strength = med.fields["strength"]
        if len(match.rows) == 1 and text_of(strength.value) == "" and not strength.by_caregiver:
            med.fields["strength"] = FieldState(
                value=match.rows[0].strength, confidence=None, source=SOURCE_MATCH, original=strength.original
            )
    form = med.fields["form"]
    if not form.by_caregiver and (text_of(form.value) == "" or form.source == SOURCE_MATCH):
        # Never ask tablet or capsule: use the form drugs.csv lists for the matched medicine, else tablet. A default
        # filled here is re-derived on every refresh, so choosing another brand never keeps the old brand's form.
        row_forms = {row.form.strip().lower() for row in match.rows} if match.tier == "exact" else set()
        default = "tablet" if not row_forms or "tablet" in row_forms else sorted(row_forms)[0]
        med.fields["form"] = FieldState(value=default, confidence=None, source=SOURCE_MATCH, original=form.original)

    parsed = parse_pattern(text_of(med.fields["pattern"].value), ctx.ref.shorthand)
    med.is_sos = parsed.status == "sos"
    reason = unsupported_reason(
        form=text_of(med.fields["form"].value) or None,
        pattern=text_of(med.fields["pattern"].value) or None,
        brand=text_of(med.fields["brand"].value),
        ingredients=med.ingredients,
        shorthand=ctx.ref.shorthand,
    )
    listed = listed_form_reason(med, match, ctx)
    if listed is not None and reason != "insulin" and (reason is None or reason not in _form_reasons(ctx)):
        reason = listed  # CR-03: what drugs.csv says the medicine is outranks a written "tablet" (and a pattern reason)
    med.unsupported_reason = reason


def _form_reasons(ctx: Ctx) -> frozenset[str]:
    return frozenset({*ctx.ref.shorthand.get("forms_unsupported", {}), "form"})


def listed_form_reason(med: Medicine, match: Match, ctx: Ctx) -> str | None:
    """Why the matched drugs.csv row's own form is not a tablet or capsule Nadi can schedule, or None (CR-03).

    A resolved row speaks for itself. When the strength left several rows and their forms differ, a written form
    that is one of theirs picks among them; otherwise every listed form counts, so a syrup is never scheduled.
    """
    if match.tier != "exact" or not match.rows:
        return None
    if match.drug is not None:
        listed = {match.drug.form.strip().lower()}
    else:
        listed = {row.form.strip().lower() for row in match.rows}
        written = normalise_form(text_of(med.fields["form"].value), ctx.ref.shorthand)
        if len(listed) > 1 and written in listed:
            listed = {written}
    for form in sorted(listed):
        reason = unsupported_reason(form=form, pattern=None, brand="", ingredients=(), shorthand=ctx.ref.shorthand)
        if reason is not None:
            return reason
        if form not in ("tablet", "capsule"):
            return "form"  # a listed form Nadi does not know is never scheduled either
    return None


def to_medicines(cards: list[MedicineCard], ctx: Ctx) -> list[Medicine]:
    """One pending Medicine per card, ids m1, m2, ... in prescription order."""
    medicines: list[Medicine] = []
    for index, card in enumerate(cards, start=1):
        fields: dict[str, FieldState] = {}
        for name in FIELDS:
            view = card.fields.get(name)
            if view is None:
                fields[name] = FieldState()
                continue
            fields[name] = FieldState(
                value=view.value, confidence=view.confidence, source=SOURCE_EXTRACTED, original=view.value
            )
        med = Medicine(id=f"m{index}", position=index, origin="extracted", fields=fields)
        refresh(med, ctx)
        medicines.append(med)
    return medicines


def duration_doubt(med: Medicine, ctx: Ctx) -> str | None:
    """Why the duration must be asked: "missing" (none or unreadable, CONF-05), "low_confidence" (CR-02) or None.

    An SOS or unsupported medicine has no course length. A value the caregiver settled is never asked again. A
    duration read from the photo below the confidence threshold, or with no confidence at all (WR-06), is asked as a
    closed choice that lists the value as read, never spoken as fact.
    """
    if med.is_sos or med.unsupported_reason is not None:
        return None
    state = med.fields["duration_days"]
    if facts(med, ctx).duration is None:
        return "missing"
    if state.by_caregiver:
        return None
    return "low_confidence" if low_confidence(state) else None


def needs_duration(med: Medicine, ctx: Ctx) -> bool:
    """A scheduled medicine whose duration is missing, unreadable or barely legible must be asked (CONF-05, CR-02)."""
    return duration_doubt(med, ctx) is not None


def policy_confidence(state: FieldState) -> float | None:
    """The confidence the doubt policy judges (WR-06).

    The one read from the photo; 0.0 for a value that was read from the photo but came with no confidence at all
    (the live response shape may differ from what the normaliser knows), so a missing score is doubtful, never
    confident. None means "nothing to judge": a field filled from drugs.csv, settled by the caregiver, or empty.
    """
    if state.confidence is not None:
        return state.confidence
    if state.source == SOURCE_EXTRACTED and text_of(state.value):
        return 0.0
    return None


def low_confidence(state: FieldState) -> bool:
    confidence = policy_confidence(state)
    return confidence is not None and confidence < CONFIDENCE_AT


def medicine_doubts(med: Medicine, ctx: Ctx) -> list[Doubt]:
    """The doubts still open for this medicine: the policy's, minus fields the caregiver settled."""
    match = match_for(med, ctx)
    f = facts(med, ctx)
    values = values_of(med)
    confidences = {name: policy_confidence(med.fields[name]) for name in FIELDS}
    letter_code = any(count is None for _meal, count in f.pattern.slots)
    pattern_status = "missing" if f.pattern.status == "missing" else "ok" if f.pattern.status in ("ok", "sos") else "other"
    food_state = {"unknown": "unknown", "none": "none"}.get(f.food, "set")
    # A kept (unmatched) name still needs form, pattern, dose and food settled: ask them as for a near match.
    policy_match = dataclasses.replace(match, tier="near") if kept_unmatched(med) else match
    doubts = doubts_for(
        values,
        confidences,
        policy_match,
        ctx.matcher,
        pattern_status=pattern_status,
        pattern_code=f.pattern.code,
        letter_code=letter_code,
        food_state=food_state,
        positional_counts=tuple(count for _meal, count in f.pattern.slots if count is not None),
    )
    return [d for d in doubts if not med.fields[d.field].by_caregiver]
