"""The chat asks what is missing in plain words, and never rings the setup call for a plan that cannot be saved.

A live run reached the final Yes with a plan finalise_rows refused (FinaliseError), so the patient sat through the call
and nothing was saved. The summary is now only reached when every kept medicine's plan is whole; any gap is one question
with tap chips (Morning, Afternoon, Night ...), never a shorthand code (1-0-1, BD, OD).
"""

import logging
import re
from datetime import datetime
from pathlib import Path

import pytest

from app.calls.slots import DEFAULT_MEAL_TIMES
from app.clock import IST
from app.db.connection import connect
from tests.conftest import RX_PROFILE
from app.refdata.loader import get_reference_data
from app.rx import store
from app.rx.extraction import refresh
from app.rx.machine import (
    Ctx,
    FinaliseError,
    apply_input,
    check_saveable,
    finalise_rows,
    new_session,
    reask_incomplete,
    relocalise,
    start,
    typed_medicine,
)
from app.rx.matcher import BrandMatcher
from app.rx.model import FieldState, Input
from tests.test_chat_typed import rows, type_in, walk_call
from tests.test_setup_flow import open_chat_client, reply, tap

DATA = Path("data")
NOW = datetime(2026, 11, 28, 15, 0, tzinfo=IST)
TIMING_LABELS = ["Morning", "Afternoon", "Night", "Morning and night", "3 times a day", "Only when needed"]
TIMING_IDS = ["pattern:1-0-0", "pattern:0-1-0", "pattern:0-0-1", "pattern:1-0-1", "pattern:1-1-1", "pattern:SOS"]
SHORTHAND = re.compile(r"\b\d-\d-\d\b|\b(OD|BD|TDS|QID|HS)\b")


@pytest.fixture(scope="module")
def ctx():
    ref = get_reference_data(DATA)
    return Ctx(ref=ref, matcher=BrandMatcher(ref), now=NOW, meals=dict(DEFAULT_MEAL_TIMES))


def chat_session(ctx, medicines, lang="en"):
    session = new_session(
        prescription_id="b" * 32, lang=lang, source="typed", sample_id=None, provenance_kind="live",
        provenance_line="typed", cards=[], ctx=ctx, mode="chat",
    )  # fmt: skip
    return session.model_copy(update={"medicines": medicines})


def typed(ctx, position, **fields):
    return typed_medicine(position, fields, ctx)


def labels(turn):
    return [o.label for o in turn.awaiting.options]


# -- the gap that reached the call: a letter pattern whose dose could not be read ---------------------------------


def unreadable_dose(ctx):
    """Dolo 650, BD, 5 days, but a dose of "1 tab" that means no number: nothing in the doubt policy asks it."""
    med = typed(ctx, 1, brand="Dolo 650", pattern="BD", duration="5")
    med.fields["dose_count"] = FieldState(value="1 tab", confidence=None, source="caregiver_text")
    refresh(med, ctx)
    return med


def test_a_plan_that_could_not_be_saved_used_to_reach_the_summary(ctx):
    med = unreadable_dose(ctx)
    session = chat_session(ctx, [med])
    session.medicines[0].status = "confirmed"
    with pytest.raises(FinaliseError, match="Dolo 650 has no usable timing"):
        finalise_rows(session, ctx)
    assert check_saveable(session, ctx) == "Dolo 650 has no usable timing (dose_count is required for a letter pattern)"


def test_the_chat_asks_the_timing_in_plain_words_before_the_summary_and_the_call(ctx):
    session, turn = start(chat_session(ctx, [unreadable_dose(ctx)]), ctx)
    assert turn.status != "summary" and session.awaiting.kind == "field" and session.awaiting.field == "pattern"
    assert session.awaiting.reason == "timing_gap"
    assert turn.say[-1].text == "When do you take Dolo 650?"
    assert [o.id for o in turn.awaiting.options] == TIMING_IDS
    assert labels(turn) == TIMING_LABELS
    assert not any(SHORTHAND.search(label) for label in labels(turn))

    session, turn = apply_input(session, Input(type="choice", value="pattern:1-0-1", source="tap"), ctx)
    assert turn.status == "summary"
    rows_ = finalise_rows(session, ctx)
    assert (rows_[0]["pattern_code"], rows_[0]["slots_json"]) == ("1-0-1", '[["breakfast", 1.0], ["dinner", 1.0]]')
    assert check_saveable(session, ctx) is None


def test_only_when_needed_is_sos_and_needs_no_duration(ctx):
    session, _ = start(chat_session(ctx, [unreadable_dose(ctx)]), ctx)
    session, turn = apply_input(session, Input(type="choice", value="pattern:SOS", source="tap"), ctx)
    assert turn.status == "summary"
    (row,) = finalise_rows(session, ctx)
    assert row["is_sos"] == 1 and row["slots_json"] == "[]"


def test_the_plain_chips_are_hindi_in_hindi_and_stay_when_the_language_changes(ctx):
    session, turn = start(chat_session(ctx, [unreadable_dose(ctx)], lang="hi"), ctx)
    assert turn.say[-1].text == "Dolo 650 कब लेनी है?"
    assert labels(turn) == ["सुबह", "दोपहर", "रात", "सुबह और रात", "दिन में 3 बार", "सिर्फ़ ज़रूरत पड़ने पर"]
    english, turn = relocalise(session, "en", ctx)
    assert labels(turn) == TIMING_LABELS and turn.say[-1].text == "When do you take Dolo 650?"
    assert [o.id for o in english.awaiting.options] == TIMING_IDS


# -- a missing duration, and a medicine nobody answered ------------------------------------------------------------


def test_a_confirmed_medicine_with_no_duration_is_asked_with_plain_chips(ctx):
    session, _ = start(chat_session(ctx, [typed(ctx, 1, brand="Dolo 650", pattern="1-0-1", duration="5")]), ctx)
    assert session.awaiting.kind == "summary"
    med = session.medicines[0]
    med.fields["duration_days"] = FieldState(value=None, confidence=None, source="extracted")  # as if it were lost
    assert check_saveable(session, ctx) == "Dolo 650 has no duration"

    reopened = reask_incomplete(session, ctx)
    assert reopened is not None
    asked, turn = reopened
    assert asked.awaiting.kind == "duration" and turn.say[-1].text == "How many days should you take Dolo 650?"
    assert [o.id for o in turn.awaiting.options] == ["duration:5", "duration:7", "duration:30", "duration:ongoing"]
    assert labels(turn) == ["5 days", "1 week", "1 month", "Until the doctor says stop"]
    done, turn = apply_input(asked, Input(type="choice", value="duration:ongoing", source="tap"), ctx)
    assert turn.status == "summary"
    (row,) = finalise_rows(done, ctx)
    assert row["ongoing"] == 1 and row["duration_days"] is None


def test_a_medicine_nobody_confirmed_is_asked_again_not_summarised(ctx):
    session, _ = start(chat_session(ctx, [typed(ctx, 1, brand="Dolo 650", pattern="1-0-1", duration="5")]), ctx)
    med = session.medicines[0]
    med.status = "pending"
    med.fields["pattern"] = FieldState(value=None, confidence=None, source="extracted")  # and its timing is unknown
    refresh(med, ctx)
    session.awaiting.kind = "summary"
    assert check_saveable(session, ctx) == "medicines not confirmed yet: m1"
    reopened = reask_incomplete(session, ctx)
    assert reopened is not None
    asked, turn = reopened
    assert asked.awaiting.kind == "field" and asked.awaiting.field == "pattern"
    assert labels(turn) == TIMING_LABELS


def test_everything_whole_means_nothing_is_asked(ctx):
    session, _ = start(chat_session(ctx, [typed(ctx, 1, brand="Dolo 650", pattern="1-0-1", duration="5")]), ctx)
    assert session.awaiting.kind == "summary" and check_saveable(session, ctx) is None
    assert reask_incomplete(session, ctx) is None


# -- an unreadable timing: plain chips, and Remove only for that medicine -------------------------------------------


def test_an_unreadable_timing_is_asked_in_plain_words_with_remove_this_medicine_only(ctx):
    bad = typed(ctx, 1, brand="Dolo 650", duration="5")
    bad.fields["pattern"] = FieldState(value="twice maybe", confidence=None, source="caregiver_text")
    refresh(bad, ctx)
    assert bad.unsupported_reason == "pattern_unreadable"
    good = typed(ctx, 2, brand="Combiflam", pattern="1-0-0", duration="5")
    session, turn = start(chat_session(ctx, [bad, good]), ctx)
    assert turn.say[-1].text == "When do you take Dolo 650?"
    assert labels(turn) == [*TIMING_LABELS, "Remove this medicine"]
    assert "Keep without reminders" not in labels(turn)
    assert not any(SHORTHAND.search(label) for label in labels(turn))

    removed, turn = apply_input(session, Input(type="choice", value="remove", source="tap"), ctx)
    assert removed.medicines[0].status == "removed" and turn.status == "summary"

    kept, turn = apply_input(session, Input(type="choice", value="pattern:0-0-1", source="tap"), ctx)
    assert turn.status == "summary" and kept.medicines[0].unsupported_reason is None
    assert finalise_rows(kept, ctx)[0]["pattern_code"] == "0-0-1"


# -- through the API: the chips, the call, and the guard ------------------------------------------------------------


def test_a_typed_line_with_no_timing_asks_with_plain_chips_and_then_places_the_call(rx_open):
    client = open_chat_client(rx_open)
    res = type_in(client, "Dolo 650 5 days")
    assert res.status_code == 200, res.text
    chat = res.json()
    assert chat["stage"] == "doubts" and chat["call"] is None
    assert [r["label"] for r in chat["quick_replies"]] == TIMING_LABELS
    assert [r["id"] for r in chat["quick_replies"]] == TIMING_IDS
    assert not any(SHORTHAND.search(m["text"]) for m in chat["messages"][1:])
    assert chat["messages"][-1]["text"] == "When do you take Dolo 650?"

    chat = tap(client, chat, "pattern:1-0-1")
    assert chat["stage"] == "calling" and chat["call"]["placed"] is True
    walk_call(client, chat)
    (med,) = rows(client, "SELECT pattern_code, duration_days FROM medicines WHERE active = 1")
    assert (med["pattern_code"], med["duration_days"]) == ("1-0-1", 5)


def test_the_call_is_not_placed_for_a_plan_that_cannot_be_saved_and_the_question_comes_back(rx_open, caplog):
    client = open_chat_client(rx_open, consent=False)  # no call yet: the summary is reached and waits
    chat = type_in(client, "Dolo 650 1-0-1 5 days").json()
    assert chat["stage"] == "ready"
    rx_id = chat["prescription_id"]
    conn = connect(client.app.state.settings.db_path)
    try:
        session = store.load_session(conn, rx_id)
        session.medicines[0].fields["duration_days"] = FieldState(value=None, confidence=None, source="extracted")
        assert store.save_session(conn, rx_id, session, session.version, NOW.isoformat())
    finally:
        conn.close()
    assert client.put("/api/patient", json={**RX_PROFILE, "consent_calls": True}).status_code == 200

    with caplog.at_level(logging.WARNING, logger="nadi"):
        res = client.post(f"/api/chat/{rx_id}/call")
    assert res.status_code == 200, res.text
    chat = res.json()
    assert chat["call"] == {"placed": False, "call_id": None, "reason": "incomplete"}
    assert chat["stage"] == "doubts"
    assert chat["messages"][-1]["text"] == "How many days should you take Dolo 650?"
    assert [r["label"] for r in chat["quick_replies"]] == ["5 days", "1 week", "1 month", "Until the doctor says stop"]
    assert rows(client, "SELECT COUNT(*) AS n FROM calls")[0]["n"] == 0  # nobody was called
    assert "Dolo 650 has no duration" in " ".join(r.getMessage() for r in caplog.records)

    chat = tap(client, chat, "duration:7")
    assert chat["stage"] == "calling" and chat["call"]["placed"] is True


def test_a_failed_save_at_the_final_yes_logs_why(rx_open, caplog):
    client = open_chat_client(rx_open)
    chat = type_in(client, "Dolo 650 1-0-1 5 days").json()
    rx_id = chat["prescription_id"]
    conn = connect(client.app.state.settings.db_path)
    try:  # the plan changes after the call began: the Yes can no longer be saved
        session = store.load_session(conn, rx_id)
        session.medicines[0].fields["duration_days"] = FieldState(value=None, confidence=None, source="extracted")
        assert store.save_session(conn, rx_id, session, session.version, NOW.isoformat())
    finally:
        conn.close()
    call_id = chat["call"]["call_id"]
    turn = client.post(f"/api/calls/{call_id}/answer").json()
    with caplog.at_level(logging.WARNING, logger="nadi"):
        for option in ("yes", "time:08:00", "time:13:30", "time:20:30", "time:22:00", "yes"):
            res = reply(client, call_id, option, turn["version"])
            assert res.status_code == 200, res.text
            turn = res.json()
    messages = [r.getMessage() for r in caplog.records]
    assert any("could not save the schedule: FinaliseError: Dolo 650 has no duration" in m for m in messages), messages
    assert not any("Test Patient" in m for m in messages)  # a brand is fine in the log; the patient's name is not


# -- the 409 on typed medicines ----------------------------------------------------------------------------------------


def test_typing_before_a_profile_is_saved_is_a_409_that_says_so(client):
    res = type_in(client, "Dolo 650 1-0-1 after food 5 days")
    assert res.status_code == 409
    assert res.json()["detail"] == "Save the patient profile first"



@pytest.mark.parametrize(
    "words,code",
    [("morning and night", "1-0-1"), ("night", "0-0-1"), ("afternoon", "0-1-0"), ("morning", "1-0-0"), ("only when needed", "SOS")],
)
def test_the_words_for_a_chip_choose_that_chip(rx_open, words, code):
    client = open_chat_client(rx_open, consent=False)
    chat = type_in(client, "Dolo 650 5 days").json()
    res = client.post(
        f"/api/chat/{chat['prescription_id']}/answer", json={"type": "text", "value": words, "expected_version": chat["version"]}
    )
    assert res.status_code == 200, res.text
    assert res.json()["stage"] == "ready", words  # the answer was taken: nothing is left to ask
    session = next(iter(rows(client, "SELECT session_json FROM prescriptions")))
    assert f'"value":"{code}"' in session["session_json"].replace(" ", ""), words
