"""The confirmation reducer: one prescription, one medicine at a time, never a guess (CONF-03, CONF-04).

Everything here is pure. `now` and the meal times arrive in `Ctx`; nothing reads a clock,
a file or the network. The only way a Session changes is `apply_input` (or `reopen`), and
each call returns a new Session plus the `RxTurn` the screen and the voice need.

Per medicine (D-01): the sentence is said without any doubtful field, then each doubt is
asked as a closed choice, then (if missing) the duration, then the whole sentence ends
"Is that correct?". A closed choice accepts only one of its own options.
"""

import json
from typing import Any

from app.calls.turns import Say
from app.rx.doubt import Doubt, Option
from app.rx.extraction import (
    Facts,
    facts,
    medicine_doubts,
    needs_duration,
    refresh,
    row_numbers,
    strength_outside_list,
    text_of,
    to_medicines,
    written_numbers,
)
from app.rx.model import Awaiting, Ctx, FieldState, Input, Medicine, OptionOut, RxTurn, Session
from app.rx.readback import display_brand, line, localise, option_label, question, sentence
from app.samples import FIELDS, NOT_READ, MedicineCard, confidence_level
from app.schedule.engine import course_dates
from app.schedule.patterns import resolve_slots

__all__ = [
    "Ctx",
    "DURATION_CHOICES",
    "FinaliseError",
    "InvalidInput",
    "apply_input",
    "finalise_rows",
    "new_session",
    "next_turn",
    "reopen",
    "start",
    "view",
]

DURATION_CHOICES: tuple[Option, ...] = (
    *(Option(f"duration:{days}", f"{days} days") for days in (5, 7, 10, 14, 30)),
    Option("duration:ongoing", "Ongoing"),
)


class InvalidInput(ValueError):
    """The answer is not one of the options Nadi is waiting for (or not allowed here)."""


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
) -> Session:
    return Session(
        prescription_id=prescription_id,
        lang=lang,
        source=source,  # type: ignore[arg-type]
        sample_id=sample_id,
        provenance_kind=provenance_kind,  # type: ignore[arg-type]
        provenance_line=provenance_line,
        medicines=to_medicines(cards, ctx),
    )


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
    return display_brand(med, ctx) or "Brand not read"


def view(session: Session, ctx: Ctx) -> dict[str, Any]:
    """What the screen shows: every medicine card with per-field value, level and doubt mark."""
    medicines = []
    for med in session.medicines:
        doubtful = {d.field for d in medicine_doubts(med, ctx)} if med.status == "pending" else set()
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
                "doubtful": name in doubtful,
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
                "is_sos": med.is_sos,
                "pending_edit": med.pending_edit is not None,
                "note": med.note,
                "highlight": med.id == session.cursor,
            }
        )
    return {
        "medicines": medicines,
        "cursor": session.cursor,
        "provenance": {"kind": session.provenance_kind, "line": session.provenance_line},
        "source": session.source,
    }


# -- prompting (what Nadi says and waits for next) ------------------------------


def _confirm_options(med: Medicine, lang: str) -> list[OptionOut]:
    ids = ["correct", "change"] + (["undo"] if med.pending_edit else [])
    return [OptionOut(id=i, label=option_label(i, i, lang)) for i in ids]


def _prompt(session: Session, med: Medicine, ctx: Ctx, *, first: bool) -> list[Say]:
    """Decide what this medicine needs next, set `awaiting` and return the lines to say.

    first=True says the sentence (without doubtful fields) before the first question; later
    questions for the same medicine are asked on their own.
    """
    lang = session.lang
    session.cursor = med.id
    doubts = medicine_doubts(med, ctx)
    if doubts:
        doubt = doubts[0]
        lines: list[Say] = []
        if first:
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
    said = sentence(med, lang, ctx, ask=True)
    session.awaiting = Awaiting(kind="confirm", medicine_id=med.id, options=_confirm_options(med, lang))
    return [said] if said is not None else []


def _advance(session: Session, ctx: Ctx) -> list[Say]:
    """Move to the first pending medicine, or to the summary when none is left."""
    for med in session.medicines:
        if med.status == "pending":
            return _prompt(session, med, ctx, first=True)
    session.cursor = None
    session.awaiting = Awaiting(kind="summary")
    return [line("rx_summary", session.lang, ctx)]


def start(session: Session, ctx: Ctx) -> tuple[Session, RxTurn]:
    """Open the dialog: the intro, then the first medicine."""
    s = session.model_copy(deep=True)
    say = [line("rx_intro", s.lang, ctx), *_advance(s, ctx)]
    return s, _turn(s, ctx, say)


# -- applying answers ----------------------------------------------------------


def _set_field(med: Medicine, name: str, value: Any, source: str) -> None:
    med.fields[name] = FieldState(value=value, confidence=None, source=source, original=med.fields[name].original)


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
            _set_field_empty(med, "strength")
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
    refresh(med, ctx)


def _set_field_empty(med: Medicine, name: str) -> None:
    med.fields[name] = FieldState(value=None, confidence=None, source="extracted", original=med.fields[name].original)


def _confirm(session: Session, med: Medicine, ctx: Ctx, via: str) -> list[Say]:
    med.status = "confirmed"
    med.confirmed_via = via
    med.pending_edit = None
    if strength_outside_list(med, ctx):
        med.note = "Strength not in Nadi's list — confirmed by caregiver"
    return [line("ack_got_it", session.lang, ctx), *_advance(session, ctx)]


def apply_input(session: Session, inp: Input, ctx: Ctx) -> tuple[Session, RxTurn]:
    """Apply one answer. Raises InvalidInput for anything that is not an awaiting option."""
    s = session.model_copy(deep=True)
    aw = s.awaiting
    if inp.medicine_id is not None and inp.medicine_id != aw.medicine_id:
        raise InvalidInput("that answer is for a different medicine than the one Nadi is asking about")
    if inp.type != "choice":
        raise InvalidInput(f"answers of type {inp.type!r} are not supported here")
    if aw.kind not in ("field", "confirm"):
        raise InvalidInput(f"Nadi is not waiting for a choice ({aw.kind})")
    if inp.value not in {o.id for o in aw.options}:
        raise InvalidInput(f"{inp.value!r} is not one of the options")
    med = _med(s, aw.medicine_id)
    source = f"caregiver_{inp.source}"
    if aw.kind == "field":
        _apply_option(med, str(inp.value), ctx, source)
        say = _prompt(s, med, ctx, first=False)
    elif inp.value == "correct":
        say = _confirm(s, med, ctx, inp.source)
    else:
        raise InvalidInput(f"{inp.value!r} is not supported yet")
    return s, _turn(s, ctx, say)


def reopen(session: Session, medicine_id: str, ctx: Ctx) -> tuple[Session, RxTurn]:
    raise NotImplementedError


def next_turn(session: Session, ctx: Ctx) -> RxTurn:
    """The current question again, without changing anything (a reload or a 'repeat')."""
    s = session.model_copy(deep=True)
    if s.awaiting.kind in ("summary", "done"):
        return _turn(s, ctx, [line("rx_summary", s.lang, ctx)])
    med = _med(s, s.awaiting.medicine_id)
    say = _prompt(s, med, ctx, first=True)
    return _turn(s, ctx, say)


# -- finalising ----------------------------------------------------------------


def _iso(day: Any) -> str | None:
    return day.isoformat() if day is not None else None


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
        scheduled = not med.is_sos and med.unsupported_reason is None
        slots: tuple[tuple[str, float], ...] = ()
        start = end = None
        if scheduled:
            if f.duration is None:
                raise FinaliseError(f"{display_brand(med, ctx)} has no duration")
            try:
                slots = resolve_slots(f.pattern, f.dose_count)
            except ValueError as exc:
                raise FinaliseError(f"{display_brand(med, ctx)} has no usable timing ({exc})") from exc
            start, end = course_dates([meal for meal, _count in slots], f.food if f.food in ("AC", "PC") else None, ctx.meals, ctx.now, f.duration)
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
