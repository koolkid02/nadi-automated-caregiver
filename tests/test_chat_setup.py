"""The chat-mode reducer and the setup-call script over the hand-written sample fixtures (plan 02.1-01).

Pure and offline: the real data directory, a fixed IST `now` (Sat 28 Nov 2026, 15:00) and the profile's default
meal times. Nothing here touches the network, a clock or a route.
"""

import json
import re
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from app.calls import setup
from app.calls.setup import SetupState, apply_choice, current_turn, meal_options, opening, plan_line, plan_message
from app.calls.slots import DEFAULT_MEAL_TIMES
from app.calls.turns import OptionOut, TurnOut
from app.clock import IST
from app.db.connection import connect, init_db
from app.refdata.loader import get_reference_data
from app.rx.extraction import medicine_doubts, needs_duration
from app.rx.machine import (
    Ctx,
    InvalidInput,
    apply_input,
    edit_medicine,
    finalise_rows,
    new_session,
    next_turn,
    reopen,
    start,
)
from app.rx.matcher import BrandMatcher
from app.rx.model import Input, Session
from app.samples import load_fixture, normalize_fixture
from app.schedule.engine import parse_hhmm, ring_at

DATA = Path("data")
NOW = datetime(2026, 11, 28, 15, 0, tzinfo=IST)
PROFILE = {"breakfast": "08:00", "lunch": "13:30", "dinner": "20:30", "bedtime": "22:00"}


@pytest.fixture(scope="module")
def ctx():
    ref = get_reference_data(DATA)
    return Ctx(ref=ref, matcher=BrandMatcher(ref), now=NOW, meals=dict(DEFAULT_MEAL_TIMES))


def make_session(ctx, sample_id, lang="en", mode="chat"):
    view = normalize_fixture(load_fixture(DATA, sample_id), sample_id)
    return new_session(
        prescription_id="a" * 32,
        lang=lang,
        source="sample",
        sample_id=sample_id,
        provenance_kind=view.provenance.kind if view.provenance.kind in ("recorded", "hand_written", "live") else "hand_written",
        provenance_line=view.provenance.line,
        cards=view.medicines,
        ctx=ctx,
        mode=mode,
    )


def answer(session, ctx, value, medicine_id=None, type="choice"):
    return apply_input(session, Input(type=type, value=value, medicine_id=medicine_id, source="tap"), ctx)


def texts(turn):
    return [s.text for s in turn.say]


def to_summary(session, ctx, picks=None):
    """Answer every closed choice with the pick for its field (or the first option); return (session, turn, asked)."""
    picks = picks or {}
    session, turn = start(session, ctx)
    asked = []
    for _ in range(40):
        aw = turn.awaiting
        if aw.kind == "summary":
            return session, turn, asked
        assert aw.kind in ("field", "duration", "brand_free", "confirm"), aw.kind
        if aw.kind == "confirm":
            session, turn = answer(session, ctx, "correct", aw.medicine_id)
            continue
        wanted = picks.get((aw.medicine_id, aw.field)) or aw.options[0].id
        asked.append((aw.medicine_id, aw.field or aw.kind))
        session, turn = answer(session, ctx, wanted, aw.medicine_id)
    raise AssertionError("did not reach the summary")


def run_call(state, session, ctx, times=("08:00", "13:30", "20:30", "22:00")):
    """Agree, give the four meal times and return (state, plan turn)."""
    state, _turn = apply_choice(state, "yes", session, ctx)
    turn = _turn
    for hhmm in times:
        state, turn = apply_choice(state, f"time:{hhmm}", session, ctx)
    return state, turn


def new_state(session, lang="en", profile=PROFILE):
    return SetupState(prescription_id=session.prescription_id, lang=lang, profile_meals=dict(profile))


# -- the tracer: printed sample, chat doubts, setup call, plan, saved rows -----------------------------------


def test_tracer_printed_sample_from_chat_doubts_through_the_setup_call_to_saved_rows(ctx, tmp_path):
    # 1. chat mode: only the two doubts are asked
    session, turn = start(make_session(ctx, "printed"), ctx)
    doubts = []
    while turn.awaiting.kind != "summary":
        aw = turn.awaiting
        doubts.append((aw.medicine_id, aw.field))
        pick = "strength:650" if aw.field == "strength" else aw.options[0].id
        if aw.field == "brand":
            pick = next(o.id for o in aw.options if o.label == "Pan 40")
        session, turn = answer(session, ctx, pick, aw.medicine_id)
    assert sorted(doubts, key=str) == [("m1", "strength"), ("m2", "brand")]
    assert turn.status == "summary"

    # 2. the setup call
    state = new_state(session)
    first = opening(state, ctx)
    assert first.say[0].text.startswith("Hello, this is Nadi.")
    assert [o.id for o in first.options] == ["yes", "no", "not_now"]
    state, plan_turn = run_call(state, session, ctx)
    assert state.step == "plan"
    spoken = [s.text for s in plan_turn.say]
    assert (
        "I'll call you at 7:30 for Pan 40, before breakfast; at 8:30 for Dolo 650, after breakfast; "
        "and at 21:00 for Dolo 650, after dinner."
    ) in spoken
    assert "Combiflam is only for when you need it, so I won't call you for it." in spoken
    assert [o.id for o in plan_turn.options] == ["yes", "no", "not_now"]
    state, done = apply_choice(state, "yes", session, ctx)
    assert done.outcome == "agreed" and done.ended
    assert [s.text for s in done.say] == ["Your medicine schedule is saved. Goodbye."]

    # 3. what is saved is what was told
    call_ctx = setup.ctx_with_meals(state, ctx)
    rows = finalise_rows(session, call_ctx)
    rung = []
    for row in rows:
        for meal, _count in json.loads(row["slots_json"]):
            ring = ring_at(parse_day(row), meal, row["food"], call_ctx.meals)
            rung.append(f"{ring.at:%H:%M}")
    assert sorted(rung) == ["07:30", "08:30", "21:00"]
    assert len(rows) == 3

    # 4. storage and the optional turn fields
    db = tmp_path / "nadi.db"
    init_db(db)
    conn = connect(db)
    try:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(setup_calls)")}
    finally:
        conn.close()
    assert {"call_id", "prescription_id", "state_json", "version", "outcome", "created_at", "updated_at"} <= columns
    bare = TurnOut(call_id=1, state="active", say=[], expects="reply", quick_replies=[], ended=False)
    assert bare.options == [] and bare.version is None
    assert TurnOut(**{**bare.model_dump(), "options": [OptionOut(id="yes", label="Yes")], "version": 3}).version == 3


def parse_day(row):
    from datetime import date

    return date.fromisoformat(row["start_date"])


# -- chat mode: only doubts are asked, a bare yes never passes one, the caution once ------------------------

SAMPLES = ("printed", "neat", "messy")
CLOSED = ("field", "duration", "brand_free")


def walk(session, ctx):
    """Answer every question with its first option; return (session, asked [(medicine, field or kind)], say phrase ids)."""
    session, turn = start(session, ctx)
    asked, said = [], [s.phrase_id for s in turn.say]
    for _ in range(40):
        aw = turn.awaiting
        if aw.kind == "summary":
            return session, asked, said
        assert aw.kind in CLOSED, f"chat mode must not read back: {aw.kind}"
        asked.append((aw.medicine_id, aw.field or aw.kind))
        session, turn = answer(session, ctx, aw.options[0].id, aw.medicine_id)
        said += [s.phrase_id for s in turn.say]
    raise AssertionError("did not reach the summary")


def test_printed_in_chat_names_no_doubtful_value_as_fact_and_asks_only_the_strength_first(ctx):
    _session, turn = start(make_session(ctx, "printed"), ctx)
    spoken = texts(turn)
    assert spoken[0] == "I found 3 medicines: Dolo, medicine 2 and Combiflam."
    assert [s.phrase_id for s in turn.say] == ["chat_found_many", "chat_check", "chat_about", "ask_strength"]
    assert spoken[2:] == ["About Dolo:", "Which strength: 500 or 650?"]
    assert all("650" not in t.replace("500 or 650", "") for t in spoken)  # 650 appears only inside the choice
    assert all("Pan 40" not in t for t in spoken)
    assert turn.awaiting.kind == "field" and turn.awaiting.field == "strength" and turn.awaiting.medicine_id == "m1"
    assert not {"rb_sentence", "rb_sentence_ask", "rx_intro"} & {s.phrase_id for s in turn.say}


@pytest.mark.parametrize("sample", SAMPLES)
def test_chat_asks_exactly_the_open_doubts_and_confirms_everything_else_silently(ctx, sample):
    fresh = make_session(ctx, sample)
    expected = {}
    for med in fresh.medicines:
        fields = {d.field for d in medicine_doubts(med, ctx)}
        if needs_duration(med, ctx):
            fields.add("duration_days")
        if fields:
            expected[med.id] = fields
    session, asked, said = walk(fresh, ctx)
    asked_by_med = {}
    for med_id, field in asked:
        asked_by_med.setdefault(med_id, set()).add(field)
    assert set(asked_by_med) == set(expected), "a medicine with no doubt was asked, or a doubtful one was not"
    for med_id, fields in expected.items():
        assert fields <= asked_by_med[med_id]
    assert [m.status for m in session.medicines] == ["confirmed"] * len(session.medicines)
    assert [m.confirmed_via for m in session.medicines] == ["chat"] * len(session.medicines)
    assert not {"rb_sentence", "rb_sentence_ask", "rx_intro", "rx_summary", "sos_explain"} & set(said)


def test_combiflam_the_sos_medicine_is_never_asked(ctx):
    _session, asked, _said = walk(make_session(ctx, "printed"), ctx)
    assert "m3" not in {med_id for med_id, _field in asked}


@pytest.mark.parametrize("lang", ["en", "hi"])
@pytest.mark.parametrize("sample", SAMPLES)
def test_a_bare_yes_no_or_unclear_never_passes_a_doubt(ctx, sample, lang):
    session, turn = start(make_session(ctx, sample, lang), ctx)
    checked = 0
    for _ in range(40):
        aw = turn.awaiting
        if aw.kind == "summary":
            break
        assert aw.kind in CLOSED
        for value, phrase_id in (("yes", "reask_choice"), ("no", "reask_choice"), ("unclear", "not_caught")):
            again, reply = answer(session, ctx, value, aw.medicine_id, type="intent")
            assert again.model_dump() == session.model_dump(), f"{value} changed the session at {aw.kind}/{aw.field}"
            assert reply.awaiting == aw
            assert [s.phrase_id for s in reply.say] == [phrase_id]
            checked += 1
        session, turn = answer(session, ctx, aw.options[0].id, aw.medicine_id)
    assert checked >= 3


def test_the_paracetamol_caution_is_said_once_when_printed_reaches_the_summary(ctx):
    session, _asked, said = walk(make_session(ctx, "printed"), ctx)
    assert said.count("dup_caution") == 1
    assert session.dup_cautioned is True
    assert "sos_explain" not in said and "rx_summary" not in said and session.sos_explained is False
    # the summary view still shows it, and finishing a reopened medicine does not say it again
    reopened, turn = reopen(session, "m1", ctx)
    assert turn.awaiting.kind == "confirm"
    back, turn = answer(reopened, ctx, "correct", "m1")
    assert turn.awaiting.kind == "summary"
    assert "dup_caution" not in [s.phrase_id for s in turn.say]


def test_a_chat_medicine_with_a_pending_edit_is_read_back_with_correct_change_and_undo(ctx):
    session, _asked, _said = walk(make_session(ctx, "printed"), ctx)
    edited, turn = edit_medicine(session, "m1", {"strength": "500"}, ctx)
    assert turn.awaiting.kind == "confirm" and [o.id for o in turn.awaiting.options] == ["correct", "change", "undo"]
    assert [s.phrase_id for s in turn.say] == ["rb_sentence_ask"]
    confirmed, turn = answer(edited, ctx, "correct", "m1")
    assert confirmed.medicines[0].status == "confirmed" and turn.awaiting.kind == "summary"
    # Undo goes back to a read-back of the restored medicine; it is not silently confirmed again
    undone, turn = answer(edited, ctx, "undo", "m1")
    assert turn.awaiting.kind == "confirm" and [s.phrase_id for s in turn.say] == ["rb_sentence_ask"]


def test_a_reopened_chat_medicine_is_read_back_not_silently_confirmed(ctx):
    session, _asked, _said = walk(make_session(ctx, "printed"), ctx)
    _again, turn = reopen(session, "m2", ctx)
    assert turn.awaiting.kind == "confirm" and [s.phrase_id for s in turn.say] == ["rb_sentence_ask"]


def test_repeating_a_chat_question_names_the_medicine_again(ctx):
    session, _turn = start(make_session(ctx, "printed"), ctx)
    assert [s.phrase_id for s in next_turn(session, ctx).say] == ["chat_about", "ask_strength"]


def test_a_session_saved_without_a_mode_key_loads_as_readback_and_walks_as_before(ctx):
    original = make_session(ctx, "printed", mode="readback")
    saved = json.loads(original.model_dump_json())
    del saved["mode"]
    loaded = Session.model_validate(saved)
    assert loaded.mode == "readback"
    _s, turn = start(loaded, ctx)
    assert texts(turn)[0] == "I'll read each medicine. Please tell me if it is correct."
    assert turn.say[-1].text == "Which strength: 500 or 650?"
    assert all(s.phrase_id != "chat_about" for s in turn.say)
