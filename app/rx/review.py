"""Tap-first review of one prescription (caregiver setup step 3).

The read-back dialog (app.rx.machine) asks one medicine at a time. The review screen shows every medicine at once and
the caregiver taps what looks wrong, so these functions change ONE medicine by its id, whatever Nadi is awaiting. Every
value a tap sets or accepts carries the source "caregiver_tap". Nothing here reads a clock, a file or the network.

A medicine is "open" (shown as "Check this") while the doubt policy still doubts a field, its course length is missing
or doubtful, or Nadi will not schedule it and the caregiver has not yet chosen Keep without reminder or Remove.
`finalise_review` saves only when no medicine is open.
"""

from typing import Any

from app.calls.turns import Say
from app.rx.extraction import duration_doubt, facts, kept_unmatched, medicine_doubts, text_of
from app.rx.machine import (
    LOCKED_MESSAGE,
    NOTE_UNMATCHED,
    EditInvalid,
    InvalidInput,
    _apply_values,
    _is_open,
    _med,
    _pattern_code,
    _remove,
    _turn,
    is_locked,
    validate_edit,
)
from app.rx.model import Awaiting, Ctx, FieldState, Medicine, RxTurn, Session
from app.rx.readback import display_brand, line, sentence
from app.schedule.patterns import POSITION_MEALS, resolve_slots

ACTIONS = ("set", "accept", "keep", "reopen", "remove")
TAP = "caregiver_tap"


class NotReady(ValueError):
    """The schedule cannot be saved yet: the message names the first thing still to check."""


def _each_dose(med: Medicine, ctx: Ctx) -> float:
    f = facts(med, ctx)
    try:
        counts = [count for _meal, count in resolve_slots(f.pattern, f.dose_count)]
    except ValueError:
        counts = []
    return max(counts) if counts else (f.dose_count or 1.0)


def _live(session: Session, medicine_id: str) -> tuple[Session, Medicine]:
    s = session.model_copy(deep=True)
    med = _med(s, medicine_id)
    if med.status == "removed":
        raise InvalidInput(f"{medicine_id} was removed")
    return s, med


def tap_set(session: Session, medicine_id: str, fields: dict[str, Any], ctx: Ctx) -> tuple[Session, RxTurn]:
    """Set fields the caregiver chose by tap (or typed): validated like any typed edit, source caregiver_tap.

    `slots` ("breakfast,dinner") is the timing chips: it becomes a positional pattern with the same tablets per dose.
    The medicine is not confirmed by this; the final save is.
    """
    s, med = _live(session, medicine_id)
    if is_locked(med):
        raise InvalidInput(LOCKED_MESSAGE)
    wanted = dict(fields)
    slots = wanted.pop("slots", None)
    if slots is not None:
        meals = [m for m in str(slots).split(",") if m in POSITION_MEALS]
        if not meals:
            raise EditInvalid({"pattern": "Choose at least one time"})
        each = _each_dose(med, ctx)
        wanted["pattern"] = _pattern_code({meal: each for meal in meals}) or ""
    values, errors = validate_edit(wanted, med, ctx)
    if errors:
        raise EditInvalid(errors)
    _apply_values(med, values, TAP, ctx)
    med.status = "pending"
    med.confirmed_via = None
    med.pending_edit = None
    return s, _turn(s, ctx, [])


def tap_accept(session: Session, medicine_id: str, ctx: Ctx, fields: list[str] | None = None) -> tuple[Session, RxTurn]:
    """"Yes, that's right": the caregiver looked at what the photo said and accepts what Nadi understood.

    Each doubtful field (or only the named ones) keeps its value and becomes caregiver_tap, so it is never doubted again.
    A field with no value cannot be accepted: it has to be chosen. An unscheduled medicine is kept or removed instead.
    """
    s, med = _live(session, medicine_id)
    if med.unsupported_reason is not None:
        raise InvalidInput("Nadi will not schedule this medicine: keep it without a reminder or remove it")
    doubtful = [d.field for d in medicine_doubts(med, ctx)]
    if duration_doubt(med, ctx) is not None:
        doubtful.append("duration_days")
    todo = [f for f in doubtful if fields is None or f in fields]
    for name in todo:
        state = med.fields[name]
        if not text_of(state.value) and not (name == "food"):
            raise InvalidInput("Choose a value first: there is nothing to accept")
    for name in todo:
        state = med.fields[name]
        med.fields[name] = FieldState(value=state.value, confidence=None, source=TAP, original=state.original)
    if "brand" in todo and kept_unmatched(med):
        med.note = NOTE_UNMATCHED
    return s, _turn(s, ctx, [])


def keep_without_reminder(session: Session, medicine_id: str, ctx: Ctx) -> tuple[Session, RxTurn]:
    """Keep a medicine Nadi will not schedule: it is saved on the list with no reminder and Nadi never rings for it."""
    s, med = _live(session, medicine_id)
    if med.unsupported_reason is None:
        raise InvalidInput("Only a medicine Nadi will not schedule is kept without a reminder")
    med.status = "confirmed"
    med.confirmed_via = "tap"
    med.pending_edit = None
    return s, _turn(s, ctx, [])


def reopen_for_review(session: Session, medicine_id: str, ctx: Ctx) -> tuple[Session, RxTurn]:
    """Take a kept medicine back to "Check this" (no spoken question)."""
    s, med = _live(session, medicine_id)
    med.status = "pending"
    med.confirmed_via = None
    return s, _turn(s, ctx, [])


def remove(session: Session, medicine_id: str, ctx: Ctx) -> tuple[Session, RxTurn]:
    s, med = _live(session, medicine_id)
    if s.awaiting.medicine_id == med.id:
        _remove(s, med, ctx)  # moves the dialog on; the review screen ignores the lines
    else:
        med.status = "removed"
        med.pending_edit = None
    return s, _turn(s, ctx, [])


def unresolved(session: Session, ctx: Ctx) -> list[Medicine]:
    return [m for m in sorted(session.medicines, key=lambda m: m.position) if m.status != "removed" and _is_open(m, ctx)]


def finalise_review(session: Session, ctx: Ctx) -> Session:
    """The session as it is saved: every kept medicine confirmed by tap, awaiting the summary. Raises NotReady."""
    kept = [m for m in session.medicines if m.status != "removed"]
    if not kept:
        raise NotReady("There are no medicines to save")
    left = unresolved(session, ctx)
    if left:
        name = display_brand(left[0], ctx) or "A medicine"
        raise NotReady(f"Check {name} first: tap Yes, that's right, change it, keep it without a reminder or remove it")
    s = session.model_copy(deep=True)
    for med in s.medicines:
        if med.status == "pending":
            med.status = "confirmed"
            med.confirmed_via = "tap"
            med.pending_edit = None
    s.cursor = None
    s.awaiting = Awaiting(kind="summary")
    return s


def read_aloud(session: Session, medicine_id: str, ctx: Ctx) -> list[Say]:
    """The read-back sentence for one medicine, built like the dialog's, with every doubtful field left out.

    A value Nadi is unsure of is never spoken as fact. An unscheduled medicine is read its plain "cannot schedule" line.
    """
    s = session.model_copy(deep=True)
    med = _med(s, medicine_id)
    if med.status == "removed":
        raise InvalidInput(f"{medicine_id} was removed")
    if med.unsupported_reason is not None:
        return [line("unsupported_line", s.lang, ctx, brand=display_brand(med, ctx) or "Brand not read")]
    omit = {d.field for d in medicine_doubts(med, ctx)}
    if duration_doubt(med, ctx) is not None:
        omit.add("duration_days")
    said = sentence(med, s.lang, ctx, omit=omit)
    return [said] if said is not None else []
