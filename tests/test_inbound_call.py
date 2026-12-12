"""The patient calls Nadi (SIMULATED): listen first, fixed answers, the caregiver is told, doctor / hospital / no."""

import copy
import sqlite3

from tests.test_setup_profile import PROFILE


def rows(client, sql):
    conn = sqlite3.connect(client.app.state.settings.db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def setup(client, lang="en", calls=True, doctor=True):
    body = copy.deepcopy(PROFILE)
    body["patient"]["language"] = lang
    body["consent"] = {"calls": calls, "caregiver_view": True}
    if not doctor:
        body["health"]["doctor"] = {"name": "", "phone": ""}
    assert client.put("/api/setup/profile", json=body).status_code == 200


def dial(client):
    res = client.post("/api/phone/call-nadi")
    assert res.status_code == 200, res.text
    return res.json()


def talk(client, call_id, **body):
    res = client.post(f"/api/calls/{call_id}/talk", json=body)
    assert res.status_code == 200, res.text
    return res.json()


def said(turn):
    return " ".join(line["text"] for line in turn["say"])


def test_pressing_call_nadi_creates_a_connected_inbound_call(client):
    setup(client)
    placed = dial(client)
    assert placed["placed"] is True and placed["listen_first_ms"] == 2500 and placed["say"] == []
    call = rows(client, "SELECT * FROM calls WHERE id = %d" % placed["call_id"])[0]
    assert (call["kind"], call["direction"], call["state"]) == ("inbound", "inbound", "active")
    state = client.get("/api/phone/state").json()["call"]
    assert state["kind"] == "inbound" and state["turn"]["say"] == []


def test_silence_in_the_listen_first_window_gets_the_fixed_greeting(client):
    setup(client)
    call_id = dial(client)["call_id"]
    turn = talk(client, call_id, silence=True)
    assert said(turn) == "Hello, this is Nadi. How can I help you?" and turn["ended"] is False


def test_speaking_in_the_window_is_answered_without_a_greeting(client):
    setup(client)
    call_id = dial(client)["call_id"]
    turn = talk(client, call_id, text="what is the weather")
    assert "Hello, this is Nadi" not in said(turn)
    assert said(turn) == "I'm not sure about that. I've asked your family."
    assert rows(client, "SELECT 1 FROM alerts WHERE type = 'family_message'")  # unknown goes to the family for real


def test_a_second_call_while_one_is_open_gets_the_busy_line(client):
    setup(client)
    dial(client)
    busy = dial(client)
    assert busy["placed"] is False and busy["reason"] == "busy"
    assert busy["say"][0]["text"] == "I am on another call right now. Please call again in a moment."


def test_calls_off_gets_a_fixed_line_and_no_call(client):
    setup(client, calls=False)
    off = dial(client)
    assert off["placed"] is False and off["reason"] == "off" and "switched off" in off["say"][0]["text"]
    assert rows(client, "SELECT 1 FROM calls") == []


def test_two_silences_end_the_call_politely(client):
    setup(client)
    call_id = dial(client)["call_id"]
    talk(client, call_id, silence=True)
    assert "still here" in said(talk(client, call_id, silence=True))
    assert talk(client, call_id, silence=True)["ended"] is True


def test_an_issue_is_acknowledged_the_caregiver_is_told_and_the_choices_are_offered(client):
    setup(client)
    call_id = dial(client)["call_id"]
    turn = talk(client, call_id, text="I have a headache")
    assert "sorry" in said(turn).lower()
    assert "I am letting your caregiver know right now" in said(turn)
    assert "doctor or the hospital" in said(turn)
    assert [o["id"] for o in turn["options"]] == ["doctor", "hospital", "no"]
    assert turn["ended"] is False
    assert rows(client, "SELECT 1 FROM alerts WHERE type = 'family_message'")
    assert client.get("/api/phone/state").json()["call"]["turn"]["options"]  # a reload keeps the taps


def issue(client, **kw):
    setup(client, **kw)
    call_id = dial(client)["call_id"]
    talk(client, call_id, text="I have a headache")
    return call_id


def test_issue_then_doctor_alerts_the_caregiver_with_the_doctor_and_keeps_the_call_open(client):
    call_id = issue(client)
    turn = talk(client, call_id, option="doctor")
    assert said(turn) == "I am telling your caregiver to contact your doctor." and turn["ended"] is False
    alert = rows(client, "SELECT * FROM alerts WHERE dedup_key LIKE '%doctor:%' OR title LIKE '%doctor%'")[0]
    assert "Dr Iyer" in alert["body"] and alert["type"] == "family_message"


def test_issue_then_doctor_by_voice_words(client):
    call_id = issue(client)
    assert "contact your doctor" in said(talk(client, call_id, text="please call the doctor"))


def test_no_doctor_saved_is_told_to_the_caregiver_not_the_patient(client):
    call_id = issue(client, doctor=False)
    turn = talk(client, call_id, option="doctor")
    assert "no doctor" not in said(turn).lower()
    alert = rows(client, "SELECT body FROM alerts WHERE body LIKE '%asked Nadi to contact the doctor%'")[0]
    assert "No doctor is saved" in alert["body"]


def test_issue_then_hospital_says_108_and_starts_the_emergency_redirect(client):
    call_id = issue(client)
    turn = talk(client, call_id, option="hospital")
    assert "108" in said(turn) and turn["ended"] is True
    assert rows(client, "SELECT 1 FROM emergency_events")
    assert rows(client, "SELECT outcome FROM calls WHERE id = %d" % call_id)[0]["outcome"] == "replied"


def test_issue_then_no_keeps_the_call_open(client):
    call_id = issue(client)
    turn = talk(client, call_id, option="no")
    assert said(turn) == "Okay. Your caregiver knows, and I am here. Tell me if anything changes." and turn["ended"] is False
    assert not rows(client, "SELECT 1 FROM emergency_events")


def test_an_urgent_word_skips_straight_to_the_emergency_redirect(client):
    setup(client)
    call_id = dial(client)["call_id"]
    turn = talk(client, call_id, text="I have chest pain")
    assert turn["ended"] is True and "108" in said(turn) and turn["options"] == []
    assert rows(client, "SELECT 1 FROM emergency_events")
    assert rows(client, "SELECT 1 FROM alerts WHERE kind = 'warning'")


def test_a_goodbye_ends_the_call_and_the_hindi_greeting_is_hindi(client):
    setup(client, lang="hi")
    call_id = dial(client)["call_id"]
    assert "नमस्ते" in said(talk(client, call_id, silence=True))
    assert talk(client, call_id, text="bye")["ended"] is True


def test_the_talk_routes_refuse_a_dose_call(client):
    from tests.test_calls_api import ring

    call_id = ring(client)
    client.post(f"/api/calls/{call_id}/answer")
    assert client.post(f"/api/calls/{call_id}/talk", json={"text": "hello"}).status_code == 409


def test_the_phone_page_has_the_call_nadi_button_labelled_simulated(client):
    js = client.get("/static/js/phone_main.js").text
    assert "ph-dial" in js and "Simulate patient calling Nadi" in js
    assert "Simulated call" in client.get("/static/js/phone_text.js").text
