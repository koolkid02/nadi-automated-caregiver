"""Every line Nadi says on the scripted path through the three samples (decision D-06, VOICE-01).

A no-key judge hears committed Bulbul audio only for text it has a file for. The setup
flow speaks medicine read-backs built from the sample fixtures, so this module walks
each sample with the same rule the tests and the smoke script use and collects the exact
text of every `Say`. `scripts/pregen_audio.py` renders that set once, with the developer's
key; the keys it writes are the keys the app looks up, because the text is identical.

The dose calls (plan 03-08) are walked the same way: `dose_call_lines` builds every line a dose call can say for
the three samples with the functions the routes speak (dose.items_for_group, dose.start, dose.advance), so the
audio a judge hears is the text the app shows. The greeting "Namaste {name}." holds the patient's name and is never
in the set: a browser voice speaks it, and it is always shown as a caption.

Pure: no network, no clock, no database. A line that needs a slot filled (a medicine name,
a count) is already filled here, so the audio is specific to the sample.
"""

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from app.calls import dose
from app.calls.setup import (
    MEALS,
    SetupState,
    apply_choice,
    apply_doubt_choice,
    apply_doubt_text,
    ctx_with_meals,
    meal_options,
    opening,
)
from app.clock import IST
from app.refdata.loader import get_reference_data
from app.rx.machine import Ctx, apply_input, finalise_rows, new_session, start, view
from app.rx.matcher import BrandMatcher
from app.rx.model import Input, RxTurn
from app.rx.store import med_specs
from app.samples import SAMPLES, load_fixture, normalize_fixture
from app.schedule.engine import group_rings, rings_between

__all__ = ["DEMO_MEALS", "DEMO_NOW", "demo_lines", "dose_call_lines", "scripted_choice", "setup_call_lines"]

# A fixed Saturday afternoon, so "today", "tomorrow" and the dose dates in the lines never drift.
DEMO_NOW = datetime(2026, 11, 28, 15, 0, tzinfo=IST)
DEMO_MEALS = {"breakfast": "08:00", "lunch": "13:30", "dinner": "20:30", "bedtime": "22:00"}  # the profile defaults
_STEP_LIMIT = 60


def scripted_choice(awaiting: Any, medicine: Any) -> Input:
    """The answer the scripted walk gives: Correct at a read-back (Keep at the unsupported question), the option
    equal to the value as read at a field (else the first option), the first option at a duration, Keep at an
    unmatched name.

    `awaiting` is the turn's Awaiting (or its dict form); `medicine` is the medicine card (a dict with
    `fields`) for a field question, and is ignored otherwise.
    """
    aw = awaiting if isinstance(awaiting, dict) else awaiting.model_dump()
    ids = [o["id"] for o in aw["options"]]
    kind = aw["kind"]
    if kind == "confirm":
        value = "correct" if "correct" in ids else "keep"
    elif kind == "brand_free":
        value = "keep"
    else:
        value = ids[0]
        if kind == "field" and medicine is not None:
            as_read = medicine["fields"][aw["field"]]["value"]
            for option_id in ids:
                if as_read is not None and option_id.partition(":")[2] == str(as_read):
                    value = option_id
                    break
    return Input(type="choice", value=value, medicine_id=aw["medicine_id"], source="tap")


def _walk(turn: RxTurn, session: Any, ctx: Ctx) -> list[str]:
    lines = [say.text for say in turn.say]
    for _ in range(_STEP_LIMIT):
        if turn.status == "summary":
            return lines
        aw = turn.awaiting
        card = None
        if aw.kind == "field":
            card = next(m for m in turn.view["medicines"] if m["id"] == aw.medicine_id)
        session, turn = apply_input(session, scripted_choice(aw, card), ctx)
        lines.extend(say.text for say in turn.say)
    raise RuntimeError("the scripted walk never reached the summary")


def _sample_session(data_dir: Path | str, sample_id: str, lang: str, ctx: Ctx, mode: str) -> Any:
    """A session over one sample fixture, or None when the fixture is missing or not usable."""
    fixture = load_fixture(data_dir, sample_id)
    if fixture is None:
        return None
    sample = normalize_fixture(fixture, sample_id)
    if sample.status != "ok" or sample.provenance is None:
        return None
    return new_session(
        prescription_id=f"demo-{sample_id}",
        lang=lang,
        source="sample",
        sample_id=sample_id,
        provenance_kind="recorded" if sample.provenance.kind == "recorded" else "hand_written",
        provenance_line=sample.provenance.line,
        cards=sample.medicines,
        ctx=ctx,
        mode=mode,
    )


def _settle(session: Any, turn: RxTurn, ctx: Ctx) -> tuple[Any, RxTurn]:
    """Answer every open question with `scripted_choice` until the summary; the session and turn there."""
    for _ in range(_STEP_LIMIT):
        if turn.status == "summary":
            return session, turn
        aw = turn.awaiting
        card = next(m for m in turn.view["medicines"] if m["id"] == aw.medicine_id) if aw.kind == "field" else None
        session, turn = apply_input(session, scripted_choice(aw, card), ctx)
    raise RuntimeError("the scripted walk never reached the summary")


def demo_lines(data_dir: Path | str, lang: str) -> list[str]:
    """Every distinct line spoken on the scripted path through printed, neat and messy, in speaking order."""
    ref = get_reference_data(data_dir)
    ctx = Ctx(ref=ref, matcher=BrandMatcher(ref), now=DEMO_NOW, meals=dict(DEMO_MEALS))
    seen: dict[str, None] = {}
    for sample_id, _label in SAMPLES:
        session = _sample_session(data_dir, sample_id, lang, ctx, "readback")
        if session is None:
            continue
        session, turn = start(session, ctx)
        for text in _walk(turn, session, ctx):
            seen.setdefault(text, None)
    return list(seen)


def _setup_call_walk(state: SetupState, session: Any, ctx: Ctx) -> tuple[list[str], SetupState, Any]:
    """Every line of one agreed setup call (the opening, a yes, each open doubt of a call-doubts session answered with
    `scripted_choice`, each meal at the profile time, then a yes at the plan), the final state (its meals are the told
    ones) and the final prescription session (its doubts are answered)."""
    lines = [say.text for say in opening(state, ctx).say]
    state, turn = apply_choice(state, "yes", session, ctx)
    lines.extend(say.text for say in turn.say)
    first = True
    for _ in range(_STEP_LIMIT):
        if state.step != "doubt":
            break
        if first:  # the re-ask and the line that points out the taps, said after an unclear reply
            first = False
            for _unclear in range(2):
                state, session, turn = apply_doubt_text(state, "", session, ctx)
                lines.extend(say.text for say in turn.say)
        aw = session.awaiting
        card = None
        if aw.kind == "field":
            card = next(m for m in view_cards(session, ctx) if m["id"] == aw.medicine_id)
        choice = scripted_choice(aw, card).value
        state, session, turn = apply_doubt_choice(state, choice, session, ctx)
        lines.extend(say.text for say in turn.say)
    for meal in MEALS:
        wanted = f"time:{DEMO_MEALS[meal]}"
        options = [option.id for option in meal_options(state)]
        state, turn = apply_choice(state, wanted if wanted in options else options[0], session, ctx)
        lines.extend(say.text for say in turn.say)
    if state.step != "plan":
        raise RuntimeError("the scripted setup call did not reach the plan")
    state, turn = apply_choice(state, "yes", session, ctx)
    lines.extend(say.text for say in turn.say)
    if state.outcome != "agreed":
        raise RuntimeError("the scripted setup call did not end agreed")
    return lines, state, session


def _setup_call(state: SetupState, session: Any, ctx: Ctx) -> list[str]:
    """Every line of one agreed setup call: the opening, a yes, the doubts, each meal at the profile time, then a yes."""
    return _setup_call_walk(state, session, ctx)[0]


def view_cards(session: Any, ctx: Ctx) -> list[dict[str, Any]]:
    return view(session, ctx)["medicines"]


def setup_call_lines(data_dir: Path | str, lang: str) -> list[str]:
    """Every distinct line Nadi says on the scripted setup call over printed, neat and messy, in speaking order.

    The call is walked from its opening with the profile-default meal times and every open doubt answered with
    `scripted_choice` (quick-call-doubts: the call asks them), so the text equals what the app speaks.
    """
    ref = get_reference_data(data_dir)
    ctx = Ctx(ref=ref, matcher=BrandMatcher(ref), now=DEMO_NOW, meals=dict(DEMO_MEALS))
    seen: dict[str, None] = {}
    for sample_id, _label in SAMPLES:
        session = _sample_session(data_dir, sample_id, lang, ctx, "chat")
        if session is None:
            continue
        session, _turn = start(session.model_copy(update={"call_doubts": True}), ctx)  # the doubts are asked on the call
        state = SetupState(prescription_id=session.prescription_id, lang=lang, profile_meals=dict(DEMO_MEALS))
        for text in _setup_call(state, session, ctx):
            seen.setdefault(text, None)
    return list(seen)


_PLACEHOLDER_NAME = "Patient"  # the walk has no patient: the greeting that holds the name is dropped from the set
_GREETINGS = ("dose_greet", "dose_greet_morning")  # both hold the patient's name
_DOSE_WINDOW = timedelta(days=3)


def _dose_scripts(rows: list[dict[str, Any]], meals: dict[str, str], lang: str) -> list[dose.Script]:
    """The first-ring and the call-back script of every ring group of the saved rows in the next three days."""
    rows_by_id = {str(row["id"]): row for row in rows}
    groups = group_rings(rings_between(med_specs(rows), meals, DEMO_NOW, DEMO_NOW + _DOSE_WINDOW))
    scripts = []
    for group in groups:
        items = tuple(dose.items_for_group(group, rows_by_id))
        for attempt in (1, 2):
            scripts.append(dose.Script(items, group.meal, group.phase, attempt, lang, _PLACEHOLDER_NAME))
    return scripts


def _script_lines(script: dose.Script, ref: Any) -> list[str]:
    """Every Say of one script's conversation, in speaking order, the greeting left out."""
    says: list[Any] = []
    conv = dose.start(script, ref)
    says.extend(conv.last)

    def ask_about(at: dose.Conv) -> None:
        for which in ["all", *range(len(script.items))]:  # the which-one lines at this question, for every medicine
            says.extend(dose.advance(at, f"which_one:{which}", script, ref).say)

    ask_about(conv)
    if conv.step == "meal":
        says.extend(dose.advance(conv, "unclear", script, ref).say)  # the meal re-ask
        says.extend(dose.advance(conv, "not_eaten", script, ref).say)
        step = dose.advance(conv, "eaten", script, ref)  # then "Did you take your after-lunch medicines?"
        says.extend(step.say)
        conv = step.conv
    if conv.step == "meds":
        ask_about(conv)
    named = {g for g in _GREETINGS if "{name}" in ref.phrases[script.lang][g]}  # only a greeting with the name is dropped
    return [say.text for say in says if say.phrase_id not in named]


def dose_call_lines(data_dir: Path | str, lang: str) -> list[str]:
    """Every distinct line a dose call can say over printed, neat and messy, in speaking order (plan 03-08, CALL-07).

    For each sample the chat doubts are answered with `scripted_choice`, the setup call is agreed at the profile times,
    the saved rows give the ring groups of the next three days, and for each group the lines of the first call and of the
    call-back are built with dose.start and dose.advance: the opening or the meal question, the re-ask, the not-eaten
    line, the after-meal medicine question, the medicine line, and each medicine's which-one lines. The name-bearing greeting
    is never included. The text equals what the app speaks, so a committed file is found by the same key.
    """
    ref = get_reference_data(data_dir)
    ctx = Ctx(ref=ref, matcher=BrandMatcher(ref), now=DEMO_NOW, meals=dict(DEMO_MEALS))
    seen: dict[str, None] = {}
    for sample_id, _label in SAMPLES:
        session = _sample_session(data_dir, sample_id, lang, ctx, "chat")
        if session is None:
            continue
        session, _turn = start(session.model_copy(update={"call_doubts": True}), ctx)
        state = SetupState(prescription_id=session.prescription_id, lang=lang, profile_meals=dict(DEMO_MEALS))
        _lines, state, session = _setup_call_walk(state, session, ctx)
        plan_ctx = ctx_with_meals(state, ctx)
        rows = finalise_rows(session, plan_ctx)
        for number, row in enumerate(rows, start=1):
            row["id"] = number  # the saved rows have ids; finalise_rows' rows do not
        for script in _dose_scripts(rows, plan_ctx.meals, lang):
            for text in _script_lines(script, ref):
                seen.setdefault(text, None)
    return list(seen)
