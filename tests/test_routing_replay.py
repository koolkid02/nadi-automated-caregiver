"""Replays of real utterances from the user's trace logs: each sentence is routed the way the patient meant it."""

from pathlib import Path

import pytest

from app.ask import ask as ask_nadi
from app.calls import checkins, dose, talk
from app.calls import events as call_events
from app.db.connection import connect
from app.refdata.loader import get_reference_data
from tests.test_dose_flow import agree_setup, next_slot, reach_meds, rows
from tests.test_dose_flow import said as turn_said
from tests.test_dose_voice import voice
from tests.test_setup_flow import open_chat_client
from tests.test_setup_voice import ScriptedSTT, use_stt
from tests.test_memory import REF as _REF  # noqa: F401  (same reference data)
from tests.test_memory import NOW, PATIENT

REF = get_reference_data(Path("data"))

WELL = "I have taken them but I'm not feeling really well. I'm having some diarrhea"
NOT_TAKEN_SICK = "I didn't take it, I'm feeling a lot of headache"
NO_HEAD = "No, my head is aching"


def test_a_not_that_belongs_to_wellbeing_is_not_a_refusal():
    assert dose.dose_meaning(WELL, REF) == "taken"
    for sentence in ("yes I took them, I am not feeling well", "le li, theek nahi lag raha", "haan le li, अच्छा नहीं लग रहा"):
        assert dose.dose_meaning(sentence, REF) == "taken", sentence


@pytest.mark.parametrize("sentence", ["I have not taken it", "I have not taken it, not feeling well", "nahi li abhi, theek nahi lag raha", NOT_TAKEN_SICK])
def test_real_vetoes_still_win(sentence):
    assert dose.dose_meaning(sentence, REF) == "not_yet"


def test_a_meal_with_no_medicine_word_is_not_a_taken_dose():
    assert dose.dose_meaning("Hi, I did have my breakfast.", REF) == "unclear"
    assert dose.dose_meaning("I took it after breakfast", REF) == "taken"
    assert dose.dose_meaning("yes I had my tablets after breakfast", REF) == "taken"


def test_the_other_logged_sentences_route_as_meant():
    assert dose.dose_meaning("Yes, I took it. I am feeling very tired though.", REF) == "taken"
    assert checkins._category(None, "Yes, I took it. I am feeling very tired though.", REF, None) == "tired"
    assert dose.meal_meaning("I did not have my dinner.", REF) == "not_eaten"
    assert talk._escalation("um No, just let my son know.") == "no"
    assert talk._escalation("uh No, I am feeling very sick right now.") == "no"


@pytest.mark.parametrize("sentence", ["that was the last medicine that I have", "this is my last tablet", "aakhri goli hai", "ये आखिरी दवा है"])
def test_the_last_medicine_is_a_refill_request(sentence):
    assert "order_request" in call_events.matched(sentence, REF)


def test_a_dose_taken_with_a_not_feeling_well_is_recorded_and_the_caregiver_is_told(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT(WELL))
    agree_setup(client)
    call_id = next_slot(client)["call_id"]
    turn = reach_meds(client, call_id)
    done = voice(client, call_id, turn["version"]).json()
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "taken"
    assert "Have you taken your medicines" not in turn_said(done)
    assert rows(client, "SELECT 1 FROM alerts WHERE type = 'family_message'")


@pytest.mark.parametrize("sentence", [NOT_TAKEN_SICK, NO_HEAD])
def test_not_yet_with_a_symptom_is_remembered_and_never_asked_again(rx_open, sentence):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT(sentence))
    agree_setup(client)
    call_id = next_slot(client)["call_id"]
    turn = reach_meds(client, call_id)
    asked = voice(client, call_id, turn["version"]).json()
    assert [o["id"] for o in asked["options"]] == ["esc_doctor", "esc_hospital", "esc_no"]
    done = client.post(f"/api/calls/{call_id}/dose-reply", json={"option_id": "esc_no", "expected_version": asked["version"]}).json()
    text = turn_said(done)
    assert done["ended"] is True and "Have you taken" not in text
    assert "I have told your caregiver about your headache" in text
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "waiting"  # a normal not yet: the one re-call is scheduled
    assert rows(client, "SELECT outcome FROM calls WHERE id = %d" % call_id)[0]["outcome"] == "not_yet"


def ask(client, text, lang="en", name="Yash"):
    conn = connect(client.app.state.settings.db_path)
    patient = {**PATIENT, "language": lang, "name": name}
    return ask_nadi(conn, patient, text, now=NOW, ref=REF).text


@pytest.mark.parametrize("text,lang,expected", [
    ("How old are you?", "en", "I do not have an age"),
    ("what is your name", "en", "Nadi"),
    ("who are you", "en", "automated assistant"),
    ("are you a robot", "en", "automated assistant"),
    ("are you a real person", "en", "automated assistant"),
    ("my name is Yash", "en", "meet you, Yash."),
    ("my name is Rohit", "en", "Nice to meet you."),
    ("aapki umar kya hai", "hi", "उम्र नहीं"),
    ("मेरा नाम यश है", "hi", "आपसे मिलकर"),
])
def test_identity_small_talk_is_answered_honestly(client, text, lang, expected):
    answer = ask(client, text, lang)
    assert expected in answer
    assert "human" not in answer.lower().replace("not a human", "")


def test_identity_small_talk_never_alerts_or_relays(client):
    for text in ("How old are you?", "who are you", "what is your name", "my name is Yash"):
        ask(client, text)
    assert not rows_of(client, "SELECT 1 FROM alerts") and not rows_of(client, "SELECT 1 FROM family_questions")


def rows_of(client, sql):
    conn = connect(client.app.state.settings.db_path)
    return conn.execute(sql).fetchall()


def test_prescriptions_are_over_and_what_did_you_eat_route_sensibly():
    from app.ask import router
    from app.calls import events
    from app.config import Settings
    from app.refdata.loader import get_reference_data

    ref = get_reference_data(Settings().nadi_data_dir)
    assert "order_request" in events.matched("My prescriptions are over", ref)
    assert router.route("What did you eat?", ref).intent == "small_talk.eat"


def test_order_requests_in_many_wordings_and_the_near_misses():
    from app.calls import events
    from app.config import Settings
    from app.refdata.loader import get_reference_data

    ref = get_reference_data(Settings().nadi_data_dir)
    for said in ("can you reorder my medicines", "order my tablets", "I need more medicines", "refill my prescription",
                 "can you place an order for my medicines", "दवाइयां दोबारा मंगा दो", "dawai mangwa do"):
        assert "order_request" in events.matched(said, ref), said
    for said in ("tell me more about my medicines", "I do not need more medicines", "don't order my medicines",
                 "I have more medicines left", "which medicines do I take"):
        assert "order_request" not in events.matched(said, ref), said
