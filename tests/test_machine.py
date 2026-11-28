"""The confirmation reducer over the hand-written sample fixtures (plan 02-04).

Runs on the real data directory, a fixed IST `now` (Sat 28 Nov 2026, 15:00) and default meal
times. Nothing here touches the network, a clock or the database.
"""

import json
from datetime import datetime
from pathlib import Path

import pytest

from app.calls.slots import DEFAULT_MEAL_TIMES
from app.clock import IST
from app.refdata.loader import get_reference_data
from app.rx.machine import Ctx, FinaliseError, finalise_rows, new_session, start
from app.rx.matcher import BrandMatcher
from app.rx.model import Input
from app.samples import load_fixture, normalize_fixture

DATA = Path("data")
NOW = datetime(2026, 11, 28, 15, 0, tzinfo=IST)


@pytest.fixture(scope="module")
def ctx():
    ref = get_reference_data(DATA)
    return Ctx(ref=ref, matcher=BrandMatcher(ref), now=NOW, meals=dict(DEFAULT_MEAL_TIMES))


def make_session(ctx, sample_id, lang="en", cards=None):
    if cards is None:
        view = normalize_fixture(load_fixture(DATA, sample_id), sample_id)
        cards, kind, line = view.medicines, view.provenance.kind, view.provenance.line
    else:
        kind, line = "hand_written", "test"
    return new_session(
        prescription_id="a" * 32,
        lang=lang,
        source="sample",
        sample_id=sample_id,
        provenance_kind=kind if kind in ("recorded", "hand_written", "live") else "hand_written",
        provenance_line=line,
        cards=cards,
        ctx=ctx,
    )


def texts(turn):
    return [s.text for s in turn.say]


# -- the tracer: the printed fixture from first turn to finalised rows ------------


def test_printed_first_turn_asks_the_strength_without_saying_650(ctx):
    session, turn = start(make_session(ctx, "printed"), ctx)
    spoken = texts(turn)
    assert spoken[0] == "I'll read each medicine. Please tell me if it is correct."
    assert spoken[-1] == "Which strength: 500 or 650?"
    for before_question in spoken[1:-1]:
        assert "650" not in before_question
        assert "Is that correct" not in before_question
    assert turn.awaiting.kind == "field" and turn.awaiting.field == "strength"
    assert [o.id for o in turn.awaiting.options] == ["strength:500", "strength:650"]
    assert turn.awaiting.medicine_id == "m1"


def test_the_sentence_before_the_strength_question_is_the_dolo_family_only(ctx):
    _session, turn = start(make_session(ctx, "printed"), ctx)
    assert texts(turn)[1] == "Dolo, one tablet, in the morning and at night, after food, for 5 days."


def drive_to_summary(session, ctx, picks=None):
    """Choose the value that was read at every closed choice and Correct at every read-back."""
    picks = picks or {}
    session, turn = start(session, ctx)
    reads = []
    for _ in range(40):
        aw = turn.awaiting
        if aw.kind == "summary":
            return session, turn, reads
        if aw.kind == "field":
            wanted = picks.get((aw.medicine_id, aw.field)) or aw.options[0].id
            reads.append((aw.medicine_id, aw.field, wanted))
            session, turn = apply(session, ctx, wanted, aw.medicine_id)
        elif aw.kind == "confirm":
            session, turn = apply(session, ctx, "correct", aw.medicine_id)
        else:
            raise AssertionError(f"unexpected awaiting {aw.kind}")
    raise AssertionError("did not reach the summary")


def apply(session, ctx, value, medicine_id=None, type="choice"):
    from app.rx.machine import apply_input

    return apply_input(session, Input(type=type, value=value, medicine_id=medicine_id), ctx)


def test_printed_reaches_the_summary_and_finalises_three_medicines(ctx):
    session, turn, reads = drive_to_summary(make_session(ctx, "printed"), ctx, {("m1", "strength"): "strength:650"})
    assert turn.status == "summary"
    assert ("m1", "strength", "strength:650") in reads
    assert [m.status for m in session.medicines] == ["confirmed"] * 3
    rows = finalise_rows(session, ctx)
    by_brand = {r["brand"]: r for r in rows}
    assert set(by_brand) == {"Dolo 650", "Pan 40", "Combiflam"}

    dolo = by_brand["Dolo 650"]
    assert (dolo["start_date"], dolo["end_date"]) == ("2026-11-28", "2026-12-02")
    assert json.loads(dolo["slots_json"]) == [["breakfast", 1.0], ["dinner", 1.0]]
    assert dolo["food"] == "PC" and dolo["duration_days"] == 5

    pan = by_brand["Pan 40"]
    assert pan["start_date"] == "2026-11-29" and pan["food"] == "AC"
    assert pan["end_date"] == "2026-12-12"

    combiflam = by_brand["Combiflam"]
    assert combiflam["is_sos"] == 1
    assert combiflam["slots_json"] == "[]"
    assert combiflam["start_date"] is None and combiflam["end_date"] is None
    assert combiflam["generic_ingredients"] == "ibuprofen 400 mg + paracetamol 325 mg"


def test_the_fixture_doubts_really_surface(ctx):
    # Wave 1 could not run the matcher on the host: here, in the image, every planted doubt must appear.
    session, _turn = start(make_session(ctx, "printed"), ctx)
    from app.rx.extraction import medicine_doubts

    doubts = {m.id: {d.field: d.reason for d in medicine_doubts(m, ctx)} for m in session.medicines}
    assert doubts["m1"] == {"strength": "low_confidence"}
    assert doubts["m2"] == {"brand": "sound_alike"}
    assert doubts["m3"] == {}


def test_a_correct_says_got_it_and_moves_to_the_next_medicine(ctx):
    session, turn = start(make_session(ctx, "printed"), ctx)
    session, turn = apply(session, ctx, "strength:650", "m1")
    assert turn.awaiting.kind == "confirm" and turn.awaiting.medicine_id == "m1"
    assert texts(turn)[-1] == "Dolo 650, one tablet, in the morning and at night, after food, for 5 days. Is that correct?"
    session, turn = apply(session, ctx, "correct", "m1")
    assert texts(turn)[0] == "Got it."
    assert session.medicines[0].status == "confirmed" and session.medicines[0].confirmed_via == "tap"
    assert turn.awaiting.medicine_id == "m2"


def test_the_view_marks_the_doubtful_field_and_highlights_the_cursor(ctx):
    session, turn = start(make_session(ctx, "printed"), ctx)
    cards = {c["id"]: c for c in turn.view["medicines"]}
    assert cards["m1"]["fields"]["strength"]["doubtful"] is True
    assert cards["m1"]["fields"]["pattern"]["doubtful"] is False
    assert cards["m1"]["highlight"] is True and cards["m2"]["highlight"] is False
    assert turn.view["provenance"]["kind"] == "hand_written"
    assert "Hand-written fixture" in turn.view["provenance"]["line"]


def test_a_choice_outside_the_options_is_refused(ctx):
    from app.rx.machine import InvalidInput

    session, _turn = start(make_session(ctx, "printed"), ctx)
    with pytest.raises(InvalidInput):
        apply(session, ctx, "strength:999", "m1")
    with pytest.raises(InvalidInput):
        apply(session, ctx, "correct", "m1")  # a confirm option at a closed choice
    with pytest.raises(InvalidInput):
        apply(session, ctx, "strength:650", "m2")  # an answer for another medicine's card


def test_the_input_session_is_never_mutated(ctx):
    session, _turn = start(make_session(ctx, "printed"), ctx)
    before = session.model_dump_json()
    apply(session, ctx, "strength:650", "m1")
    assert session.model_dump_json() == before


def test_finalise_refuses_while_a_medicine_is_pending(ctx):
    session, _turn = start(make_session(ctx, "printed"), ctx)
    with pytest.raises(FinaliseError):
        finalise_rows(session, ctx)
