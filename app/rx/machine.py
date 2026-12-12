"""The confirmation reducer: one prescription, one medicine at a time, never a guess (CONF-03, CONF-04).

Everything here is pure. `now` and the meal times arrive in `Ctx`; nothing reads a clock,
a file or the network. The only way a Session changes is `apply_input` (or `reopen`), and
each call returns a new Session plus the `RxTurn` the screen and the voice need.

Per medicine (D-01): the sentence is said without any doubtful field, then each doubt is
asked as a closed choice, then (if missing) the duration, then the whole sentence ends
"Is that correct?". A closed choice accepts only one of its own options.
"""

import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.calls.turns import Say
from app.refdata.loader import phrase
from app.rx.doubt import DOSE_CHOICES, FOOD_CHOICES, NONE_OF_THESE, PATTERN_CHOICES, Option
from app.rx.extraction import (
    Facts,
    facts,
    duration_doubt,
    medicine_doubts,
    needs_duration,
    refresh,
    row_numbers,
    strength_outside_list,
    text_of,
    to_medicines,
    written_numbers,
)
from app.rx.ingredients import shared_ingredients
from app.rx.model import Awaiting, Ctx, FieldState, Input, Medicine, OptionOut, RxTurn, Session
from app.rx.utterance import Parsed, ParseCtx
from app.rx.readback import (
    NOT_SCHEDULED_LINE,
    SOS_TIMES_LINE,
    ask,
    chat_duration_options,
    chat_timing_options,
    dates_line,
    display_brand,
    dose_groups,
    dup_caution,
    fill,
    join_and,
    line,
    localise,
    option_label,
    question,
    reask,
    sentence,
    times_line,
)
from app.samples import FIELDS, HAND_WRITTEN_LABEL, NOT_READ, RECORDED_LABEL, MedicineCard, confidence_level
from app.schedule.engine import course_dates
from app.schedule.patterns import (
    CORRECTABLE_REASONS,
    POSITION_MEALS,
    normalise_form,
    parse_dose_count,
    parse_duration,
    parse_food,
    parse_pattern,
    resolve_slots,
)

__all__ = [
    "Ctx",
    "DURATION_CHOICES",
    "EditInvalid",
    "FinaliseError",
    "InvalidInput",
    "add_medicine",
    "apply_input",
    "check_saveable",
    "edit_medicine",
    "finalise_rows",
    "is_locked",
    "new_session",
    "next_turn",
    "parse_ctx",
    "proposal_is_valid",
    "remove_medicine",
    "reask_incomplete",
    "reopen",
    "start",
    "validate_edit",
    "view",
]

DURATION_CHOICES: tuple[Option, ...] = (
    *(Option(f"duration:{days}", f"{days} days") for days in (5, 7, 10, 14, 30)),
    Option("duration:ongoing", "Ongoing"),
)


def duration_options(med: Medicine, ctx: Ctx) -> tuple[Option, ...]:
    """The closed choice for the duration: the standard lengths, led by the value as read when it is only doubtful.

    A missing duration has nothing to lead with. A barely legible one (CR-02) is offered first so one tap keeps it,
    next to every other length and Ongoing; it is never spoken as fact and a bare yes cannot pick it.
    """
    read = facts(med, ctx).duration
    if read is None or duration_doubt(med, ctx) != "low_confidence":
        return DURATION_CHOICES
    first = Option(f"duration:{read}", "Ongoing" if read == "ongoing" else f"{read} days")
    return (first, *(option for option in DURATION_CHOICES if option.id != first.id))


ADDED_LABEL = "Added by caregiver"
NOTE_STRENGTH = "Strength not in Nadi's list \u2014 confirmed by caregiver"
NOTE_UNMATCHED = "Not in Nadi's medicine list \u2014 ingredients not known"
_SNAPSHOT_KEYS = {
    "fields", "matched_family", "matched_brand", "generic_ingredients", "ingredients",
    "match_tier", "unsupported_reason", "is_sos", "note",
}  # fmt: skip
_CHANGE_FIELDS = ("brand", "strength", "pattern", "dose_count", "food", "duration_days")
_INTENTS = ("yes", "no", "unclear")


class InvalidInput(ValueError):
    """The answer is not one of the options Nadi is waiting for (or not allowed here)."""


class EditInvalid(InvalidInput):
    """A typed correction has invalid fields; `errors` maps each field to a message and nothing was changed."""

    def __init__(self, errors: dict[str, str]) -> None:
        super().__init__("; ".join(f"{name}: {message}" for name, message in errors.items()))
        self.errors = errors


class FinaliseError(ValueError):
    """The schedule cannot be saved yet; the message says why."""


# -- building and rendering ---------------------------------------------------


def new_session(
    *,
    prescription_id: str,
    lang: str,
    source: str,
    sample_id: str | None,
    provenance_kind: str,
    provenance_line: str,
    cards: list[MedicineCard],
    ctx: Ctx,
    mode: str = "readback",
) -> Session:
    _timing_from_food_text(cards, ctx)
    return Session(
        mode=mode,  # type: ignore[arg-type]
        prescription_id=prescription_id,
        lang=lang,
        source=source,  # type: ignore[arg-type]
        sample_id=sample_id,
        provenance_kind=provenance_kind,  # type: ignore[arg-type]
        provenance_line=provenance_line,
        medicines=to_medicines(cards, ctx),
    )


def _timing_from_food_text(cards: list[MedicineCard], ctx: Ctx) -> None:
    """Document AI sometimes writes "with evening meal" in the food field and leaves the pattern empty.

    When the pattern is blank and that text names a meal, the text is the timing: move it to the pattern and drop it
    from food (it is not before/after food), so the caregiver is not asked for what the prescription already says.
    """
    for card in cards:
        pattern, food = card.fields.get("pattern"), card.fields.get("food")
        if pattern is None or food is None or text_of(pattern.value):
            continue
        said = text_of(food.value)
        if said and parse_pattern(said, ctx.ref.shorthand).status == "ok":
            card.fields["pattern"] = food.model_copy()
            card.fields["food"] = food.model_copy(update={"value": None, "display": "", "confidence": 0.0, "level": confidence_level(0.0)})


def _med(session: Session, medicine_id: str | None) -> Medicine:
    for med in session.medicines:
        if med.id == medicine_id:
            return med
    raise InvalidInput(f"no medicine {medicine_id!r} in this prescription")


def _turn(session: Session, ctx: Ctx, say: list[Say]) -> RxTurn:
    kind = session.awaiting.kind
    return RxTurn(
        prescription_id=session.prescription_id,
        version=session.version,
        status="summary" if kind == "summary" else "done" if kind == "done" else "confirming",
        lang=session.lang,
        say=say,
        awaiting=session.awaiting,
        view=view(session, ctx),
    )


def _title(med: Medicine, ctx: Ctx) -> str:
    return display_brand(med, ctx) or ("New medicine" if med.origin == "caregiver" else "Brand not read")


def view(session: Session, ctx: Ctx) -> dict[str, Any]:
    """What the screen shows: every medicine card with per-field value, level and doubt mark."""
    medicines = []
    for med in session.medicines:
        doubtful = {d.field for d in medicine_doubts(med, ctx)} if med.status == "pending" else set()
        duration_marked = med.status == "pending" and duration_doubt(med, ctx) is not None
        fields = {}
        for name in FIELDS:
            state = med.fields[name]
            shown = state.value
            if isinstance(shown, float) and shown.is_integer():
                shown = int(shown)
            fields[name] = {
                "value": state.value,
                "display": text_of(shown) or NOT_READ,
                "confidence": state.confidence,
                "level": confidence_level(state.confidence),
                "source": state.source,
                "doubtful": name in doubtful or (name == "duration_days" and duration_marked),
                # What the photo said, kept so the review screen can show "Printed: ..." beside a different current value.
                "printed": text_of(state.original) or None,
            }
        medicines.append(
            {
                "id": med.id,
                "position": med.position,
                "title": _title(med, ctx),
                "status": med.status,
                "source": med.origin,
                "fields": fields,
                "matched_brand": med.matched_brand,
                "generic_ingredients": med.generic_ingredients,
                "ingredients": list(med.ingredients),
                "match_tier": med.match_tier,
                "unsupported_reason": med.unsupported_reason,
                "locked": is_locked(med),
                "is_sos": med.is_sos,
                "pending_edit": med.pending_edit is not None,
                "note": med.note,
                "highlight": med.id == session.cursor,
                "added_label": ADDED_LABEL if med.origin == "caregiver" else None,
                "open": _is_open(med, ctx),
                "slots": _slot_list(med, ctx),
                "strength_options": list(ctx.matcher.strengths(med.matched_family)) if med.matched_family else [],
            }
        )
    return {
        "medicines": medicines,
        "cursor": session.cursor,
        "provenance": {"kind": session.provenance_kind, "line": session.provenance_line},
        "source": session.source,
        "summary": _summary(session, ctx) if session.awaiting.kind == "summary" else None,
    }


def _slot_list(med: Medicine, ctx: Ctx) -> list[dict[str, Any]]:
    """[{meal, count}] for a readable daily pattern; empty for SOS, unsupported or an unreadable one."""
    if med.is_sos or med.unsupported_reason is not None:
        return []
    f = facts(med, ctx)
    try:
        return [{"meal": meal, "count": count} for meal, count in resolve_slots(f.pattern, f.dose_count)]
    except ValueError:
        return []


# -- the summary: what will be saved, computed by the same calls that save it ----------


@dataclass(frozen=True)
class Plan:
    """When a scheduled medicine rings and for how long: the one calculation behind the summary and the saved rows."""

    slots: tuple[tuple[str, float], ...]
    food: str | None  # "AC", "PC" or None (no food instruction)
    start: date
    end: date | None  # inclusive; None = ongoing


def _plan(med: Medicine, ctx: Ctx) -> Plan | None:
    """None for an SOS or unsupported medicine (Nadi never rings for it, SCHED-03, SCHED-05).

    Raises FinaliseError when a scheduled medicine has no duration or no usable timing.
    """
    if med.is_sos or med.unsupported_reason is not None:
        return None
    f: Facts = facts(med, ctx)
    if f.duration is None:
        raise FinaliseError(f"{display_brand(med, ctx)} has no duration")
    try:
        slots = resolve_slots(f.pattern, f.dose_count)
    except ValueError as exc:
        raise FinaliseError(f"{display_brand(med, ctx)} has no usable timing ({exc})") from exc
    food = f.food if f.food in ("AC", "PC") else None
    start, end = course_dates([meal for meal, _count in slots], food, ctx.meals, ctx.now, f.duration)
    return Plan(slots=slots, food=food, start=start, end=end)


def _provenance_label(session: Session, med: Medicine) -> str | None:
    """The honesty label on a summary card (D-16): where this card's data came from."""
    if med.origin == "caregiver":
        return ADDED_LABEL
    if session.provenance_kind == "hand_written":
        return HAND_WRITTEN_LABEL
    if session.provenance_kind == "recorded":
        return RECORDED_LABEL
    return None


def _has_confirmed_sos(session: Session) -> bool:
    return any(m.is_sos and m.status == "confirmed" for m in session.medicines)


def _duplicate_ingredients(session: Session) -> list[tuple[str, int]]:
    """(ingredient, how many medicines) for each ingredient two or more confirmed, matched medicines share (CONF-07).

    A medicine takes part only when Nadi knows its ingredients from its own list; an unmatched
    one, or one kept as written, never does.
    """
    items = [
        (m.id, m.generic_ingredients or " + ".join(m.ingredients))
        for m in session.medicines
        if m.status == "confirmed" and m.match_tier != "none" and (m.generic_ingredients or m.ingredients)
    ]
    return [(shared.ingredient, len(shared.medicine_ids)) for shared in shared_ingredients(items)]


def _summary(session: Session, ctx: Ctx) -> dict[str, Any]:
    cards: list[dict[str, Any]] = []
    entries: list[tuple[str, str, float, str]] = []
    first_day: date | None = None
    for med in sorted((m for m in session.medicines if m.status != "removed"), key=lambda m: m.position):
        name = _title(med, ctx)
        card: dict[str, Any] = {
            "id": med.id,
            "name": name,
            "ingredients_line": " + ".join(med.ingredients),
            "times_line": None,
            "dates_line": None,
            "note": med.note,
            "provenance_label": _provenance_label(session, med),
            "kind": "scheduled",
            "unsupported_reason": med.unsupported_reason,
        }
        if med.unsupported_reason is not None:
            card.update(kind="unsupported", times_line=NOT_SCHEDULED_LINE)
        elif med.is_sos:
            card.update(kind="sos", times_line=SOS_TIMES_LINE)
        else:
            try:
                plan = _plan(med, ctx)
            except FinaliseError as exc:
                card.update(kind="incomplete", times_line=str(exc))
            else:
                assert plan is not None
                card.update(
                    times_line=times_line(plan.slots, plan.food, ctx.meals, plan.start),
                    dates_line=dates_line(plan.start, plan.end),
                )
                first_day = plan.start if first_day is None else min(first_day, plan.start)
                entries.extend((name, meal, count, plan.food or "none") for meal, count in plan.slots)
        cards.append(card)
    # Ring times of a meal do not depend on the day (only the date they belong to does).
    groups = dose_groups(entries, ctx.meals, first_day) if first_day is not None else []
    sos_note = line("sos_explain", session.lang, ctx).text if _has_confirmed_sos(session) else None
    cautions = [
        {"ingredient": ingredient, "count": count, "text": dup_caution(ingredient, count, session.lang, ctx).text}
        for ingredient, count in _duplicate_ingredients(session)
    ]
    return {"medicines": cards, "groups": groups, "sos_note": sos_note, "dup_cautions": cautions}


# -- prompting (what Nadi says and waits for next) ------------------------------


def _options(ids: list[str], lang: str) -> list[OptionOut]:
    return [OptionOut(id=i, label=option_label(i, i, lang)) for i in ids]


def _confirm_options(med: Medicine, lang: str) -> list[OptionOut]:
    return _options(["correct", "change"] + (["undo"] if med.pending_edit else []), lang)


def _unmatched_lines(session: Session, ctx: Ctx) -> list[Say]:
    return [line("rb_unmatched", session.lang, ctx), line("ask_unmatched_next", session.lang, ctx)]


def _unsupported_lines(session: Session, med: Medicine, ctx: Ctx) -> list[Say]:
    brand = display_brand(med, ctx) or "Brand not read"
    return [line("unsupported_line", session.lang, ctx, brand=brand), line("ask_unsupported_next", session.lang, ctx)]


def _unsupported_options(med: Medicine, lang: str) -> list[OptionOut]:
    options = [OptionOut(id="keep", label=option_label("keep_unsupported", "keep", lang)), *_options(["remove"], lang)]
    if med.unsupported_reason in CORRECTABLE_REASONS:
        options += localise([Option(f"pattern:{code}", code) for code in PATTERN_CHOICES], lang)
    if med.pending_edit is not None:
        options += _options(["undo"], lang)
    return options


def _chat_name(session: Session, med: Medicine, ctx: Ctx) -> str:
    """How the chat names a medicine whose name may be in doubt: never a doubtful brand or strength as fact."""
    found = medicine_doubts(med, ctx) if med.status == "pending" else []
    doubts = {d.field for d in found}
    if "brand" in doubts:
        # A name that was read but is not on the list is shown as read (it is kept as written); only a name with
        # suggestions to choose from, or none read at all, is "medicine N" until it is settled.
        unmatched = any(d.field == "brand" and not d.options for d in found)
        written = text_of(med.fields["brand"].value) if unmatched else ""
        return written or fill(phrase(ctx.ref, session.lang, "chat_medicine_n"), number=med.position)
    name = display_brand(med, ctx, omit_strength="strength" in doubts)
    return name or fill(phrase(ctx.ref, session.lang, "chat_medicine_n"), number=med.position)


def _chat_about(session: Session, med: Medicine, ctx: Ctx) -> Say:
    return line("chat_about", session.lang, ctx, name=_chat_name(session, med, ctx))


def _prompt(session: Session, med: Medicine, ctx: Ctx, *, first: bool, read_back: bool = False) -> list[Say]:
    """Decide what this medicine needs next, set `awaiting` and return the lines to say.

    first=True says the sentence (without doubtful fields) before the first question; later
    questions for the same medicine are asked on their own. Order: unsupported, doubts,
    missing duration, then the full read-back.

    Chat mode (Phase 2.1, D-03) asks the same closed choices but never reads a medicine out: each question is
    introduced by `chat_about` naming the medicine, and a medicine with no doubt, no missing duration and no pending
    edit is confirmed silently. `read_back=True` forces the Phase 2 read-back (Undo, Keep it, reopen).
    """
    lang = session.lang
    chat = session.mode == "chat"
    session.cursor = med.id
    if med.origin == "caregiver" and not text_of(med.fields["brand"].value):
        # A medicine the caregiver added and has not filled in yet: wait for the form (D-04).
        session.awaiting = Awaiting(kind="edit", medicine_id=med.id)
        return [line("ask_fill_in", lang, ctx)]
    if med.unsupported_reason is not None and chat and med.unsupported_reason in CORRECTABLE_REASONS:
        # The timing could not be read: the chat asks it in plain words (never 1-0-1 or BD). Remove is offered because
        # a medicine whose timing is never given cannot be scheduled.
        return _ask_when(session, med, ctx, reason="pattern_unreadable")
    if med.unsupported_reason is not None:
        # Nadi never schedules this (SCHED-05): keep it without reminders or remove it. "keep" is the id the
        # screen sends; the label says what it means. Only an unreadable pattern can be fixed, by picking
        # one of the known patterns; a clinical reason (weekly, syrup, insulin, ...) has no edit that makes it daily.
        session.awaiting = Awaiting(
            kind="confirm", medicine_id=med.id, reason="unsupported", options=_unsupported_options(med, lang)
        )
        return _unsupported_lines(session, med, ctx)
    doubts = medicine_doubts(med, ctx)
    if doubts:
        doubt = doubts[0]
        if doubt.field == "brand" and not doubt.options:
            if chat and text_of(med.fields["brand"].value):
                # A readable name that is not on the list is kept as written, with no keep/remove question.
                return _keep_unmatched(session, med, ctx, "caregiver_auto", None)
            return _to_brand_free(session, med, ctx, reason="unmatched")
        if chat and doubt.field == "pattern":
            return _ask_when(session, med, ctx, reason=doubt.reason)
        lines: list[Say] = []
        if chat:
            if doubt.field != "brand":  # a brand question lists its own options by name
                lines.append(_chat_about(session, med, ctx))
        elif first:
            said = sentence(med, lang, ctx, omit={d.field for d in doubts})
            if said is not None:
                lines.append(said)
        lines.append(question(doubt, med, lang, ctx))
        session.awaiting = Awaiting(
            kind="field",
            medicine_id=med.id,
            field=doubt.field,
            reason=doubt.reason,
            options=localise(doubt.options, lang),
        )
        return lines
    if needs_duration(med, ctx):
        lines = []
        if chat:
            lines.append(_chat_about(session, med, ctx))
        else:
            said = sentence(med, lang, ctx, omit={"duration_days"})
            if said is not None:
                lines.append(said)
        lines.append(line("ask_duration", lang, ctx))
        session.awaiting = Awaiting(
            kind="duration",
            medicine_id=med.id,
            field="duration_days",
            options=localise(duration_options(med, ctx), lang),
        )
        return lines
    if chat and med.pending_edit is None and not read_back:
        # Nothing here is in doubt: confirm without reading it out. The "Got it." is kept only right after an
        # answer (first=False); arriving here silently from _advance says nothing for this medicine.
        said_lines = _confirm(session, med, ctx, "chat")  # via "chat": nobody was read this medicine
        return said_lines if not first else said_lines[1:]
    said = sentence(med, lang, ctx, ask=True)
    session.awaiting = Awaiting(kind="confirm", medicine_id=med.id, options=_confirm_options(med, lang))
    return [said] if said is not None else []


def _pattern_chips(session: Session, med: Medicine, ctx: Ctx, reason: str | None) -> list[OptionOut]:
    """The plain-language timing chips for the chat. A barely legible read leads, so one tap keeps it."""
    lead = facts(med, ctx).pattern.code if reason == "low_confidence" else None
    return chat_timing_options(session.lang, lead=lead, removable=reason == "pattern_unreadable")


def _ask_when(session: Session, med: Medicine, ctx: Ctx, *, reason: str) -> list[Say]:
    """The chat's one plain timing question, "When do you take {name}?", with Morning / Afternoon / Night chips."""
    session.cursor = med.id
    session.awaiting = Awaiting(
        kind="field", medicine_id=med.id, field="pattern", reason=reason, options=_pattern_chips(session, med, ctx, reason)
    )
    return [line("chat_ask_when", session.lang, ctx, name=_chat_name(session, med, ctx))]


def _ask_days(session: Session, med: Medicine, ctx: Ctx) -> list[Say]:
    """The chat's plain duration question for a plan that has none: 5 days / 1 week / 1 month / until the doctor says stop."""
    session.cursor = med.id
    session.awaiting = Awaiting(
        kind="duration", medicine_id=med.id, field="duration_days", reason="duration_gap",
        options=chat_duration_options(session.lang),
    )  # fmt: skip
    return [line("chat_ask_days", session.lang, ctx, name=_chat_name(session, med, ctx))]


def _plan_gap(med: Medicine, ctx: Ctx) -> str | None:
    """What stops a kept, scheduled medicine from being saved: "duration", "timing" or None (the _plan checks)."""
    try:
        _plan(med, ctx)
    except FinaliseError:
        return "duration" if facts(med, ctx).duration is None else "timing"
    return None


def _ask_gap(session: Session, ctx: Ctx) -> list[Say] | None:
    """The first kept medicine whose plan could not be saved, asked as one plain question; None when every plan is whole.

    The summary (and the setup call after it) must never be reached with a plan finalise_rows would refuse.
    """
    for med in sorted((m for m in session.medicines if m.status != "removed"), key=lambda m: m.position):
        gap = _plan_gap(med, ctx)
        if gap is None:
            continue
        med.status = "pending"  # asked again, then confirmed again by the answer
        med.confirmed_via = None
        return _ask_days(session, med, ctx) if gap == "duration" else _ask_when(session, med, ctx, reason="timing_gap")
    return None


def _to_brand_free(session: Session, med: Medicine, ctx: Ctx, *, reason: str) -> list[Say]:
    """The name is not on Nadi's list (or the caregiver said none of the suggestions): keep it as written or remove it."""
    session.cursor = med.id
    session.awaiting = Awaiting(
        kind="brand_free",
        medicine_id=med.id,
        field="brand",
        reason=reason,
        options=_options(["keep", "remove"], session.lang),
    )
    if session.mode == "chat" and not text_of(med.fields["brand"].value):
        return [line("chat_ask_name", session.lang, ctx, number=med.position)]  # nothing was read: ask the name once
    return [*_chat_written(session, med, ctx), *_unmatched_lines(session, ctx)]


def _chat_written(session: Session, med: Medicine, ctx: Ctx) -> list[Say]:
    """In chat mode, "About <name as written>:" before the unmatched question (the name is only ever a slot value)."""
    if session.mode != "chat":
        return []
    written = text_of(med.fields["brand"].value) or fill(phrase(ctx.ref, session.lang, "chat_medicine_n"), number=med.position)
    return [line("chat_about", session.lang, ctx, name=written)]


def _advance(session: Session, ctx: Ctx) -> list[Say]:
    """Move to the first pending medicine, or to the summary when none is left.

    Just before the summary Nadi says, once per prescription, what an SOS medicine means (SCHED-03) and,
    once, the duplicate-ingredient caution (CONF-07). A card reopened and confirmed again repeats neither;
    the summary keeps showing both.
    """
    for med in session.medicines:
        if med.status == "pending":
            return _prompt(session, med, ctx, first=True)
    if session.mode == "chat":
        gap = _ask_gap(session, ctx)
        if gap is not None:
            return gap
    session.cursor = None
    session.awaiting = Awaiting(kind="summary")
    lines: list[Say] = []
    if session.mode == "chat":
        # Chat says the caution once and nothing else: the plan is told on the setup call (D-03, D-05).
        if not session.dup_cautioned:
            shared = _duplicate_ingredients(session)
            lines.extend(dup_caution(ingredient, count, session.lang, ctx) for ingredient, count in shared)
            session.dup_cautioned = bool(shared)
        return lines
    if _has_confirmed_sos(session) and not session.sos_explained:
        lines.append(line("sos_explain", session.lang, ctx))
        session.sos_explained = True
    if not session.dup_cautioned:
        shared = _duplicate_ingredients(session)
        lines.extend(dup_caution(ingredient, count, session.lang, ctx) for ingredient, count in shared)
        session.dup_cautioned = session.dup_cautioned or bool(shared)
    return [*lines, line("rx_summary", session.lang, ctx)]


def start(session: Session, ctx: Ctx) -> tuple[Session, RxTurn]:
    """Open the dialog: the intro, then the first medicine."""
    s = session.model_copy(deep=True)
    if s.mode == "chat":
        return s, _turn(s, ctx, _chat_start_lines(s, ctx))
    say = [line("rx_intro", s.lang, ctx), *_advance(s, ctx)]
    return s, _turn(s, ctx, say)


def _is_open(med: Medicine, ctx: Ctx) -> bool:
    """Whether Nadi must ask the sender about this medicine: unsupported, a doubt, or a missing or doubtful duration."""
    if med.status != "pending":
        return False
    return med.unsupported_reason is not None or bool(medicine_doubts(med, ctx)) or needs_duration(med, ctx)


def _chat_start_lines(s: Session, ctx: Ctx) -> list[Say]:
    """What the chat says first: what was found (no doubtful value as fact), a heads-up if anything is open, then the first question."""
    kept = sorted((m for m in s.medicines if m.status != "removed"), key=lambda m: m.position)
    names = [_chat_name(s, m, ctx) for m in kept]
    if len(kept) == 1:
        found = line("chat_found_one", s.lang, ctx, names=names[0])
    else:
        found = line("chat_found_many", s.lang, ctx, count=len(kept), names=join_and(names, s.lang, ctx))
    lines = [found]
    if any(_is_open(m, ctx) for m in kept):
        lines.append(line("chat_check", s.lang, ctx))
    return [*lines, *_advance(s, ctx)]


# -- applying answers ----------------------------------------------------------

_SCHEDULABLE_FORMS = ("tablet", "capsule")


def _refresh(med: Medicine, ctx: Ctx) -> None:
    """extraction.refresh, plus: a form the caregiver typed that is not a tablet or capsule is not scheduled (SCHED-05).

    Tap choices only offer tablet and capsule, so this only ever fires for a typed form.
    """
    refresh(med, ctx)
    typed = med.fields["form"]
    if med.unsupported_reason is None and typed.by_caregiver and text_of(typed.value).lower() not in _SCHEDULABLE_FORMS:
        med.unsupported_reason = "form"


def _set_field(med: Medicine, name: str, value: Any, source: str) -> None:
    med.fields[name] = FieldState(value=value, confidence=None, source=source, original=med.fields[name].original)


def _set_field_empty(med: Medicine, name: str) -> None:
    med.fields[name] = FieldState(value=None, confidence=None, source="extracted", original=med.fields[name].original)


def _apply_option(med: Medicine, option_id: str, ctx: Ctx, source: str) -> None:
    """Set the field an option names. The caller has checked the option is one of the awaiting options."""
    kind, _, rest = option_id.partition(":")
    if kind == "brand":
        if rest not in ctx.matcher.keys:
            raise InvalidInput(f"unknown medicine option {option_id!r}")
        _set_field(med, "brand", ctx.matcher.label(rest), source)
        med.matched_family = rest
        known = {n for row in ctx.matcher.family(rest) for n in row_numbers(row)}
        written = written_numbers(med.fields["strength"].value)
        if not written or not written <= known:
            _set_field_empty(med, "strength")  # a strength of another family is not carried over
    elif kind == "strength":
        _set_field(med, "strength", rest[len("other:") :] if rest.startswith("other:") else rest, source)
    elif kind == "form":
        _set_field(med, "form", rest, source)
    elif kind == "pattern":
        _set_field(med, "pattern", rest, source)
    elif kind == "dose":
        _set_field(med, "dose_count", float(rest), source)
    elif kind == "food":
        _set_field(med, "food", None if rest == "none" else rest, source)
    elif kind == "duration":
        _set_field(med, "duration_days", "ongoing" if rest == "ongoing" else int(rest), source)
    else:
        raise InvalidInput(f"unknown option {option_id!r}")
    _refresh(med, ctx)


def _confirm(session: Session, med: Medicine, ctx: Ctx, via: str) -> list[Say]:
    med.status = "confirmed"
    med.confirmed_via = via
    med.pending_edit = None
    if strength_outside_list(med, ctx):
        med.note = NOTE_STRENGTH
    elif med.note == NOTE_STRENGTH:
        med.note = None
    return [line("ack_got_it", session.lang, ctx), *_advance(session, ctx)]


def _remove(session: Session, med: Medicine, ctx: Ctx) -> list[Say]:
    med.status = "removed"
    med.pending_edit = None
    return [line("rx_removed", session.lang, ctx), *_advance(session, ctx)]


def _keep_unmatched(session: Session, med: Medicine, ctx: Ctx, source: str, reason: str | None) -> list[Say]:
    """Keep the name as written, with no match and no ingredients; it is still read back like any other."""
    snapshot = _pending_snapshot(med) if reason == "caregiver_change" else None
    _set_field(med, "brand", med.fields["brand"].value, source)
    med.matched_family = None
    _refresh(med, ctx)
    med.note = NOTE_UNMATCHED
    if snapshot is not None:
        med.pending_edit = {"field": "brand", "snapshot": snapshot}
    return _prompt(session, med, ctx, first=False)


def _pending_snapshot(med: Medicine) -> dict[str, Any]:
    """The state to Undo back to: the one before the first change since the last read-back that was Corrected."""
    if med.pending_edit is not None:
        return med.pending_edit["snapshot"]
    return med.model_dump(include=_SNAPSHOT_KEYS)


def _undo(session: Session, med: Medicine, ctx: Ctx) -> list[Say]:
    if med.pending_edit is None:
        raise InvalidInput("there is no change to undo")
    restored = Medicine.model_validate({**med.model_dump(), **med.pending_edit["snapshot"], "pending_edit": None})
    session.medicines[session.medicines.index(med)] = restored
    return _prompt(session, restored, ctx, first=True, read_back=True)


def _change_options(med: Medicine, field: str, ctx: Ctx) -> list[Option]:
    """The full closed set for a field the caregiver wants to change."""
    matcher = ctx.matcher
    if field == "brand":
        first = [med.matched_family] if med.matched_family else []
        first += [p for key in first for p in matcher.partners(key)]
        rest = sorted((k for k in matcher.keys if k not in first), key=lambda k: matcher.label(k).casefold())
        return [Option(f"brand:{key}", matcher.label(key)) for key in [*first, *rest]] + [NONE_OF_THESE]
    if field == "strength":
        assert med.matched_family is not None
        return [Option(f"strength:{label}", label) for label in matcher.strengths(med.matched_family)]
    if field == "pattern":
        return [Option(f"pattern:{code}", code) for code in PATTERN_CHOICES]
    if field == "dose_count":
        return list(DOSE_CHOICES)
    if field == "food":
        return list(FOOD_CHOICES)
    if field == "duration_days":
        return list(DURATION_CHOICES)
    raise InvalidInput(f"{field!r} cannot be changed")


def _start_change(session: Session, med: Medicine, ctx: Ctx) -> list[Say]:
    fields = [f for f in _CHANGE_FIELDS if f != "strength" or med.matched_family is not None]
    session.awaiting = Awaiting(kind="change_field", medicine_id=med.id, options=_options(fields, session.lang))
    return [line("ask_change_what", session.lang, ctx)]


def _ask_new_value(session: Session, med: Medicine, field: str, ctx: Ctx) -> list[Say]:
    if field == "pattern" and session.mode == "chat":
        return _ask_when_change(session, med, ctx)
    options = localise(_change_options(med, field, ctx), session.lang)
    session.awaiting = Awaiting(
        kind="field", medicine_id=med.id, field=field, reason="caregiver_change", options=options
    )
    return [ask(field, options, session.lang, ctx)]


def _ask_when_change(session: Session, med: Medicine, ctx: Ctx) -> list[Say]:
    """A wish to change the timing in the chat: the same plain question, a pending edit like any other change."""
    session.awaiting = Awaiting(
        kind="field", medicine_id=med.id, field="pattern", reason="caregiver_change",
        options=chat_timing_options(session.lang),
    )  # fmt: skip
    return [line("chat_ask_when", session.lang, ctx, name=_chat_name(session, med, ctx))]


def _ask_remove(session: Session, med: Medicine, ctx: Ctx) -> list[Say]:
    """Read back "Remove X?" and wait: a typed or spoken remove changes nothing until an explicit yes (WR-02, D-15)."""
    session.cursor = med.id
    session.awaiting = Awaiting(
        kind="remove_confirm", medicine_id=med.id, options=_options(["remove", "keep_medicine"], session.lang)
    )
    return [line("rx_remove_ask", session.lang, ctx, name=_title(med, ctx))]


def _closed_choice_reply(session: Session, ctx: Ctx, value: str) -> list[Say]:
    """What a bare yes, no or unclear says at a closed choice: nothing is decided."""
    if value == "unclear":
        return [line("not_caught", session.lang, ctx)]
    return [reask(session.awaiting.options, session.lang, ctx)]


def _on_intent(s: Session, inp: Input, ctx: Ctx) -> list[Say]:
    value = inp.value
    if isinstance(value, Parsed):
        return _on_parsed(s, inp, value, ctx)
    if value not in _INTENTS:
        raise InvalidInput(f"unknown intent {value!r}")
    aw = s.awaiting
    if aw.kind in ("summary", "done"):
        return [line("summary_hint", s.lang, ctx)]
    if aw.kind == "edit":
        return [line("ask_fill_in", s.lang, ctx)]
    if aw.kind == "remove_confirm":
        med = _med(s, aw.medicine_id)
        if value == "unclear":
            return [line("not_caught", s.lang, ctx)]
        return _remove(s, med, ctx) if value == "yes" else _prompt(s, med, ctx, first=True, read_back=True)  # only an explicit yes removes
    if aw.kind == "confirm" and aw.reason != "unsupported":
        med = _med(s, aw.medicine_id)
        if value == "unclear":
            return [line("not_caught", s.lang, ctx)]
        if value == "yes":
            return _confirm(s, med, ctx, inp.source)
        return _undo(s, med, ctx) if med.pending_edit else _start_change(s, med, ctx)
    # field, duration, brand_free, change_field and the unsupported question are closed choices.
    return _closed_choice_reply(s, ctx, str(value))


def _pattern_code(counts: dict[str, float]) -> str | None:
    """A positional pattern code for meal -> tablets (three positions, four when bedtime is used)."""
    if not counts:
        return None
    positions = [counts.get(meal, 0) for meal in POSITION_MEALS]
    if not positions[3]:
        positions = positions[:3]
    return "-".join(str(int(n)) if float(n).is_integer() else str(n) for n in positions)


def _slot_pattern(med: Medicine, parsed: Parsed, ctx: Ctx) -> str | None:
    """The pattern a typed "also at noon", "only at night" or "not in the morning" leads to; None when it cannot be built.

    The tablets per dose of the slots the medicine already has are kept; a new slot gets the largest of them. A medicine
    with no usable pattern or dose count (SOS, unsupported, count missing) is never changed from words.
    """
    f = facts(med, ctx)
    if f.pattern.status != "ok":
        return None
    try:
        current = dict(resolve_slots(f.pattern, f.dose_count))
    except ValueError:
        return None
    if not current:
        return None
    meals = [m for m in parsed.value or () if m in POSITION_MEALS]
    if not meals:
        return None
    each = max(current.values())
    if parsed.intent == "add_slot":
        counts = {**{m: each for m in meals}, **current}
    elif parsed.intent == "remove_slot":
        counts = {m: n for m, n in current.items() if m not in meals}
    else:  # set_slots
        counts = {m: current.get(m, each) for m in meals}
    return _pattern_code(counts)


def _typed_fields(med: Medicine, parsed: Parsed, ctx: Ctx) -> dict[str, Any] | None:
    """The validate_edit fields a parsed correction stands for, or None when it names nothing that can be changed."""
    if parsed.intent == "set" and parsed.field in ("strength", "food", "dose_count"):
        return {parsed.field: str(parsed.value)}
    if parsed.intent == "duration":
        return {"duration": str(parsed.value)}
    if parsed.intent in ("add_slot", "remove_slot", "set_slots"):
        code = _slot_pattern(med, parsed, ctx)
        return {"pattern": code} if code else None
    return None


def proposal_is_valid(session: Session, parsed: Parsed, ctx: Ctx) -> bool:
    """Whether a proposal from the LLM fallback may be applied here: the same checks as a typed edit (D-13).

    A repeat is always fine; a choice must be one of the awaiting options; at a read-back a set, duration or slot
    change must name a change validate_edit accepts for this medicine. Nothing is applied here.
    """
    aw = session.awaiting
    if parsed.intent == "repeat":
        return True
    if parsed.intent == "choose":
        return parsed.option_id in {o.id for o in aw.options}
    if not (aw.kind == "confirm" and aw.reason != "unsupported"):
        return False
    try:
        med = _med(session, aw.medicine_id)
    except InvalidInput:
        return False
    fields = _typed_fields(med, parsed, ctx)
    if fields is None:
        return False
    _values, errors = validate_edit(fields, med, ctx)
    return not errors


def _apply_values(med: Medicine, values: dict[str, Any], source: str, ctx: Ctx) -> None:
    """Set the validated typed values on a medicine (the brand re-matched), then re-derive everything that follows."""
    if "brand" in values:
        _apply_typed_brand(med, values["brand"], values, ctx)
    for name in ("strength", "form", "dose_count", "pattern", "food", "duration_days"):
        if name in values:
            _set_field(med, name, values[name], source)
    _refresh(med, ctx)


def _last_changed(values: dict[str, Any]) -> str:
    last = "brand"
    for name in ("strength", "form", "dose_count", "pattern", "food", "duration_days"):
        if name in values:
            last = name
    return last


def _on_parsed(s: Session, inp: Input, parsed: Parsed, ctx: Ctx) -> list[Say]:
    """A typed or spoken answer, already understood by app.rx.utterance (D-13, D-15).

    Nothing is changed unless the words name a valid change, and a change is only ever a pending edit that is read
    back and needs an explicit yes. Everything else re-asks or says it was not caught; nothing is guessed.
    """
    aw = s.awaiting
    if aw.kind in ("summary", "done"):
        return [line("summary_hint", s.lang, ctx)]
    if aw.kind == "edit":
        return [line("ask_fill_in", s.lang, ctx)]
    intent = parsed.intent
    if intent == "repeat":
        return _current_lines(s, ctx)
    if intent in ("yes", "no"):
        return _on_intent(s, inp.model_copy(update={"value": intent}), ctx)
    if intent == "choose":
        pick = inp.model_copy(update={"type": "choice", "value": parsed.option_id})
        return _on_choice(s, pick, ctx)
    at_read_back = aw.kind == "confirm" and aw.reason != "unsupported"
    if not at_read_back:
        # A closed choice: only its own options can be chosen; a wish to change a number is asked as that choice.
        return _closed_choice_reply(s, ctx, "no" if intent == "ambiguous" else "unclear")
    med = _med(s, aw.medicine_id)
    if intent == "change":
        return _start_change(s, med, ctx)
    if intent == "remove":
        return _ask_remove(s, med, ctx)  # a word is not enough to drop a medicine: it is read back and needs a yes
    if intent == "ambiguous":
        field = parsed.field
        if field in _CHANGE_FIELDS and (field != "strength" or med.matched_family is not None):
            return _ask_new_value(s, med, field, ctx)
        return [line("not_caught", s.lang, ctx)]
    fields = _typed_fields(med, parsed, ctx)
    if fields is None:
        return [line("not_caught", s.lang, ctx)]
    values, errors = validate_edit(fields, med, ctx)
    if errors:
        return [line("not_caught", s.lang, ctx)]
    snapshot = _pending_snapshot(med)
    _apply_values(med, values, f"caregiver_{inp.source}", ctx)
    med.status = "pending"
    med.confirmed_via = None
    med.pending_edit = {"field": _last_changed(values), "snapshot": snapshot}
    return _prompt(s, med, ctx, first=True)


def _on_choice(s: Session, inp: Input, ctx: Ctx) -> list[Say]:
    aw = s.awaiting
    if aw.kind in ("summary", "done", "edit"):
        raise InvalidInput(f"Nadi is not waiting for a choice ({aw.kind})")
    if inp.value not in {o.id for o in aw.options}:
        raise InvalidInput(f"{inp.value!r} is not one of the options")
    choice = str(inp.value)
    med = _med(s, aw.medicine_id)
    source = f"caregiver_{inp.source}"

    if aw.kind == "field":
        if choice == "remove" and aw.reason == "pattern_unreadable":
            return _remove(s, med, ctx)
        if choice == NONE_OF_THESE.id:
            return _to_brand_free(s, med, ctx, reason="caregiver_change" if aw.reason == "caregiver_change" else "none_of_these")
        if aw.reason == "caregiver_change":
            snapshot = _pending_snapshot(med)
            _apply_option(med, choice, ctx, source)
            med.pending_edit = {"field": aw.field, "snapshot": snapshot}
            return _prompt(s, med, ctx, first=True)
        _apply_option(med, choice, ctx, source)
        return _prompt(s, med, ctx, first=False)
    if aw.kind == "duration":
        _apply_option(med, choice, ctx, source)
        return _prompt(s, med, ctx, first=False)
    if aw.kind == "change_field":
        return _ask_new_value(s, med, choice, ctx)
    if aw.kind == "brand_free":
        if choice == "keep":
            return _keep_unmatched(s, med, ctx, source, aw.reason)
        return _remove(s, med, ctx)
    if aw.kind == "remove_confirm":
        if choice == "remove":
            return _remove(s, med, ctx)  # the tap on Remove is the explicit yes
        return _prompt(s, med, ctx, first=True, read_back=True)  # "keep_medicine": nothing was removed, ask the medicine again
    # confirm
    if aw.reason == "unsupported":
        if choice == "remove":
            return _remove(s, med, ctx)
        if choice == "undo":
            return _undo(s, med, ctx)
        if choice.startswith("pattern:"):
            # An unreadable pattern, fixed from the known patterns: read back like any other change.
            snapshot = _pending_snapshot(med)
            _apply_option(med, choice, ctx, source)
            med.pending_edit = {"field": "pattern", "snapshot": snapshot}
            return _prompt(s, med, ctx, first=True)
        return _confirm(s, med, ctx, inp.source)
    if choice == "correct":
        return _confirm(s, med, ctx, inp.source)
    if choice == "change":
        return _start_change(s, med, ctx)
    return _undo(s, med, ctx)


def apply_input(session: Session, inp: Input, ctx: Ctx) -> tuple[Session, RxTurn]:
    """Apply one answer to a copy of the session. Raises InvalidInput for anything that is not allowed here.

    A "choice" must be one of the awaiting options. An "intent" (yes, no, unclear) can confirm or
    undo at a read-back; at any closed choice it only re-asks, so a bare yes never resolves a doubt.
    """
    s = session.model_copy(deep=True)
    aw = s.awaiting
    if inp.medicine_id is not None and inp.medicine_id != aw.medicine_id:
        raise InvalidInput("that answer is for a different medicine than the one Nadi is asking about")
    if inp.type == "intent":
        say = _on_intent(s, inp, ctx)
    elif inp.type == "choice":
        say = _on_choice(s, inp, ctx)
    else:
        raise InvalidInput(f"answers of type {inp.type!r} are not supported here")
    return s, _turn(s, ctx, say)


def reopen(session: Session, medicine_id: str, ctx: Ctx) -> tuple[Session, RxTurn]:
    """Reopen a medicine for correction: pending again, the cursor on it, read back from the start."""
    s = session.model_copy(deep=True)
    med = _med(s, medicine_id)
    if med.status == "removed":
        raise InvalidInput(f"{medicine_id} was removed")
    med.status = "pending"
    med.confirmed_via = None
    say = _prompt(s, med, ctx, first=True, read_back=True)  # a reopened medicine is read back, in chat mode too
    return s, _turn(s, ctx, say)


def _current_lines(s: Session, ctx: Ctx) -> list[Say]:
    """What Nadi says to ask the current question again."""
    aw = s.awaiting
    if aw.kind in ("summary", "done"):
        return [] if s.mode == "chat" else [line("rx_summary", s.lang, ctx)]
    med = _med(s, aw.medicine_id)
    chat = s.mode == "chat"
    if aw.kind == "field" and chat and aw.field == "pattern":
        return [line("chat_ask_when", s.lang, ctx, name=_chat_name(s, med, ctx))]
    if aw.kind == "field":
        assert aw.field is not None
        asked = ask(aw.field, aw.options, s.lang, ctx)
        return [_chat_about(s, med, ctx), asked] if chat and aw.field != "brand" else [asked]
    if aw.kind == "duration" and aw.reason == "duration_gap":
        return [line("chat_ask_days", s.lang, ctx, name=_chat_name(s, med, ctx))]
    if aw.kind == "duration":
        asked = line("ask_duration", s.lang, ctx)
        return [_chat_about(s, med, ctx), asked] if chat else [asked]
    if aw.kind == "change_field":
        return [line("ask_change_what", s.lang, ctx)]
    if aw.kind == "brand_free":
        if s.mode == "chat" and not text_of(med.fields["brand"].value):
            return [line("chat_ask_name", s.lang, ctx, number=med.position)]
        return [*_chat_written(s, med, ctx), *_unmatched_lines(s, ctx)]
    if aw.kind == "remove_confirm":
        return [line("rx_remove_ask", s.lang, ctx, name=_title(med, ctx))]
    if aw.kind == "edit":
        return [line("ask_fill_in", s.lang, ctx)]
    if aw.reason == "unsupported":
        return _unsupported_lines(s, med, ctx)
    said = sentence(med, s.lang, ctx, ask=True)
    return [said] if said is not None else []


def _awaiting_options(s: Session, med: Medicine, ctx: Ctx) -> list[OptionOut]:
    """The closed choice Nadi is waiting on, built again in `s.lang` from the same rules that first built it.

    Option labels are stored already translated (plan 02-04), so a language switch cannot relabel them by id: "keep"
    is a different label at the unsupported question, and a label whose id is in only one language's table cannot be
    turned back. Rebuilding is exact because the medicine has not changed since the question was asked.
    """
    aw = s.awaiting
    lang = s.lang
    if aw.kind == "field" and aw.field == "pattern" and s.mode == "chat":
        return _pattern_chips(s, med, ctx, aw.reason) if aw.reason != "caregiver_change" else chat_timing_options(lang)
    if aw.kind == "field":
        assert aw.field is not None
        if aw.reason == "caregiver_change":
            return localise(_change_options(med, aw.field, ctx), lang)
        for doubt in medicine_doubts(med, ctx):
            if doubt.field == aw.field:
                return localise(doubt.options, lang)
        return list(aw.options)  # the doubt is gone: leave the labels as they are rather than guess
    if aw.kind == "duration" and aw.reason == "duration_gap":
        return chat_duration_options(lang)
    if aw.kind == "duration":
        return localise(duration_options(med, ctx), lang)
    if aw.kind == "change_field":
        fields = [f for f in _CHANGE_FIELDS if f != "strength" or med.matched_family is not None]
        return _options(fields, lang)
    if aw.kind == "brand_free":
        return _options(["keep", "remove"], lang)
    if aw.kind == "remove_confirm":
        return _options(["remove", "keep_medicine"], lang)
    if aw.kind == "confirm":
        return _unsupported_options(med, lang) if aw.reason == "unsupported" else _confirm_options(med, lang)
    return list(aw.options)


def relocalise(session: Session, lang: str, ctx: Ctx) -> tuple[Session, RxTurn]:
    """Switch Nadi's lines for this prescription to `lang` and ask the current question again (CONF-01).

    Nothing is answered and no medicine changes; the stored option labels are rebuilt in the new language so the
    buttons and the utterance parser (which reads them) agree with what is said. The patient's profile is not touched.
    """
    if lang not in ctx.ref.phrases:
        raise InvalidInput(f"no phrases for language {lang!r}")
    s = session.model_copy(deep=True)
    s.lang = lang
    aw = s.awaiting
    if aw.kind not in ("summary", "done", "edit") and aw.medicine_id is not None:
        aw.options = _awaiting_options(s, _med(s, aw.medicine_id), ctx)
    return s, _turn(s, ctx, _current_lines(s, ctx))


def next_turn(session: Session, ctx: Ctx) -> RxTurn:
    """The current question again, without changing anything (a reload or a 'repeat')."""
    s = session.model_copy(deep=True)
    return _turn(s, ctx, _current_lines(s, ctx))


def parse_ctx(session: Session, ctx: Ctx) -> ParseCtx:
    """What the utterance parser needs to know about the question Nadi is asking now."""
    aw = session.awaiting
    current: dict[str, Any] = {}
    if aw.medicine_id is not None:
        med = _med(session, aw.medicine_id)
        current = {name: med.fields[name].value for name in FIELDS}
    return ParseCtx(
        awaiting=aw.kind,
        lexicon=ctx.ref.lexicon,
        intents=ctx.ref.intents,
        field=aw.field,
        reason=aw.reason,
        options=tuple((o.id, o.label) for o in aw.options),
        current=current,
    )


# -- typed corrections, add and remove (CONF-03, CONF-06, D-04, D-15) --------------------

EDIT_FIELDS = ("brand", "strength", "form", "dose_count", "pattern", "food", "duration")
_MAX_BRAND = 80
_MAX_WORD = 40
MAX_MEDICINES = 30
_STRENGTH = re.compile(r"\d{1,5}(?:\.\d{1,2})?\s*(?:mg|mcg|g|ml|iu)?", re.IGNORECASE)
_MEDICINE_ID = re.compile(r"m([0-9]+)")
_FORM_WORDS = {"tablet": "tablet", "tablets": "tablet", "tab": "tablet", "tabs": "tablet",
               "capsule": "capsule", "capsules": "capsule", "cap": "capsule", "caps": "capsule"}  # fmt: skip


def _or_list(labels: list[str]) -> str:
    return labels[0] if len(labels) == 1 else f"{', '.join(labels[:-1])} or {labels[-1]}"


def validate_edit(fields: dict[str, Any], med: Medicine, ctx: Ctx) -> tuple[dict[str, Any], dict[str, str]]:
    """Check typed fields with the same rules as the tap choices. Returns (values to set, per-field errors).

    values are keyed by Medicine field name (duration is `duration_days`). Nothing is applied here; any
    error means nothing changes. Each provided field must be valid (a blank one is refused); a medicine the
    caregiver added also needs a brand and a pattern.
    """
    shorthand = ctx.ref.shorthand
    values: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for name in fields:
        if name not in EDIT_FIELDS:
            errors[str(name)[:40]] = "This field cannot be edited"

    def text(name: str) -> str:
        value = fields.get(name)
        return " ".join(value.split()) if isinstance(value, str) else ""

    if "brand" in fields:
        brand = text("brand")
        if not brand:
            errors["brand"] = "Type the medicine name"
        elif len(brand) > _MAX_BRAND:
            errors["brand"] = f"The name is too long (at most {_MAX_BRAND} characters)"
        else:
            values["brand"] = brand

    if "strength" in fields:
        raw = text("strength")
        family = med.matched_family
        if "brand" in values:  # the strength must fit the medicine the caregiver is typing now
            family = ctx.matcher.match(values["brand"], None).family
        if not raw:
            errors["strength"] = "Type the strength"
        elif family is not None:
            labels = list(ctx.matcher.strengths(family))
            wanted = re.sub(r"\s*mg$", "", raw, flags=re.IGNORECASE).strip().casefold()
            hit = next((label for label in labels if label.casefold() in (wanted, raw.casefold())), None)
            if hit is None:
                errors["strength"] = f"Strength must be {_or_list(labels)}"
            else:
                values["strength"] = hit
        elif _STRENGTH.fullmatch(raw) is None:
            errors["strength"] = "Type a number, for example 500"
        else:
            values["strength"] = raw

    if "form" in fields:
        raw = text("form")
        if not raw:
            errors["form"] = "Choose the form"
        elif len(raw) > _MAX_WORD:
            errors["form"] = "The form is too long"
        else:
            normal = normalise_form(raw, shorthand) or raw.lower()
            values["form"] = _FORM_WORDS.get(normal, normal)

    if "dose_count" in fields:
        count = parse_dose_count(text("dose_count"))
        if count is None:
            errors["dose_count"] = "Dose must be 0.5, 1, 1.5, 2, 2.5 or 3"
        else:
            values["dose_count"] = count

    if "pattern" in fields:
        raw = text("pattern")
        parsed = parse_pattern(raw, shorthand) if raw and len(raw) <= _MAX_WORD else None
        if parsed is None or parsed.status == "missing":
            errors["pattern"] = "Type the timing, for example 1-0-1 or OD"
        else:
            # A clinical pattern (weekly, taper, ...) is accepted: it leads to the unsupported turn, never to daily.
            values["pattern"] = parsed.code if parsed.status in ("ok", "sos") and parsed.code else raw

    if "food" in fields:
        raw = text("food")
        key = raw.upper()
        if key in ("AC", "PC"):
            values["food"] = key
        elif raw.lower() in ("none", "no", "no food instruction"):
            values["food"] = None
        elif parse_food(raw, shorthand) in ("AC", "PC") and raw:
            values["food"] = parse_food(raw, shorthand)
        else:
            errors["food"] = "Choose AC (before food), PC (after food) or none"

    if "duration" in fields:
        raw = text("duration")
        days = parse_duration(raw, shorthand) if raw and len(raw) <= _MAX_WORD else None
        if days is None:
            errors["duration"] = "Use a number of days from 1 to 365, or ongoing"
        else:
            values["duration_days"] = days

    if med.origin == "caregiver":
        if "brand" not in values and not text_of(med.fields["brand"].value) and "brand" not in errors:
            errors["brand"] = "Type the medicine name"
        if "pattern" not in values and not text_of(med.fields["pattern"].value) and "pattern" not in errors:
            errors["pattern"] = "Type the timing, for example 1-0-1 or OD"
    if not fields:
        errors["fields"] = "Change at least one field"
    return values, errors


def _apply_typed_brand(med: Medicine, brand: str, values: dict[str, Any], ctx: Ctx) -> None:
    """Re-match a typed name. An exact name with no sound-alike is settled; anything else follows the doubt rules."""
    match = ctx.matcher.match(brand, values.get("strength"))
    original = med.fields["brand"].original
    if match.tier == "exact" and not match.sound_alike:
        med.fields["brand"] = FieldState(value=brand, confidence=None, source="caregiver_text", original=original)
        med.matched_family = match.family
    else:
        # "typed" is not a caregiver-settled source, so near and sound-alike matches are still asked (D-15, CONF-04).
        med.fields["brand"] = FieldState(value=brand, confidence=None, source="typed", original=original)
        med.matched_family = None
    if match.tier == "exact" and "strength" not in values and match.drug is not None:
        # The strength typed inside the name ("Telma 40") is kept even while the name itself is still being asked.
        _set_field(med, "strength", ctx.matcher.strength_label(match.drug), "caregiver_text")
    if "strength" not in values and match.family is not None:
        known = {n for row in ctx.matcher.family(match.family) for n in row_numbers(row)}
        written = written_numbers(med.fields["strength"].value)
        if not written or not written <= known:
            _set_field_empty(med, "strength")  # a strength of another medicine is not carried over


LOCKED_MESSAGE = "Nadi will not schedule this medicine, so it can only be kept without reminders or removed"


def is_locked(med: Medicine) -> bool:
    """A medicine Nadi will not schedule for a clinical reason (weekly, taper, syrup, insulin, ...) is never edited (WR-01).

    No typed edit may turn it into a daily medicine; only Keep without reminders or Remove. An unreadable pattern is the
    one reason a caregiver can fix, by picking one of the known patterns.
    """
    return med.unsupported_reason is not None and med.unsupported_reason not in CORRECTABLE_REASONS


def edit_medicine(session: Session, medicine_id: str, fields: dict[str, Any], ctx: Ctx) -> tuple[Session, RxTurn]:
    """Apply a typed correction as a pending edit and read the medicine back (never confirmed without Correct)."""
    s = session.model_copy(deep=True)
    med = _med(s, medicine_id)
    if med.status == "removed":
        raise InvalidInput(f"{medicine_id} was removed")
    if is_locked(med):
        raise InvalidInput(LOCKED_MESSAGE)
    values, errors = validate_edit(fields, med, ctx)
    if errors:
        raise EditInvalid(errors)
    snapshot = _pending_snapshot(med)
    _apply_values(med, values, "caregiver_text", ctx)
    med.status = "pending"
    med.confirmed_via = None
    med.pending_edit = {"field": _last_changed(values), "snapshot": snapshot}
    say = _prompt(s, med, ctx, first=True)
    return s, _turn(s, ctx, say)


def add_medicine(session: Session, ctx: Ctx) -> tuple[Session, RxTurn]:
    """Append an empty medicine the caregiver will fill in (D-04); Nadi waits for the form."""
    s = session.model_copy(deep=True)
    if sum(1 for m in s.medicines if m.status != "removed") >= MAX_MEDICINES:
        raise InvalidInput(f"A prescription can have at most {MAX_MEDICINES} medicines")
    number = max((int(m.group(1)) for med in s.medicines if (m := _MEDICINE_ID.fullmatch(med.id))), default=0) + 1
    if number > 999:
        raise InvalidInput("Too many medicines have been added to this prescription")
    med = Medicine(
        id=f"m{number}",
        position=max((m.position for m in s.medicines), default=0) + 1,
        origin="caregiver",
        fields={name: FieldState() for name in FIELDS},
    )
    s.medicines.append(med)
    say = _prompt(s, med, ctx, first=True)  # a blank caregiver card: awaiting edit, ask_fill_in
    return s, _turn(s, ctx, say)


def typed_medicine(position: int, fields: dict[str, Any], ctx: Ctx) -> Medicine:
    """A caregiver card built from one typed line (plan 02.1-04, D-02), not yet in any session.

    Same checks and same value application as a typed edit (validate_edit, _apply_values), with no pending edit. Every
    field that fails its check is dropped, so it stays missing and is asked by the doubt policy; nothing is guessed. The
    values are the sender's own (source caregiver_text), except a name that is near or sound-alike, which is still asked
    as a closed choice. A line without a usable name is not a medicine (InvalidInput).
    """
    med = Medicine(
        id=f"m{position}",
        position=position,
        origin="caregiver",
        fields={name: FieldState() for name in FIELDS},
    )
    values, _errors = validate_edit(fields, med, ctx)
    if "brand" not in values:
        raise InvalidInput("Type the medicine name")
    _apply_values(med, values, "caregiver_text", ctx)
    return med


def remove_medicine(session: Session, medicine_id: str, ctx: Ctx) -> tuple[Session, RxTurn]:
    """Remove a medicine from the list. If it is the one Nadi is on, move on to the next pending one."""
    s = session.model_copy(deep=True)
    med = _med(s, medicine_id)
    if med.status == "removed":
        raise InvalidInput(f"{medicine_id} was already removed")
    if s.awaiting.medicine_id == med.id:
        say = _remove(s, med, ctx)
    else:
        med.status = "removed"
        med.pending_edit = None
        say = [line("rx_removed", s.lang, ctx)]
    return s, _turn(s, ctx, say)


# -- finalising ----------------------------------------------------------------


def _iso(day: Any) -> str | None:
    return day.isoformat() if day is not None else None


def check_saveable(session: Session, ctx: Ctx) -> str | None:
    """The dry run of finalise_rows: why the schedule cannot be saved yet (a brand and a reason, never a patient), or None."""
    try:
        finalise_rows(session, ctx)
    except FinaliseError as exc:
        return str(exc)
    return None


def reask_incomplete(session: Session, ctx: Ctx) -> tuple[Session, RxTurn] | None:
    """Re-open the chat at the first question that stands between this plan and a saved schedule; None if nothing can be asked."""
    s = session.model_copy(deep=True)
    say = _advance(s, ctx)
    if s.awaiting.kind == "summary":
        return None
    return s, _turn(s, ctx, say)


def finalise_rows(session: Session, ctx: Ctx) -> list[dict[str, Any]]:
    """One database row per kept medicine, with its own start and end date (CONF-08, D-08).

    Raises FinaliseError unless every medicine that is not removed is confirmed and every
    scheduled one has a duration. An SOS or unsupported medicine gets empty slots and no dates:
    Nadi never rings for it (SCHED-05).
    """
    kept = [m for m in session.medicines if m.status != "removed"]
    if not kept:
        raise FinaliseError("there are no medicines to schedule")
    pending = [m.id for m in kept if m.status != "confirmed"]
    if pending:
        raise FinaliseError(f"medicines not confirmed yet: {', '.join(pending)}")
    rows: list[dict[str, Any]] = []
    for med in sorted(kept, key=lambda m: m.position):
        f: Facts = facts(med, ctx)
        plan = _plan(med, ctx)
        slots: tuple[tuple[str, float], ...] = plan.slots if plan else ()
        start, end = (plan.start, plan.end) if plan else (None, None)
        rows.append(
            {
                "position": med.position,
                "brand": display_brand(med, ctx) or "Brand not read",
                "matched_brand": med.matched_brand,
                "generic_ingredients": med.generic_ingredients or (" + ".join(med.ingredients) or None),
                "strength": text_of(med.fields["strength"].value) or None,
                "form": f.form,
                "dose_count": f.dose_count,
                "pattern_code": f.pattern.code,
                "slots_json": json.dumps([[meal, count] for meal, count in slots]),
                "food": f.food if f.food in ("AC", "PC") else None,
                "is_sos": 1 if med.is_sos else 0,
                "unsupported_reason": med.unsupported_reason,
                "duration_days": f.duration if isinstance(f.duration, int) else None,
                "ongoing": 1 if f.duration == "ongoing" else 0,
                "start_date": _iso(start),
                "end_date": _iso(end),
                "origin": med.origin,
                "original_json": json.dumps({name: med.fields[name].original for name in FIELDS}, ensure_ascii=False),
            }
        )
    return rows
