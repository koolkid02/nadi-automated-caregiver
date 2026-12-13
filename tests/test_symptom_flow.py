"""A symptom on any call is acknowledged, the caregiver is really told, and the dose question is NOT asked next."""

import copy
import sqlite3

import pytest

from tests.test_dose_flow import agree_setup, next_slot, reach_meds, rows, said
from tests.test_dose_voice import turns_of, voice
from tests.test_setup_flow import open_chat_client
from tests.test_setup_voice import ScriptedSTT, use_stt

EN = "my head is aching and my hands are shivering"
HI = "मेरे सिर में दर्द है और हाथ काँप रहे हैं"
LINE = {"en": "I am sorry you feel that way. I am letting your caregiver know right now.", "hi": "मुझे दुख है कि आप ऐसा महसूस कर रहे हैं। मैं अभी आपके देखभाल करने वाले को बता रही हूँ।"}


def alerts(client):
    return rows(client, "SELECT type, severity, body, quote FROM alerts WHERE type = 'family_message'")


@pytest.mark.parametrize("sentence,lang", [(EN, "en"), (HI, "hi")])
def test_a_symptom_on_the_dose_call_alerts_the_caregiver_and_does_not_ask_the_dose_again(rx_open, sentence, lang):
    client = open_chat_client(rx_open)
    stt = use_stt(client, ScriptedSTT(sentence))
    agree_setup(client)
    if lang == "hi":
        client.put("/api/patient", json={**client.get("/api/patient").json()["patient"], "language": "hi"})
    rang = next_slot(client)
    call_id = rang["call_id"]
    turn = reach_meds(client, call_id)
    res = voice(client, call_id, turn["version"])
    assert res.status_code == 200, res.text
    body = res.json()
    texts = [line["text"] for line in body["say"]]
    assert texts[0] == LINE[body["say"][0]["lang"]]
    assert body["ended"] is False
    assert [o["id"] for o in body["options"]] == ["esc_doctor", "esc_hospital", "esc_no"]
    assert not any("taken" in t.lower() and "medicines" in t.lower() for t in texts)  # the dose question is not asked next
    found = alerts(client)
    assert found and found[0]["severity"] == "warning" and "headache" in found[0]["body"] and "shivering" in found[0]["body"]
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] != "taken"


def test_saying_no_to_the_escalation_returns_gently_to_the_dose_question(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT(EN))
    agree_setup(client)
    call_id = next_slot(client)["call_id"]
    turn = reach_meds(client, call_id)
    asked = voice(client, call_id, turn["version"]).json()
    back = client.post(f"/api/calls/{call_id}/dose-reply", json={"option_id": "esc_no", "expected_version": asked["version"]}).json()
    assert back["ended"] is False
    assert "Your caregiver knows" in said(back) and "taken" in said(back).lower()
    assert [o["id"] for o in back["options"]] == ["taken", "not_yet"]


def test_a_dose_taken_in_the_same_sentence_still_records_the_dose(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("I took it but I feel dizzy"))
    agree_setup(client)
    call_id = next_slot(client)["call_id"]
    turn = reach_meds(client, call_id)
    done = voice(client, call_id, turn["version"]).json()
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "taken"
    assert alerts(client) or rows(client, "SELECT 1 FROM alerts WHERE kind = 'warning'")


def test_hospital_on_a_dose_call_says_108_and_starts_the_redirect(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT(EN))
    agree_setup(client)
    call_id = next_slot(client)["call_id"]
    asked = voice(client, call_id, reach_meds(client, call_id)["version"]).json()
    done = client.post(f"/api/calls/{call_id}/dose-reply", json={"option_id": "esc_hospital", "expected_version": asked["version"]}).json()
    assert done["ended"] is True and "108" in said(done)


@pytest.mark.checkins
@pytest.mark.parametrize("sentence", [
    "I have taken my medicines, but I am also feeling a little tired and I had diarrhea.",
    "Yes I took it, thoda tired hoon aur loose motion hua",
])
def test_taken_plus_a_symptom_with_checkins_on_records_the_dose_and_never_asks_it_again(rx_open, sentence):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT(sentence))
    agree_setup(client)
    call_id = next_slot(client)["call_id"]
    turn = reach_meds(client, call_id)
    done = voice(client, call_id, turn["version"]).json()
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "taken"
    assert alerts(client), "the caregiver was not told"
    spoken = " ".join(s["text"] for s in done["say"])
    assert "Have you taken your medicines" not in spoken, spoken


@pytest.mark.checkins
def test_no_then_a_new_symptom_clause_alerts_the_caregiver_instead_of_ending_the_call(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("uh No, I am feeling very sick right now."))
    agree_setup(client)
    call_id = next_slot(client)["call_id"]
    turn = reach_meds(client, call_id)
    done = voice(client, call_id, turn["version"]).json()
    spoken = " ".join(s["text"] for s in done["say"])
    assert alerts(client), "the caregiver was not told"
    assert LINE["en"] in spoken, spoken
    assert "Goodbye" not in spoken


def test_a_no_with_more_words_or_a_just_tell_my_son_is_a_no_to_the_doctor():
    from app.calls import talk

    for said in ("um No, just let my son know.", "No thank you, I am okay", "just tell my family", "नहीं, बेटे को बता दो", "nahi bas beta ko bata do"):
        assert talk._escalation(said) == "no", said
    assert talk._escalation("No, call the doctor") == "doctor"
    assert talk._escalation("no I need the hospital") == "hospital"
    assert talk._escalation("what is the weather") is None
