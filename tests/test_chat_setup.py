"""The chat-mode reducer and the setup-call script over the hand-written sample fixtures (plan 02.1-01).

Pure and offline: the real data directory, a fixed IST `now` (Sat 28 Nov 2026, 15:00) and the profile's default
meal times. Nothing here touches the network, a clock or a route.
"""

import ast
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
    assert all(m.confirmed_via == "chat" for m in session.medicines)  # nobody was read these medicines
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


# -- the setup script: consent first, sane meal times, the told plan is the saved plan, honest copy ----------


def settle(ctx, sample="printed", lang="en", picks=None):
    """A chat session driven to its summary. `picks` maps an awaiting field or kind to the option id to tap."""
    picks = picks or {}
    session, turn = start(make_session(ctx, sample, lang), ctx)
    for _ in range(40):
        aw = turn.awaiting
        if aw.kind == "summary":
            return session
        wanted = picks.get(aw.kind) or picks.get(aw.field) or aw.options[0].id
        wanted = next((o.id for o in aw.options if o.label == wanted), wanted)  # a pick may be an option label
        session, turn = answer(session, ctx, wanted, aw.medicine_id)
    raise AssertionError("did not reach the summary")


def names_in(session, ctx):
    """Every word that names one of the prescription's medicines: written brand, matched brand, family, ingredients."""
    words = set()
    for med in session.medicines:
        text = [str(med.fields["brand"].value or ""), med.matched_brand or "", med.generic_ingredients or ""]
        if med.matched_family:
            text.append(ctx.matcher.label(med.matched_family))
        text.extend(med.ingredients)
        for chunk in text:
            words |= {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z-]{3,}", chunk)} - {"tablet", "capsule"}
    return words


def mentions(text, words):
    return sorted(w for w in words if re.search(rf"\b{re.escape(w)}\b", text, re.IGNORECASE))


@pytest.mark.parametrize("lang", ["en", "hi"])
@pytest.mark.parametrize("sample", SAMPLES)
def test_nothing_names_a_medicine_before_the_agreement_yes(ctx, sample, lang):
    session = settle(ctx, sample, lang)
    words = names_in(session, ctx)
    assert words, "the fixture should have medicine names to look for"
    state = new_state(session, lang)
    turns = [opening(state, ctx), current_turn(state, session, ctx)]
    for refusal in ("no", "not_now"):
        turns.append(apply_choice(state, refusal, session, ctx)[1])
    for turn in turns:
        for said in turn.say:
            assert mentions(said.text, words) == [], f"{said.phrase_id} names a medicine before the yes"
    # and the first line after the yes is the first meal question, which names nothing either
    _state, after_yes = apply_choice(state, "yes", session, ctx)
    assert [s.phrase_id for s in after_yes.say] == ["setup_ask_breakfast"]


@pytest.mark.parametrize("lang", ["en", "hi"])
@pytest.mark.parametrize("step", ["consent", "plan"])
def test_a_no_ends_the_call_exactly_like_not_now(ctx, lang, step):
    """D-P6: the No tap is Not now: same outcome, same closing line, no refusal outcome is ever written."""
    session = settle(ctx, SAMPLES[0], lang)
    state = new_state(session, lang)
    if step == "plan":
        state = state.model_copy(update={"step": "plan", "meals": dict(setup.D06_DEFAULTS)})
    ended = {}
    for option in ("no", "not_now"):
        new, turn = apply_choice(state, option, session, ctx)
        assert new.outcome == "not_now" and new.step == "done"
        assert turn.ended is True and turn.outcome == "not_now"
        assert [s.phrase_id for s in turn.say] == ["setup_not_now"]
        ended[option] = (new, turn)
    assert ended["no"] == ended["not_now"]


def test_the_opening_says_it_is_an_automated_assistant_and_asks_for_agreement(ctx):
    session = settle(ctx)
    turn = opening(new_state(session), ctx)
    assert [s.text for s in turn.say] == [
        "Hello, this is Nadi. Your family set me up to help you take your medicines on time. "
        "I'm an automated assistant. Can I help you set up your reminders?"
    ]
    assert [(o.id, o.label) for o in turn.options] == [("yes", "Yes"), ("no", "No"), ("not_now", "Not now")]
    hindi = opening(new_state(session, "hi"), ctx)
    assert [o.label for o in hindi.options] == ["हाँ", "नहीं", "अभी नहीं"]


def labels(state):
    return [o.label for o in meal_options(state)]


def test_meal_options_for_the_default_profile(ctx):
    base = SetupState(prescription_id="x", lang="en", profile_meals=dict(PROFILE))
    asked = {}
    state = base
    for index, meal in enumerate(setup.MEALS):
        state = state.model_copy(update={"meal_index": index})
        asked[meal] = labels(state)
        state = state.model_copy(update={"meals": {**state.meals, meal: PROFILE[meal]}})
    assert asked == {
        "breakfast": ["7:30", "8:00", "8:30"],
        "lunch": ["13:00", "13:30", "14:00"],
        "dinner": ["20:00", "20:30", "21:00"],
        "bedtime": ["21:30", "22:00", "22:30"],
    }
    assert [o.id for o in meal_options(base)] == ["time:07:30", "time:08:00", "time:08:30"]


def test_no_bedtime_option_is_at_or_before_a_late_dinner(ctx):
    state = SetupState(
        prescription_id="x",
        lang="en",
        meal_index=3,
        meals={"breakfast": "08:00", "lunch": "13:30", "dinner": "21:30"},
        profile_meals=dict(PROFILE),
    )
    assert labels(state) == ["22:00", "22:30"]
    later = state.model_copy(update={"meals": {**state.meals, "dinner": "22:30"}})
    assert labels(later) == ["23:00", "23:30"]  # nothing from the profile is left, so previous + 30 and + 60
    # a dinner so late that no suggestion is left still gets a way forward, strictly after it
    last = state.model_copy(update={"meals": {**state.meals, "dinner": "23:45"}})
    options = meal_options(last)
    assert options and all(o.id > "time:23:45" for o in options)


@pytest.mark.parametrize("step", ["consent", "meal", "plan"])
def test_an_option_that_was_not_offered_raises_and_changes_nothing(ctx, step):
    session = settle(ctx)
    state = new_state(session)
    if step != "consent":
        state, _turn = apply_choice(state, "yes", session, ctx)
    if step == "plan":
        for hhmm in ("08:00", "13:30", "20:30", "22:00"):
            state, _turn = apply_choice(state, f"time:{hhmm}", session, ctx)
    before = state.model_dump()
    bad = {"consent": ["maybe", "time:08:00"], "meal": ["time:09:45", "yes", "no"], "plan": ["time:08:00", "maybe"]}[step]
    for option_id in bad:
        with pytest.raises(InvalidInput):
            apply_choice(state, option_id, session, ctx)
    assert state.model_dump() == before
    done = state.model_copy(update={"step": "done", "outcome": "agreed"})
    with pytest.raises(InvalidInput):
        apply_choice(done, "yes", session, ctx)


def rung(rows, call_ctx):
    from datetime import date

    out = []
    for row in rows:
        for meal, _count in json.loads(row["slots_json"]):
            out.append(f"{ring_at(date.fromisoformat(row['start_date']), meal, row['food'], call_ctx.meals).at:%H:%M}")
    return sorted(out)


def test_the_plan_told_is_the_plan_saved_with_an_early_breakfast(ctx):
    session = settle(ctx, picks={"strength": "strength:650", "brand": "Pan 40"})
    profile = {**PROFILE, "breakfast": "07:00"}
    state, turn = run_call(new_state(session, profile=profile), session, ctx, times=("07:00", "13:30", "20:30", "22:00"))
    plan = next(s.text for s in turn.say if s.phrase_id == "setup_plan")
    assert "at 6:30 for Pan 40, before breakfast" in plan and "at 7:30 for Dolo 650, after breakfast" in plan
    told = re.findall(r"at (\d{1,2}:\d{2}) for", plan)
    saved = rung(finalise_rows(session, setup.ctx_with_meals(state, ctx)), setup.ctx_with_meals(state, ctx))
    assert sorted(f"{int(t.split(':')[0]):02d}:{t.split(':')[1]}" for t in told) == saved == ["06:30", "07:30", "21:00"]


def test_sos_and_unsupported_medicines_are_explained_but_never_in_a_plan_part(ctx):
    session = settle(ctx, picks={"strength": "strength:650", "brand": "Pan 40"})
    edited, turn = edit_medicine(session, "m2", {"pattern": "weekly"}, ctx)
    assert turn.awaiting.reason == "unsupported"
    session, turn = answer(edited, ctx, "keep", "m2")
    assert turn.awaiting.kind == "summary"
    state, turn = run_call(new_state(session), session, ctx)
    ids = [s.phrase_id for s in turn.say]
    assert ids.count("setup_sos") == 1 and ids.count("unsupported_line") == 1
    plan = next(s.text for s in turn.say if s.phrase_id == "setup_plan")
    assert "Combiflam" not in plan and "Pan" not in plan
    assert "Dolo 650" in plan
    assert not any(s.phrase_id == "setup_purpose" and "Combiflam" in s.text for s in turn.say)


def test_an_unmatched_medicine_kept_as_written_gets_advised_never_an_invented_purpose(ctx):
    session = settle(ctx, "neat", picks={"brand": "brand:__none__", "brand_free": "keep"})
    unmatched = [m for m in session.medicines if m.match_tier == "none" and m.status == "confirmed"]
    assert unmatched, "the neat sample should leave a medicine kept as written"
    state, turn = run_call(new_state(session), session, ctx)
    ids = [s.phrase_id for s in turn.say]
    matched_with_purpose = [
        m
        for m in session.medicines
        if m.matched_brand and ctx.ref.drugs_by_brand[m.matched_brand.lower()].sensitivity == "none"
        and ctx.ref.drugs_by_brand[m.matched_brand.lower()].patient_purpose
    ]
    assert ids.count("setup_purpose") == len(matched_with_purpose)
    assert ids.count("setup_advised") == len(session.medicines) - len(matched_with_purpose)
    purposes = [s.text for s in turn.say if s.phrase_id == "setup_purpose"]
    assert all(p.startswith("It is for ") for p in purposes)


def test_hindi_states_a_purpose_only_from_the_labelled_hindi_list(ctx):
    """Plan 02.1-06: the Hindi purpose is the data/purposes_hi.json wording (not native-reviewed), never the English
    drugs.csv text; a medicine with no Hindi wording is told as advised by the doctor."""
    session = settle(ctx, "printed", "hi", picks={"strength": "strength:650", "brand": "Pan 40"})
    _state, turn = run_call(new_state(session, "hi"), session, ctx)
    ids = [s.phrase_id for s in turn.say]
    assert ids.count("setup_purpose") + ids.count("setup_advised") == 3
    told = [s.text for s in turn.say if s.phrase_id == "setup_purpose"]
    assert told and all(text.startswith("यह ") and text.endswith(" के लिए है।") for text in told)
    assert not any(re.search("[A-Za-z]{4,}", text) for text in told)  # no English drugs.csv wording leaks into Hindi
    assert set(ctx.ref.purposes.values()) >= {text.removeprefix("यह ").removesuffix(" के लिए है।") for text in told}


def test_plan_message_lists_the_same_times_and_names_as_the_plan_line(ctx):
    session = settle(ctx, picks={"strength": "strength:650", "brand": "Pan 40"})
    state, _turn = run_call(new_state(session), session, ctx)
    spoken = plan_line(state, session, ctx).text
    call_ctx = setup.ctx_with_meals(state, ctx)
    message = plan_message(session, call_ctx, "Test Patient").split("\n")
    assert message[0] == "Plan for Test Patient, by call time:"
    told = re.findall(r"at (\d{1,2}:\d{2}) for (.+?), (?:before|after) (\w+)", spoken)
    lines = [m for m in message if re.match(r"\d{1,2}:\d{2}: ", m)]
    assert len(lines) == len(told) == 3
    for (time, names, meal), text in zip(told, lines, strict=True):
        assert text.startswith(f"{time}: ") and names in text and meal in text
    assert message[-1] == "Combiflam: only when needed, no call."


def test_plan_line_is_none_when_nothing_rings(ctx):
    session = settle(ctx, picks={"strength": "strength:650", "brand": "Pan 40"})
    only_sos = session.model_copy(deep=True)
    for med in only_sos.medicines:
        if med.id != "m3":
            med.status = "removed"
    state = new_state(only_sos)
    assert plan_line(state, only_sos, ctx) is None


HONEST_BAD_EN = re.compile(r"started|are set|is set|have begun", re.IGNORECASE)


def test_honest_copy_in_every_setup_and_chat_phrase_in_both_languages():
    phrases = {lang: json.loads((DATA / f"phrases_{lang}.json").read_text(encoding="utf-8")) for lang in ("en", "hi")}
    for lang, entries in phrases.items():
        ours = {k: v for k, v in entries.items() if k.startswith(("setup_", "chat_", "alert_"))}
        assert len(ours) >= 30, "the setup_ and chat_ phrases are missing"
        for key, text in ours.items():
            if lang == "en":
                assert not HONEST_BAD_EN.search(text), f"{key} claims reminders have started: {text!r}"
            else:
                assert "शुरू हो" not in text, f"{key} claims reminders have started: {text!r}"
    assert phrases["en"]["setup_agreed"] == "Your medicine schedule is saved. Goodbye."
    assert phrases["hi"]["_meta"]["review"] == "not native-reviewed"


@pytest.mark.parametrize("lang", ["en", "hi"])
def test_nothing_said_on_a_whole_call_claims_reminders_have_started(ctx, lang):
    session = settle(ctx, "printed", lang, picks={"strength": "strength:650", "brand": "Pan 40"})
    state = new_state(session, lang)
    said = [s.text for s in opening(state, ctx).say]
    state, turn = run_call(state, session, ctx)
    said += [s.text for s in turn.say]
    state, turn = apply_choice(state, "yes", session, ctx)
    said += [s.text for s in turn.say]
    bad = HONEST_BAD_EN if lang == "en" else re.compile("शुरू हो")
    assert not [t for t in said if bad.search(t)]
    assert turn.ended and turn.outcome == "agreed"


def test_setup_py_imports_nothing_from_the_database_the_routes_or_the_providers():
    tree = ast.parse(Path("app/calls/setup.py").read_text(encoding="utf-8"))
    modules = [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module]
    modules += [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    assert [m for m in modules if m.startswith(("app.db", "app.api", "app.providers"))] == []
