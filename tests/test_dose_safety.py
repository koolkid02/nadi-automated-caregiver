"""Warning words and "stop calling me" on a dose call (plan 03-02, D-04, D-05, D-P2, D-P3, SAFE-01, CALL-11).

Fake STT scripts what the patient says; no model is called. Alerts are asserted by kind only (other plans add other
kinds), slot statuses on the dose_slots row, and the spoken words are scanned for in every table that could keep them.
"""

import dataclasses
import json

import pytest

from app.calls.dose import find_warning, wants_stop
from app.refdata.loader import get_reference_data, phrase
from app.rx.readback import fill
from tests.test_dose_conversation import ring_dinner
from tests.test_dose_flow import agree_setup, dose_reply, next_slot, reach_meds, rows, said
from tests.test_dose_voice import CountingLLM, ring, turns_of, voice
from tests.test_setup_flow import open_chat_client
from tests.test_setup_voice import ScriptedSTT, use_stt

REF = get_reference_data("data")

WARNING_PHRASES = {
    "breathing": [
        "I have breathing trouble", "trouble breathing", "difficulty breathing", "it is hard to breathe", "I can't breathe",
        "I cannot breathe", "short of breath", "I am breathless", "saans phool rahi hai", "saans lene mein dikkat",
        "saans nahi aa rahi", "सांस फूल रही है", "सांस नहीं आ रही", "सांस लेने में दिक्कत",
    ],
    "chest_pain": [
        "chest pain", "my chest hurts", "pain in my chest", "chhati mein dard", "seene mein dard hai", "सीने में दर्द",
        "छाती में दर्द",
    ],
    "swelling": ["there is swelling", "my feet are swollen", "soojan aa gayi", "sujan hai", "सूजन", "पैर सूजा हुआ है"],
    "bleeding": ["bleeding a lot", "I bleed", "blood coming", "khoon aa raha hai", "खून आ रहा है", "khoon"],
    "fainting": [
        "I fainted", "feeling like fainting", "I passed out", "I blacked out", "chakkar aa gaya", "behosh ho gaya",
        "बेहोश हो गया", "चक्कर आ रहा है",
    ],
}
NO_WARNING = [
    "I took my tablet", "haan le li", "", "yes", "abhi nahi", "blood pressure tablet", "I took the blood pressure tablet",
    "ok", "band karo", "thank you",
]


def _cases():
    return [(category, text) for category, texts in WARNING_PHRASES.items() for text in texts]


@pytest.mark.parametrize(("category", "text"), _cases())
def test_find_warning_names_the_category_in_english_hinglish_and_devanagari(category, text):
    assert find_warning(text, REF) == category


@pytest.mark.parametrize("text", NO_WARNING)
def test_find_warning_is_none_for_ordinary_replies(text):
    assert find_warning(text, REF) is None


def test_no_negation_filter_no_chest_pain_still_warns():
    assert find_warning("no chest pain", REF) == "chest_pain"
    assert find_warning("I do not have chest pain", REF) == "chest_pain"


def test_a_taken_phrase_beside_a_warning_word_is_still_a_warning():
    assert find_warning("haan le li, but chest pain", REF) == "chest_pain"


STOP_PHRASES = [phrase_text for lang in ("en", "hi") for phrase_text in REF.intents[lang]["stop_calls"]]


@pytest.mark.parametrize("text", STOP_PHRASES)
def test_wants_stop_for_every_stop_phrase_in_both_languages(text):
    assert wants_stop(text, REF) is True
    assert wants_stop(text + ".", REF) is True
    assert wants_stop("please " + text, REF) is True


@pytest.mark.parametrize(
    "text",
    ["stop", "band", "call me later", "call mat karo, baad mein", "stop calling me later", "not now, stop calling me",
     "", "haan", "mat karo", "stopping"],
)
def test_wants_stop_is_exact_and_a_later_phrase_cancels_it(text):
    assert wants_stop(text, REF) is False


def test_the_stop_list_covers_what_the_plan_names():
    for needed in ("stop calling me", "do not call me", "band karo", "call mat karo", "बंद करो"):
        assert needed in STOP_PHRASES or needed.replace("do not", "don't") in STOP_PHRASES


# -- on the call --------------------------------------------------------------------------------------------------------


def alerts(client, kind):
    return rows(client, f"SELECT id, kind, message FROM alerts WHERE kind = '{kind}' ORDER BY id")


def stop_flag(client):
    found = rows(client, "SELECT value FROM app_state WHERE key = 'calls_stopped'")
    return json.loads(found[0]["value"]) if found else None


def every_stored_word(client):
    """Every string the database keeps about calls, alerts and turns, lower-cased, to scan for the patient's words.

    Phase 5 deliberately keeps a quote of what the patient said in alerts.quote* (for the caregiver) and in call_events /
    activity_events; those columns are the only places the words live, so they are left out of this scan.
    """
    parts = []
    for table in ("call_turns", "alerts", "calls"):
        for row in rows(client, f"SELECT * FROM {table}"):
            parts.extend(str(v).lower() for k, v in row.items() if v is not None and not k.startswith("quote"))
    return " | ".join(parts)


WARNING_MESSAGE = fill(phrase(REF, "en", "alert_warning"), patient="Test Patient")
STOP_MESSAGE = fill(phrase(REF, "en", "alert_stop_calls"), patient="Test Patient")


def test_a_warning_ends_the_call_says_108_and_alerts_the_caregiver(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("mujhe seene mein dard hai"))
    call_id, turn = ring(client)
    queue = client.app.state.bus.subscribe()

    done = voice(client, call_id, turn["version"]).json()
    assert done["ended"] is True and done["voice"] == "ok"
    assert [s["phrase_id"] for s in done["say"]] == ["emergency_alerting"]
    assert said(done) == "I'm alerting Care right now. Please stay where you are. If it feels serious, please call 108."
    assert rows(client, f"SELECT outcome FROM calls WHERE id = {call_id}")[0]["outcome"] == "warning"
    found = alerts(client, "warning")
    assert len(found) == 1 and found[0]["message"] == WARNING_MESSAGE
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "waiting"  # not taken: the one re-call follows
    patient_row = [t for t in turns_of(client, call_id) if t["speaker"] == "patient"][-1]
    assert (patient_row["intent"], patient_row["intent_source"], patient_row["text"]) == ("warning", "stt", None)
    types = []
    while not queue.empty():
        types.append(queue.get_nowait()["type"])
    assert types == ["call.ended", "alert.created", "emergency.started", "caregiver.ringing", "emergency.changed", "dose.changed"]
    for spoken in ("seene mein dard", "dard"):
        assert spoken not in every_stored_word(client)


def test_a_warning_on_the_re_call_leaves_the_slot_missed(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("chest pain", "chest pain"))
    call_id, turn = ring(client)
    assert voice(client, call_id, turn["version"]).json()["ended"] is True

    recall = next_slot(client)
    assert recall["rang"] is True and recall["jumped_to"]["label"] == "Re-call"
    retry = reach_meds(client, recall["call_id"])
    assert voice(client, recall["call_id"], retry["version"]).json()["ended"] is True
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "missed"
    assert len(alerts(client, "warning")) == 2


def test_a_taken_phrase_with_a_warning_word_raises_the_alert_and_records_the_dose(rx_open):
    # fix(quick-confident): both apply. This was "is_never_taken" before: a confident taken beside a warning word now
    # records the dose too, and the 108 line and the caregiver alert are exactly as for a warning alone.
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("haan le li, but chest pain"))
    call_id, turn = ring(client)
    done = voice(client, call_id, turn["version"]).json()
    assert done["ended"] is True and [s["phrase_id"] for s in done["say"]] == ["emergency_alerting"]
    assert rows(client, f"SELECT outcome FROM calls WHERE id = {call_id}")[0]["outcome"] == "taken"
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "taken"
    found = alerts(client, "warning")
    assert len(found) == 1 and found[0]["message"] == WARNING_MESSAGE


def test_i_took_it_but_i_feel_dizzy_records_the_dose_and_alerts_the_caregiver(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("I took it but I feel dizzy"))
    call_id, turn = ring(client)
    done = voice(client, call_id, turn["version"]).json()
    assert done["ended"] is True and [s["phrase_id"] for s in done["say"]] == ["emergency_alerting"]
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "taken"
    assert len(alerts(client, "warning")) == 1
    patient_row = [t for t in turns_of(client, call_id) if t["speaker"] == "patient"][-1]
    assert (patient_row["intent"], patient_row["text"]) == ("warning", None)  # the words are never stored


def test_a_warning_at_the_meal_question_never_records_a_dose(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("I ate but I feel dizzy"))
    call_id, turn = ring_dinner(client)
    done = voice(client, call_id, turn["version"]).json()
    assert [s["phrase_id"] for s in done["say"]] == ["emergency_alerting"]
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] != "taken"
    assert len(alerts(client, "warning")) == 1


def test_a_not_taken_phrase_with_a_warning_word_is_not_taken(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("I did not take them, I have chest pain"))
    call_id, turn = ring(client)
    done = voice(client, call_id, turn["version"]).json()
    assert [s["phrase_id"] for s in done["say"]] == ["emergency_alerting"]
    assert rows(client, f"SELECT outcome FROM calls WHERE id = {call_id}")[0]["outcome"] == "warning"
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "waiting"
    assert len(alerts(client, "warning")) == 1


def test_no_chest_pain_still_warns_on_the_call(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("no chest pain"))
    call_id, turn = ring(client)
    done = voice(client, call_id, turn["version"]).json()
    assert [s["phrase_id"] for s in done["say"]] == ["emergency_alerting"] and len(alerts(client, "warning")) == 1


def test_band_karo_stops_all_calls_and_tells_the_caregiver(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("band karo"))
    call_id, turn = ring(client)

    done = voice(client, call_id, turn["version"]).json()
    assert done["ended"] is True and done["heard"] == "band karo"
    assert [s["phrase_id"] for s in done["say"]] == ["setup_refused"]
    assert said(done) == "Okay, I won't call you. I'll let your family know. Goodbye."
    assert rows(client, f"SELECT outcome FROM calls WHERE id = {call_id}")[0]["outcome"] == "stopped"
    assert stop_flag(client)["reason"] == "patient_stop"
    found = alerts(client, "stop_calls")
    assert len(found) == 1 and found[0]["message"] == STOP_MESSAGE
    assert alerts(client, "warning") == []
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "stopped"
    patient_row = [t for t in turns_of(client, call_id) if t["speaker"] == "patient"][-1]
    assert (patient_row["intent"], patient_row["intent_source"], patient_row["text"]) == ("stop", "stt", None)
    assert "band karo" not in every_stored_word(client)

    assert next_slot(client)["rang"] is False  # nothing rings after a stop
    assert dose_reply(client, call_id, "taken", done["version"]).status_code == 409


def test_only_the_demo_reset_resumes_calls_after_a_stop(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("stop calling me"))
    call_id, turn = ring(client)
    voice(client, call_id, turn["version"])
    assert stop_flag(client) is not None
    assert next_slot(client)["rang"] is False
    assert client.post("/api/demo/reset").status_code == 200
    assert stop_flag(client) is None


def test_a_warning_and_a_stop_in_one_reply_have_one_outcome_and_both_alerts(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("seene mein dard hai, band karo"))
    call_id, turn = ring(client)
    queue = client.app.state.bus.subscribe()

    done = voice(client, call_id, turn["version"]).json()
    assert done["ended"] is True
    assert [s["phrase_id"] for s in done["say"]] == ["emergency_alerting", "setup_refused"]
    assert rows(client, f"SELECT outcome FROM calls WHERE id = {call_id}")[0]["outcome"] == "stopped"
    assert len(alerts(client, "warning")) == 1 and len(alerts(client, "stop_calls")) == 1
    assert stop_flag(client)["reason"] == "patient_stop"
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "stopped"
    patient_row = [t for t in turns_of(client, call_id) if t["speaker"] == "patient"][-1]
    assert patient_row["intent"] == "stop" and patient_row["text"] is None
    assert [t["phrase_id"] for t in turns_of(client, call_id) if t["speaker"] == "nadi"][-2:] == ["emergency_alerting", "setup_refused"]
    types = []
    while not queue.empty():
        types.append(queue.get_nowait()["type"])
    assert types == ["call.ended", "alert.created", "emergency.started", "caregiver.ringing", "emergency.changed", "alert.created", "dose.changed"]
    stored = every_stored_word(client)
    assert "seene mein dard" not in stored and "band karo" not in stored


def test_stop_with_a_later_phrase_is_not_yet_and_calls_continue(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("call mat karo, baad mein"))
    call_id, turn = ring(client)
    done = voice(client, call_id, turn["version"]).json()
    assert [s["phrase_id"] for s in done["say"]] == ["dose_not_yet"]
    assert rows(client, f"SELECT outcome FROM calls WHERE id = {call_id}")[0]["outcome"] == "not_yet"
    assert stop_flag(client) is None and alerts(client, "stop_calls") == []
    assert next_slot(client)["rang"] is True  # the one re-call still rings


def test_taps_carry_no_words_and_need_no_safety_check(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring(client)
    assert dose_reply(client, call_id, "taken", turn["version"]).status_code == 200
    assert alerts(client, "warning") == [] and alerts(client, "stop_calls") == []


@pytest.mark.parametrize("spoken", ["chest pain", "band karo", "haan", "seene mein dard hai, band karo"])
def test_no_llm_is_asked_about_a_warning_or_a_stop(rx_open, spoken):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT(spoken))
    llm = CountingLLM()
    client.app.state.providers = dataclasses.replace(client.app.state.providers, llm=llm)
    call_id, turn = ring(client)
    assert voice(client, call_id, turn["version"]).status_code == 200
    assert llm.calls == 0


def test_the_phrase_files_still_hold_the_safety_lines():
    assert phrase(REF, "en", "call_warning").endswith("call 108.")
    assert phrase(REF, "hi", "call_warning") and phrase(REF, "hi", "alert_warning")
    assert agree_setup and WARNING_MESSAGE and STOP_MESSAGE


HEART_URGENT = [
    "my heart is aching", "my heart is paining", "heart pain", "dil mein dard", "dil ghabra raha hai", "छाती में दर्द",
    "सीने में दर्द", "दिल में दर्द", "दिल घबरा रहा है", "I am short of breath", "saans lene mein takleef", "I fell down",
    "main gir gaya", "मैं गिर गई", "I fainted", "बेहोश हो गया",
]
NOT_URGENT = ["knee pain", "my head aches", "ghutne mein dard", "सिर में दर्द", "dabba gir gaya", "डब्बा गिर गया टूट गया", "back pain"]


@pytest.mark.parametrize("text", HEART_URGENT)
def test_heart_breath_fall_phrases_are_urgent(text):
    assert find_warning(text, REF) is not None


@pytest.mark.parametrize("text", NOT_URGENT)
def test_generic_aches_and_a_dropped_box_are_not_urgent(text):
    assert find_warning(text, REF) is None
