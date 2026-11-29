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
