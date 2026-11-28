"""The confirmation reducer over the hand-written sample fixtures (plan 02-04).

Runs on the real data directory, a fixed IST `now` (Sat 28 Nov 2026, 15:00) and default meal
times. Nothing here touches the network, a clock or the database.
"""

import json
from datetime import datetime
from pathlib import Path

import pytest

from app.rx.extraction import medicine_doubts
from app.calls.slots import DEFAULT_MEAL_TIMES
from app.clock import IST
from app.refdata.loader import get_reference_data
from app.rx.machine import (
    DURATION_CHOICES,
    Ctx,
    FinaliseError,
    InvalidInput,
    apply_input,
    finalise_rows,
    new_session,
    next_turn,
    relocalise,
    reopen,
    start,
)
from app.rx.matcher import BrandMatcher
from app.rx.model import FieldState, Input
from app.samples import cards_from_response, load_fixture, normalize_fixture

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


def apply(session, ctx, value, medicine_id=None, type="choice", source="tap"):
    return apply_input(session, Input(type=type, value=value, medicine_id=medicine_id, source=source), ctx)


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


# -- Task 2: nadi never accepts a guess ------------------------------------------------------


def cards_for(*meds, conf=0.9):
    """Cards for small hand-made prescriptions; a field given as None is 'not read' with confidence 0."""
    items, annotations = [], []
    for med in meds:
        base = {"brand": None, "strength": None, "form": "tablet", "dose_count": 1, "pattern": "1-0-1", "food": "PC", "duration_days": 5}
        base.update(med)
        items.append(base)
        annotations.append({k: {"confidence": conf if v is not None else 0.0} for k, v in base.items()})
    return cards_from_response({"result": {"medicines": items}, "annotations": {"medicines": annotations}})


ATORVA = {"brand": "Atorva 10", "strength": "10", "pattern": "HS", "food": None, "duration_days": None}
AUGMENTIN = {"brand": "Augmentin 625 Duo", "strength": "375"}
ZYRTEC = {"brand": "Zyrtec", "strength": "10"}


def small(ctx, *meds, lang="en"):
    return start(make_session(ctx, "hand", lang=lang, cards=cards_for(*meds)), ctx)


def at_dolo_strength(ctx, lang="en"):
    return start(make_session(ctx, "printed", lang=lang), ctx)


def test_a_bare_yes_at_a_closed_choice_only_re_asks(ctx):
    session, turn = at_dolo_strength(ctx)
    before = session.model_dump_json()
    for intent in ("yes", "no"):
        again, turn2 = apply(session, ctx, intent, "m1", type="intent")
        assert texts(turn2) == ["Please choose one: 500 or 650."]
        assert again.awaiting == session.awaiting
        assert again.model_dump_json() == before


def test_an_unclear_answer_says_not_caught_and_keeps_the_question(ctx):
    session, _turn = at_dolo_strength(ctx)
    again, turn = apply(session, ctx, "unclear", "m1", type="intent")
    assert texts(turn) == ["Sorry, I didn't catch that. Please tap or type your answer."]
    assert again.awaiting == session.awaiting


def test_text_answers_are_not_accepted_yet(ctx):
    session, _turn = at_dolo_strength(ctx)
    with pytest.raises(InvalidInput):
        apply(session, ctx, "650", "m1", type="text")


def test_a_missing_duration_is_asked_with_ongoing_among_the_options(ctx):
    session, turn = small(ctx, ATORVA)
    assert turn.awaiting.kind == "duration"
    assert [o.id for o in turn.awaiting.options] == [o.id for o in DURATION_CHOICES]
    assert [o.label for o in turn.awaiting.options] == ["5 days", "7 days", "10 days", "14 days", "30 days", "Ongoing"]
    assert texts(turn)[-2] == "Atorva 10, one tablet, at bedtime."
    assert texts(turn)[-1] == "How many days should this be taken?"
    again, reply = apply(session, ctx, "yes", "m1", type="intent")
    assert again.awaiting.kind == "duration"
    assert texts(reply) == ["Please choose one: 5 days, 7 days, 10 days, 14 days, 30 days or Ongoing."]

    ongoing, turn = apply(session, ctx, "duration:ongoing", "m1")
    assert turn.awaiting.kind == "confirm"
    assert texts(turn)[-1] == "Atorva 10, one tablet, at bedtime, with no end date. Is that correct?"
    ten, turn = apply(session, ctx, "duration:10", "m1")
    assert texts(turn)[-1].endswith("for 10 days. Is that correct?")
    done, _ = apply(ongoing, ctx, "correct", "m1")
    row = finalise_rows(done, ctx)[0]
    assert row["ongoing"] == 1 and row["end_date"] is None and row["duration_days"] is None


def test_an_sos_medicine_is_never_asked_a_duration(ctx):
    session, turn = start(make_session(ctx, "printed"), ctx)
    kinds_for_combiflam = []
    for _ in range(20):
        aw = turn.awaiting
        if aw.kind == "summary":
            break
        if aw.medicine_id == "m3":
            kinds_for_combiflam.append(aw.kind)
        value = "correct" if aw.kind == "confirm" else ("strength:650" if aw.field == "strength" else aw.options[0].id)
        session, turn = apply(session, ctx, value, aw.medicine_id)
    assert kinds_for_combiflam == ["confirm"]


def confirm_dolo(ctx, lang="en"):
    session, _turn = at_dolo_strength(ctx, lang)
    return apply(session, ctx, "strength:650", "m1")


def test_change_lets_the_caregiver_pick_a_field_then_a_value_and_reads_it_back(ctx):
    session, _turn = confirm_dolo(ctx)
    session, turn = apply(session, ctx, "change", "m1")
    assert turn.awaiting.kind == "change_field"
    assert [o.id for o in turn.awaiting.options] == ["brand", "strength", "pattern", "dose_count", "food", "duration_days"]
    assert [o.label for o in turn.awaiting.options] == ["Medicine", "Strength", "Timing", "Dose", "Food", "Duration"]
    assert texts(turn) == ["What should I change?"]

    session, turn = apply(session, ctx, "strength", "m1")
    assert turn.awaiting.kind == "field" and turn.awaiting.reason == "caregiver_change"
    assert [o.id for o in turn.awaiting.options] == ["strength:500", "strength:650"]

    session, turn = apply(session, ctx, "strength:500", "m1")
    med = session.medicines[0]
    assert med.pending_edit["field"] == "strength"
    assert med.pending_edit["snapshot"]["fields"]["strength"]["value"] == "650"
    assert turn.awaiting.kind == "confirm"
    assert [o.id for o in turn.awaiting.options] == ["correct", "change", "undo"]
    assert [o.label for o in turn.awaiting.options] == ["Correct", "Change", "Undo change"]
    assert texts(turn)[-1] == "Dolo 500, one tablet, in the morning and at night, after food, for 5 days. Is that correct?"
    assert med.status == "pending"


def test_undo_change_restores_the_previous_value_and_reads_it_again(ctx):
    session, _turn = confirm_dolo(ctx)
    for value in ("change", "strength", "strength:500"):
        session, turn = apply(session, ctx, value, "m1")
    session, turn = apply(session, ctx, "undo", "m1")
    med = session.medicines[0]
    assert med.pending_edit is None
    assert med.fields["strength"].value == "650" and med.matched_brand == "Dolo 650"
    assert texts(turn)[-1].startswith("Dolo 650, one tablet")
    assert [o.id for o in turn.awaiting.options] == ["correct", "change"]


def test_correct_after_a_change_clears_the_pending_edit_and_confirms(ctx):
    session, _turn = confirm_dolo(ctx)
    for value in ("change", "pattern", "pattern:1-1-1"):
        session, turn = apply(session, ctx, value, "m1")
    assert session.medicines[0].pending_edit is not None
    assert "morning, at noon and at night" in texts(turn)[-1]
    session, turn = apply(session, ctx, "correct", "m1")
    med = session.medicines[0]
    assert med.status == "confirmed" and med.pending_edit is None
    assert med.fields["pattern"].source == "caregiver_tap" and med.fields["pattern"].original == "1-0-1"
    assert texts(turn)[0] == "Got it."


def test_a_second_change_before_correct_still_undoes_back_to_the_read_value(ctx):
    session, _turn = confirm_dolo(ctx)
    for value in ("change", "strength", "strength:500", "change", "food", "food:AC"):
        session, turn = apply(session, ctx, value, "m1")
    assert session.medicines[0].fields["food"].value == "AC"
    session, turn = apply(session, ctx, "undo", "m1")
    med = session.medicines[0]
    assert (med.fields["strength"].value, med.fields["food"].value) == ("650", "PC")


def test_intent_no_undoes_a_pending_edit_and_otherwise_starts_a_change(ctx):
    session, _turn = confirm_dolo(ctx)
    plain, turn = apply(session, ctx, "no", "m1", type="intent")
    assert turn.awaiting.kind == "change_field"
    for value in ("change", "strength", "strength:500"):
        session, turn = apply(session, ctx, value, "m1")
    undone, turn = apply(session, ctx, "no", "m1", type="intent")
    assert undone.medicines[0].pending_edit is None
    assert undone.medicines[0].fields["strength"].value == "650"


def test_intent_yes_at_a_read_back_acts_like_correct_and_voice_is_recorded(ctx):
    session, _turn = confirm_dolo(ctx)
    session, turn = apply(session, ctx, "yes", "m1", type="intent", source="voice")
    assert session.medicines[0].status == "confirmed" and session.medicines[0].confirmed_via == "voice"


def test_a_voice_choice_is_recorded_as_a_voice_correction(ctx):
    session, _turn = at_dolo_strength(ctx)
    session, _turn = apply(session, ctx, "strength:650", "m1", source="voice")
    assert session.medicines[0].fields["strength"].source == "caregiver_voice"


def test_a_strength_outside_nadis_list_is_kept_as_written_and_noted_after_correct(ctx):
    session, turn = small(ctx, AUGMENTIN)
    assert turn.awaiting.field == "strength" and turn.awaiting.reason == "not_in_family"
    assert [o.id for o in turn.awaiting.options] == ["strength:625", "strength:other:375"]
    assert "375" not in " ".join(texts(turn)[:-1])
    session, turn = apply(session, ctx, "strength:other:375", "m1")
    med = session.medicines[0]
    assert med.fields["strength"].value == "375"
    assert med.matched_brand is None and med.generic_ingredients is None
    assert med.ingredients == ["amoxicillin", "clavulanic acid"]
    assert med.note is None and med.status == "pending"
    assert turn.awaiting.kind == "confirm"
    session, _turn = apply(session, ctx, "correct", "m1")
    med = session.medicines[0]
    assert med.note == "Strength not in Nadi's list \u2014 confirmed by caregiver"
    row = finalise_rows(session, ctx)[0]
    assert row["strength"] == "375" and row["matched_brand"] is None


def test_an_unmatched_brand_is_never_guessed_keep_or_remove(ctx):
    session, turn = small(ctx, ZYRTEC, ATORVA)
    assert texts(turn)[-2:] == ["I can't find that name.", "Please keep it as written or remove it."]
    assert turn.awaiting.kind == "brand_free"
    assert [(o.id, o.label) for o in turn.awaiting.options] == [("keep", "Keep as written"), ("remove", "Remove")]
    assert session.medicines[0].match_tier == "none"
    again, reply = apply(session, ctx, "yes", "m1", type="intent")
    assert texts(reply) == ["Please choose one: Keep as written or Remove."]
    assert again.awaiting.kind == "brand_free"

    kept, turn = apply(session, ctx, "keep", "m1")
    med = kept.medicines[0]
    assert med.match_tier == "none" and med.matched_family is None
    assert med.note == "Not in Nadi's medicine list \u2014 ingredients not known"
    assert turn.awaiting.kind == "confirm"  # the kept name is still read back with its timing
    assert texts(turn)[-1].startswith("Zyrtec, one tablet")
    kept, turn = apply(kept, ctx, "correct", "m1")
    assert kept.medicines[0].status == "confirmed" and turn.awaiting.medicine_id == "m2"

    removed, turn = apply(session, ctx, "remove", "m1")
    assert removed.medicines[0].status == "removed"
    assert texts(turn)[0] == "Removed." and turn.awaiting.medicine_id == "m2"


def test_none_of_these_at_a_brand_choice_leads_to_the_unmatched_question(ctx):
    session, turn = small(ctx, {"brand": "Glucomet 500", "strength": "500"})
    assert turn.awaiting.field == "brand"
    assert turn.awaiting.options[-1].id == "brand:__none__"
    assert "None of these" not in texts(turn)[-1]
    session, turn = apply(session, ctx, "brand:__none__", "m1")
    assert texts(turn) == ["I can't find that name.", "Please keep it as written or remove it."]
    assert turn.awaiting.kind == "brand_free"


def test_a_brand_choice_resolves_the_family_and_asks_nothing_twice(ctx):
    session, turn = small(ctx, {"brand": "Glucomet 500", "strength": "500"})
    session, turn = apply(session, ctx, turn.awaiting.options[0].id, "m1")
    med = session.medicines[0]
    assert med.matched_brand == "Glycomet 500" and med.ingredients == ["metformin"]
    assert turn.awaiting.kind == "confirm"
    assert texts(turn)[-1].startswith("Glycomet 500, one tablet")


def test_reopening_a_confirmed_medicine_reads_it_again_then_goes_on(ctx):
    session, turn, _reads = drive_to_summary(make_session(ctx, "printed"), ctx, {("m1", "strength"): "strength:650"})
    session, turn = reopen(session, "m1", ctx)
    assert session.medicines[0].status == "pending" and session.cursor == "m1"
    assert turn.awaiting.kind == "confirm" and turn.awaiting.medicine_id == "m1"
    assert texts(turn)[-1].startswith("Dolo 650, one tablet")
    session, turn = apply(session, ctx, "correct", "m1")
    assert turn.status == "summary"


def test_after_a_reopen_the_cursor_goes_to_the_first_other_pending_medicine(ctx):
    session, _turn = confirm_dolo(ctx)
    session, _turn = apply(session, ctx, "correct", "m1")  # m1 confirmed, cursor on m2
    session, turn = reopen(session, "m1", ctx)
    session, turn = apply(session, ctx, "correct", "m1")
    assert turn.awaiting.medicine_id == "m2"


def test_reopen_refuses_an_unknown_or_removed_medicine(ctx):
    session, _turn = small(ctx, ZYRTEC, ATORVA)
    with pytest.raises(InvalidInput):
        reopen(session, "m9", ctx)
    removed, _turn = apply(session, ctx, "remove", "m1")
    with pytest.raises(InvalidInput):
        reopen(removed, "m1", ctx)


def test_an_unsupported_medicine_is_never_scheduled(ctx):
    syrup = {"brand": "Ascoril LS", "strength": None, "form": "syrup", "pattern": "1-0-1", "duration_days": 5}
    session, turn = small(ctx, syrup, ATORVA)
    assert texts(turn)[-2].startswith("Ascoril LS: I can't schedule this")
    assert texts(turn)[-2].endswith("please ask your doctor or pharmacist.")
    assert texts(turn)[-1] == "Keep it without reminders, or remove it?"
    assert [o.id for o in turn.awaiting.options] == ["keep", "remove"]
    again, reply = apply(session, ctx, "yes", "m1", type="intent")
    assert again.awaiting == session.awaiting and texts(reply)[0].startswith("Please choose one")
    session, turn = apply(session, ctx, "keep", "m1")
    assert session.medicines[0].status == "confirmed"
    session, turn = apply(session, ctx, "duration:7", "m2")
    session, turn = apply(session, ctx, "correct", "m2")
    rows = {r["brand"]: r for r in finalise_rows(session, ctx)}
    syrup_row = rows["Ascoril LS"]
    assert syrup_row["unsupported_reason"] == "syrup"
    assert syrup_row["slots_json"] == "[]" and syrup_row["start_date"] is None and syrup_row["end_date"] is None


def test_relocalise_rebuilds_the_unsupported_choice_in_each_language_and_answers_nothing(ctx):
    syrup = {"brand": "Ascoril LS", "strength": None, "form": "syrup", "pattern": "1-0-1", "duration_days": 5}
    session, turn = small(ctx, syrup, ATORVA)
    english = {o.id: o.label for o in turn.awaiting.options}
    assert english["keep"] == "Keep without reminders"  # not the "Keep as written" of the unmatched-name question
    hindi, said = relocalise(session, "hi", ctx)
    assert hindi.lang == "hi" and hindi.awaiting.reason == "unsupported"
    assert {o.id: o.label for o in hindi.awaiting.options}["keep"] == "बिना रिमाइंडर के रखें"
    assert all(s.lang == "hi" for s in said.say)
    assert hindi.medicines == session.medicines and hindi.version == session.version  # nothing was answered
    back, _again = relocalise(hindi, "en", ctx)
    assert {o.id: o.label for o in back.awaiting.options} == english
    assert session.lang == "en"  # the input is never changed
    with pytest.raises(InvalidInput):
        relocalise(session, "xx", ctx)


def test_finalise_refuses_a_scheduled_medicine_with_no_duration(ctx):
    session, _turn, _reads = drive_to_summary(make_session(ctx, "printed"), ctx, {("m1", "strength"): "strength:650"})
    broken = session.model_copy(deep=True)
    broken.medicines[0].fields["duration_days"] = FieldState(value=None)
    with pytest.raises(FinaliseError, match="duration"):
        finalise_rows(broken, ctx)


def test_finalise_skips_removed_medicines_and_refuses_an_empty_list(ctx):
    session, _turn = small(ctx, ZYRTEC, ATORVA)
    only_remove, _turn = apply(session, ctx, "remove", "m1")
    only_remove, _turn = apply(only_remove, ctx, "duration:7", "m2")
    only_remove, _turn = apply(only_remove, ctx, "correct", "m2")
    assert [r["brand"] for r in finalise_rows(only_remove, ctx)] == ["Atorva 10"]
    for med in only_remove.medicines:
        med.status = "removed"
    with pytest.raises(FinaliseError):
        finalise_rows(only_remove, ctx)


def test_next_turn_repeats_the_current_question_without_changing_anything(ctx):
    session, turn = at_dolo_strength(ctx)
    before = session.model_dump_json()
    again = next_turn(session, ctx)
    assert texts(again)[-1] == "Which strength: 500 or 650?"
    assert again.awaiting == session.awaiting
    assert session.model_dump_json() == before


# -- the safety rules, over every fixture --------------------------------------------------


@pytest.mark.parametrize("sample_id", ["printed", "neat", "messy"])
@pytest.mark.parametrize("lang", ["en", "hi"])
def test_no_doubtful_value_is_ever_in_a_sentence_that_asks_is_that_correct(ctx, sample_id, lang):
    """Walk each fixture, choosing the first option; at every confirm no doubt is open, and at every
    closed choice no line says 'Is that correct?'. A bare yes at every closed choice changes nothing."""
    session, turn = start(make_session(ctx, sample_id, lang=lang), ctx)
    asks = {"en": "Is that correct?", "hi": "क्या यह सही है?"}[lang]
    for _ in range(60):
        aw = turn.awaiting
        if aw.kind == "summary":
            break
        med = next(m for m in session.medicines if m.id == aw.medicine_id)
        if aw.kind in ("field", "duration", "brand_free"):
            assert not any(asks in t for t in texts(turn))
            held, reply = apply(session, ctx, "yes", aw.medicine_id, type="intent")
            assert held.model_dump_json() == session.model_dump_json()
            assert held.awaiting == aw
            value = aw.options[0].id
        elif aw.kind == "confirm":
            assert medicine_doubts(med, ctx) == []
            assert texts(turn)[-1].endswith(asks)
            value = "correct"
        else:
            raise AssertionError(aw.kind)
        session, turn = apply(session, ctx, value, aw.medicine_id)
    assert turn.status == "summary"
    finalise_rows(session, ctx)


def test_the_hindi_read_back_is_spoken_in_hindi_with_the_brand_in_latin(ctx):
    session, turn = at_dolo_strength(ctx, "hi")
    assert texts(turn)[0].startswith("मैं हर दवा")
    assert texts(turn)[1] == "Dolo, एक गोली, सुबह और रात में, खाने के बाद, 5 दिन के लिए।"
    assert texts(turn)[-1] == "कौन सी स्ट्रेंथ है: 500 या 650?"
    session, turn = apply(session, ctx, "strength:650", "m1")
    assert texts(turn)[-1] == "Dolo 650, एक गोली, सुबह और रात में, खाने के बाद, 5 दिन के लिए। क्या यह सही है?"
    assert [o.label for o in turn.awaiting.options] == ["सही है", "बदलें"]


def test_a_brand_that_looks_like_a_template_is_only_ever_a_value(ctx):
    session, turn = small(ctx, {"brand": "{parts}", "strength": None})
    assert texts(turn)[0] == "I'll read each medicine. Please tell me if it is correct."
    assert texts(turn)[-2:] == ["I can't find that name.", "Please keep it as written or remove it."]
    assert turn.awaiting.kind == "brand_free"  # unmatched: the name is never even spoken as a template
    kept, turn = apply(session, ctx, "keep", "m1")
    assert "{parts}, one tablet" in texts(turn)[-1]


def test_fill_is_strict_about_slots(ctx):
    from app.rx.readback import fill

    assert fill("{a} and {b}", a="{b}", b="x") == "{b} and x"  # one pass: a value is never re-expanded
    with pytest.raises(KeyError):
        fill("{a}", a="1", b="2")
    with pytest.raises(KeyError):
        fill("{a} {b}", a="1")


# -- CR-01: what a caregiver says at a read-back never confirms or removes by a contraction ---------------


@pytest.mark.parametrize("text", ["isn't correct", "that isn't right", "doesn't look right", "isn’t correct"])
def test_a_denial_in_words_never_confirms_the_medicine(ctx, text):
    from app.rx.machine import parse_ctx
    from app.rx.utterance import parse

    session, _turn = start(make_session(ctx, "printed"), ctx)
    session, _turn = apply(session, ctx, "strength:650", "m1")
    assert session.awaiting.kind == "confirm"
    parsed = parse(text, parse_ctx(session, ctx))
    after, turn = apply_input(session, Input(type="intent", value=parsed, source="text"), ctx)
    assert after.medicines[0].status == "pending"
    assert turn.awaiting.kind == "change_field"


@pytest.mark.parametrize("text", ["don't remove", "dont remove", "i don't want to remove it", "mat hatao"])
def test_do_not_remove_in_words_never_removes_the_medicine(ctx, text):
    from app.rx.machine import parse_ctx
    from app.rx.utterance import parse

    session, _turn = start(make_session(ctx, "printed"), ctx)
    session, _turn = apply(session, ctx, "strength:650", "m1")
    parsed = parse(text, parse_ctx(session, ctx))
    after, _turn = apply_input(session, Input(type="intent", value=parsed, source="text"), ctx)
    assert after.medicines[0].status == "pending"


# -- CR-03: the form drugs.csv lists decides, not only the form that was written ------------------------------


@pytest.mark.parametrize(
    ("brand", "reason"), [("Ascoril LS", "syrup"), ("Lantus", "insulin")]
)
def test_a_listed_syrup_or_injection_is_not_scheduled_even_when_the_photo_says_tablet(ctx, brand, reason):
    session, turn = small(ctx, {"brand": brand, "strength": None, "form": "tablet", "pattern": "BD"})
    med = session.medicines[0]
    assert med.unsupported_reason == reason
    assert turn.awaiting.kind == "confirm" and turn.awaiting.reason == "unsupported"
    assert [o.id for o in turn.awaiting.options] == ["keep", "remove"]
    assert not any("Is that correct" in t for t in texts(turn))
    assert finalise_after_keep(session, ctx, med)["unsupported_reason"] == reason


def finalise_after_keep(session, ctx, med):
    session, _turn = apply(session, ctx, "keep", med.id)
    row = finalise_rows(session, ctx)[0]
    assert row["slots_json"] == "[]" and row["start_date"] is None
    return row


def test_a_listed_tablet_written_as_a_tablet_is_still_scheduled(ctx):
    session, _turn = small(ctx, {"brand": "Dolo 650", "strength": "650"})
    assert session.medicines[0].unsupported_reason is None


def test_a_written_syrup_for_a_listed_tablet_is_still_not_scheduled(ctx):
    session, _turn = small(ctx, {"brand": "Dolo 650", "strength": "650", "form": "syrup"})
    assert session.medicines[0].unsupported_reason == "syrup"


# -- WR-05: Document AI's own "none" food value is no food instruction, not a question ---------------------


def test_a_none_food_value_from_document_ai_raises_no_food_question(ctx):
    session, turn = small(ctx, {"brand": "Dolo 650", "strength": "650", "food": "none"})
    assert {d.field for d in medicine_doubts(session.medicines[0], ctx)} == set()
    assert turn.awaiting.kind == "confirm"
    assert "after food" not in texts(turn)[-1] and "before food" not in texts(turn)[-1]


# -- WR-01: the lock holds in the reducer too ----------------------------------------------------------------


def test_only_an_unreadable_pattern_leaves_a_medicine_editable(ctx):
    from app.rx.machine import edit_medicine, is_locked

    weekly, _turn = small(ctx, {"brand": "Losar 50", "strength": "50", "pattern": "once weekly"})
    assert weekly.medicines[0].unsupported_reason == "weekly" and is_locked(weekly.medicines[0])
    with pytest.raises(InvalidInput):
        edit_medicine(weekly, "m1", {"pattern": "OD"}, ctx)

    unreadable, turn = small(ctx, {"brand": "Losar 50", "strength": "50", "pattern": "xyzzy"})
    assert unreadable.medicines[0].unsupported_reason == "pattern_unreadable"
    assert not is_locked(unreadable.medicines[0])
    assert next(c for c in turn.view["medicines"] if c["id"] == "m1")["locked"] is False
    fixed, _turn = edit_medicine(unreadable, "m1", {"pattern": "OD"}, ctx)  # still read back and needs an explicit yes
    assert fixed.medicines[0].unsupported_reason is None and fixed.medicines[0].status == "pending"


# -- WR-02: a typed or spoken remove is read back and needs an explicit yes ---------------------------------


def at_read_back(ctx, lang="en"):
    session, _turn = start(make_session(ctx, "printed", lang=lang), ctx)
    session, turn = apply(session, ctx, "strength:650", "m1")
    assert turn.awaiting.kind == "confirm"
    return session


def say_words(session, ctx, text, source="text"):
    from app.rx.machine import parse_ctx
    from app.rx.utterance import parse

    parsed = parse(text, parse_ctx(session, ctx))
    return apply_input(session, Input(type="intent", value=parsed, source=source), ctx)


def test_a_spoken_remove_is_only_a_pending_removal(ctx):
    session = at_read_back(ctx)
    pending, turn = say_words(session, ctx, "remove")
    assert pending.medicines[0].status == "pending"
    assert turn.awaiting.kind == "remove_confirm" and turn.awaiting.medicine_id == "m1"
    assert texts(turn) == ["Remove Dolo 650? Say yes to remove it, or no to keep it."]
    assert [o.id for o in turn.awaiting.options] == ["remove", "keep_medicine"]
    assert [m["status"] for m in turn.view["medicines"]][0] == "pending"


def test_only_an_explicit_yes_or_the_remove_tap_removes(ctx):
    pending, _turn = say_words(at_read_back(ctx), ctx, "hata do")
    for yes in ("yes", "haan", "remove it", "ji"):
        gone, turn = say_words(pending, ctx, yes)
        assert gone.medicines[0].status == "removed", yes
        assert turn.awaiting.medicine_id == "m2"
    tapped, _turn = apply(pending, ctx, "remove", "m1")
    assert tapped.medicines[0].status == "removed"
    tapped_yes, _turn = apply(pending, ctx, "yes", "m1", type="intent")
    assert tapped_yes.medicines[0].status == "removed"


def test_no_undo_or_anything_unclear_keeps_the_medicine(ctx):
    pending, _turn = say_words(at_read_back(ctx), ctx, "remove")
    for answer_text in ("no", "nahi", "keep it", "don't remove it", "mat hatao"):
        kept, turn = say_words(pending, ctx, answer_text)
        assert kept.medicines[0].status == "pending", answer_text
        assert turn.awaiting.kind == "confirm" and turn.awaiting.medicine_id == "m1", answer_text
        assert texts(turn)[-1].endswith("Is that correct?")  # read back again from the start
    unclear, turn = say_words(pending, ctx, "banana")
    assert unclear.medicines[0].status == "pending" and unclear.awaiting.kind == "remove_confirm"
    assert texts(turn) == ["Sorry, I didn't catch that. Please tap or type your answer."]
    tapped, _turn = apply(pending, ctx, "keep_medicine", "m1")
    assert tapped.medicines[0].status == "pending" and tapped.awaiting.kind == "confirm"


def test_a_pending_removal_survives_a_reload_and_a_language_switch(ctx):
    pending, _turn = say_words(at_read_back(ctx), ctx, "remove")
    again = next_turn(pending, ctx)
    assert again.awaiting.kind == "remove_confirm" and texts(again)[0].startswith("Remove Dolo 650?")
    hindi, turn = relocalise(pending, "hi", ctx)
    assert turn.awaiting.kind == "remove_confirm"
    assert [o.label for o in turn.awaiting.options] == ["हटाएं", "रखें"]
    assert "Dolo 650" in texts(turn)[0] and "हटाना" in texts(turn)[0]


def test_a_pending_removal_is_dropped_when_another_card_is_reopened_and_the_summary_never_sees_it(ctx):
    session, _turn, _reads = drive_to_summary(make_session(ctx, "printed"), ctx, {("m1", "strength"): "strength:650"})
    reopened, _turn = reopen(session, "m1", ctx)
    pending, _turn = say_words(reopened, ctx, "remove")
    assert pending.medicines[0].status == "pending"
    with pytest.raises(FinaliseError):
        finalise_rows(pending, ctx)  # nothing is saved while a removal waits for its yes


def test_the_llm_is_never_asked_at_a_pending_removal(ctx):
    from app.rx.llm_fallback import propose
    from app.rx.machine import parse_ctx

    pending, _turn = say_words(at_read_back(ctx), ctx, "remove")
    pctx = parse_ctx(pending, ctx)
    assert pctx.awaiting == "remove_confirm"

    class Boom:
        live = True

        async def classify_json(self, **_kwargs):
            raise AssertionError("the model must not be asked")

    import asyncio

    assert asyncio.run(propose(Boom(), utterance="remove", awaiting=pctx, medicine=None, redact=[], validate=lambda _p: True)) is None


# -- CR-02: every field below the confidence threshold is asked, not only the ones the first version listed ------


def cards_conf(med, **conf):
    """One card whose per-field confidences are given; anything not named is confident (0.95)."""
    base = {"brand": "Losar 50", "strength": "50", "form": "tablet", "dose_count": 1, "pattern": "1-0-0", "food": "PC", "duration_days": 15}
    base.update(med)
    scores = {k: conf.get(k, 0.95) if v is not None else 0.0 for k, v in base.items()}
    return cards_from_response(
        {"result": {"medicines": [base]}, "annotations": {"medicines": [{k: {"confidence": c} for k, c in scores.items()}]}}
    )


def one(ctx, med=None, lang="en", **conf):
    return start(make_session(ctx, "hand", lang=lang, cards=cards_conf(med or {}, **conf)), ctx)


def test_a_confident_card_goes_straight_to_the_read_back_and_a_bare_yes_confirms_it(ctx):
    session, turn = one(ctx)
    assert turn.awaiting.kind == "confirm"
    assert texts(turn)[-1] == "Losar 50, one tablet, in the morning, after food, for 15 days. Is that correct?"
    done, _turn = apply(session, ctx, "yes", "m1", type="intent")
    assert done.medicines[0].status == "confirmed"


def test_a_low_confidence_duration_is_asked_with_the_read_value_first_and_never_spoken_as_fact(ctx):
    session, turn = one(ctx, duration_days=0.2)
    assert turn.awaiting.kind == "duration" and turn.awaiting.field == "duration_days"
    assert [o.id for o in turn.awaiting.options] == [
        "duration:15", "duration:5", "duration:7", "duration:10", "duration:14", "duration:30", "duration:ongoing",
    ]
    assert [o.label for o in turn.awaiting.options][:2] == ["15 days", "5 days"]
    assert not any("15 days" in t or "Is that correct" in t for t in texts(turn))
    assert next(c for c in turn.view["medicines"] if c["id"] == "m1")["fields"]["duration_days"]["doubtful"] is True
    # A bare yes cannot pass it; picking the read value (or another) does, and then the sentence says it.
    again, said = apply(session, ctx, "yes", "m1", type="intent")
    assert again.awaiting.kind == "duration" and again.medicines[0].status == "pending"
    assert texts(said) == ["Please choose one: 15 days, 5 days, 7 days, 10 days, 14 days, 30 days or Ongoing."]
    picked, turn = apply(session, ctx, "duration:15", "m1")
    assert turn.awaiting.kind == "confirm" and texts(turn)[-1].endswith("for 15 days. Is that correct?")
    other, turn = apply(session, ctx, "duration:7", "m1")
    assert texts(turn)[-1].endswith("for 7 days. Is that correct?")


def test_a_low_confidence_duration_can_be_answered_in_words_and_survives_a_language_switch(ctx):
    session, turn = one(ctx, duration_days=0.2)
    after, turn = say_words(session, ctx, "15 days")
    assert after.medicines[0].fields["duration_days"].value == 15 and turn.awaiting.kind == "confirm"
    hindi, turn = relocalise(session, "hi", ctx)
    assert [o.label for o in turn.awaiting.options][:2] == ["15 दिन", "5 दिन"]


def test_ongoing_read_with_low_confidence_leads_the_choice_too(ctx):
    _session, turn = one(ctx, {"duration_days": "ongoing"}, duration_days=0.3)
    assert turn.awaiting.kind == "duration" and turn.awaiting.options[0].id == "duration:ongoing"


def test_a_confident_duration_is_not_asked(ctx):
    _session, turn = one(ctx, duration_days=0.8)
    assert turn.awaiting.kind == "confirm"  # the threshold is "below 0.8"


def test_a_low_confidence_exact_brand_is_asked_with_its_family_and_a_bare_yes_cannot_pass(ctx):
    session, turn = one(ctx, brand=0.3)
    assert turn.awaiting.kind == "field" and turn.awaiting.field == "brand"
    assert turn.awaiting.options[0].id.startswith("brand:") and turn.awaiting.options[-1].id == "brand:__none__"
    assert "Losar 50" not in " ".join(texts(turn)[:-1])
    again, _turn = apply(session, ctx, "yes", "m1", type="intent")
    assert again.awaiting.kind == "field" and again.medicines[0].status == "pending"
    picked, turn = apply(session, ctx, turn.awaiting.options[0].id, "m1")
    assert turn.awaiting.kind == "confirm" and picked.medicines[0].matched_family is not None


def test_a_low_confidence_strength_of_a_single_strength_family_is_asked(ctx):
    session, turn = one(ctx, strength=0.3)
    assert turn.awaiting.kind == "field" and turn.awaiting.field == "strength"
    assert [o.id for o in turn.awaiting.options] == ["strength:50"]
    again, _turn = apply(session, ctx, "yes", "m1", type="intent")
    assert again.awaiting.kind == "field"
    picked, turn = apply(session, ctx, "strength:50", "m1")
    assert turn.awaiting.kind == "confirm"


def test_a_low_confidence_none_food_is_asked_but_an_unwritten_one_is_not(ctx):
    _session, turn = one(ctx, {"food": "none"}, food=0.3)
    assert turn.awaiting.kind == "field" and turn.awaiting.field == "food"
    _session, turn = one(ctx, {"food": None})
    assert turn.awaiting.kind == "confirm"


def test_a_positional_dose_that_disagrees_with_a_barely_legible_dose_asks_the_timing(ctx):
    _session, turn = one(ctx, {"pattern": "1-0-1", "dose_count": 2}, dose_count=0.3)
    assert turn.awaiting.kind == "field" and turn.awaiting.field == "pattern"
    assert turn.awaiting.options[0].id == "pattern:1-0-1"
    _session, turn = one(ctx, {"pattern": "1-0-1", "dose_count": 1}, dose_count=0.3)  # they agree: nothing to ask
    assert turn.awaiting.kind == "confirm"


def test_a_low_confidence_letter_pattern_dose_and_pattern_are_still_asked(ctx):
    _session, turn = one(ctx, {"pattern": "BD"}, pattern=0.3)
    assert turn.awaiting.field == "pattern"
    _session, turn = one(ctx, {"pattern": "BD"}, dose_count=0.3)
    assert turn.awaiting.field == "dose_count"


# -- WR-06: a missing confidence is doubtful, not confident -------------------------------------------------


def cards_no_confidence(med=None):
    base = {"brand": "Losar 50", "strength": "50", "form": "tablet", "dose_count": 1, "pattern": "1-0-0", "food": "PC", "duration_days": 15}
    base.update(med or {})
    return cards_from_response({"result": {"medicines": [base]}})  # no annotations at all: no confidence for any field


def test_values_read_with_no_confidence_are_every_one_doubtful(ctx):
    from app.rx.extraction import policy_confidence

    session, turn = start(make_session(ctx, "hand", cards=cards_no_confidence()), ctx)
    med = session.medicines[0]
    assert all(med.fields[name].confidence is None for name in ("brand", "strength", "pattern", "food", "duration_days"))
    assert policy_confidence(med.fields["brand"]) == 0.0
    assert turn.awaiting.kind == "field" and turn.awaiting.field == "brand"
    assert {d.field for d in medicine_doubts(med, ctx)} == {"brand", "strength", "pattern", "food"}
    assert next(c for c in turn.view["medicines"])["fields"]["duration_days"]["doubtful"] is True


def test_with_no_confidence_nothing_is_spoken_or_accepted_until_every_doubt_is_answered(ctx):
    session, turn = start(make_session(ctx, "hand", cards=cards_no_confidence()), ctx)
    answers = 0
    while turn.awaiting.kind in ("field", "duration"):
        again, _said = apply(session, ctx, "yes", "m1", type="intent")  # a bare yes never passes any of them
        assert again.awaiting == session.awaiting
        session, turn = apply(session, ctx, turn.awaiting.options[0].id, "m1")
        answers += 1
        assert answers < 10
    assert turn.awaiting.kind == "confirm" and answers == 5  # brand, strength, pattern, food, duration
    assert texts(turn)[-1] == "Losar 50, one tablet, in the morning, before food, for 15 days. Is that correct?"  # AC: the first food option


def test_fields_filled_from_the_list_or_settled_by_the_caregiver_are_not_doubted_for_having_no_score(ctx):
    from app.rx.extraction import policy_confidence
    from app.rx.model import FieldState

    assert policy_confidence(FieldState(value="50", confidence=None, source="match")) is None
    assert policy_confidence(FieldState(value="50", confidence=None, source="caregiver_tap")) is None
    assert policy_confidence(FieldState(value=None, confidence=None, source="extracted")) is None
    assert policy_confidence(FieldState(value="50", confidence=0.9, source="extracted")) == 0.9
    assert policy_confidence(FieldState(value="50", confidence=None, source="extracted")) == 0.0
