"""The welcome call after her OK: a short spoken check-in (SIMULATED), then a warm goodbye."""

import copy
import sqlite3

import pytest

from app.refdata.loader import get_reference_data
from tests.test_setup_profile import PROFILE

pytestmark = pytest.mark.checkins  # the check-in system (and so the welcome check-in) is on


def rows(client, sql):
    conn = sqlite3.connect(client.app.state.settings.db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def profile(lang="en", **consent):
    body = copy.deepcopy(PROFILE)
    body["patient"]["language"] = lang
    body["consent"] = {"calls": False, "caregiver_view": True, **consent}
    return body


def start(client, lang="en"):
    assert client.put("/api/setup/profile", json=profile(lang)).status_code == 200
    call_id = client.post("/api/setup/welcome-call").json()["call_id"]
    assert client.post(f"/api/calls/{call_id}/answer").status_code == 200
    first = client.post(f"/api/calls/{call_id}/reply", json={"type": "choice", "value": "OK"}).json()
    return call_id, first


def talk(client, call_id, text):
    res = client.post(f"/api/calls/{call_id}/talk", json={"text": text})
    assert res.status_code == 200, res.text
    return res.json()


def said(turn):
    return " ".join(line["text"] for line in turn["say"])


def test_the_welcome_line_is_the_warm_automated_one():
    ref = get_reference_data("data")
    assert ref.phrases["en"]["test_call"] == "Hi, I am Nadi. I am an automated call, and I am here to take care of you."
    assert "ऑटोमैटिक" in ref.phrases["hi"]["test_call"] and "Nadi" in ref.phrases["hi"]["test_call"]


def test_voice_preview_still_returns_the_welcome_line(client):
    body = client.get("/api/setup/voice-preview?lang=en").json()
    assert body["text"].startswith("Hi, I am Nadi.")


def test_her_ok_records_consent_and_the_call_stays_open_with_the_first_question(client):
    call_id, first = start(client)
    assert first["ended"] is False and first["state"] == "active"
    assert first["say"][0]["text"] == "How are you feeling right now?"
    assert client.get("/api/setup/profile").json()["consent"]["calls"] is True
    assert client.get("/api/phone/state").json()["call"]["turn"]["say"][0]["text"] == "How are you feeling right now?"


def test_a_good_answer_is_reflected_back_then_says_what_happens_next_then_asks_about_family(client):
    call_id, _ = start(client)
    turn = talk(client, call_id, "I am feeling good")
    text = said(turn).lower()
    assert "glad" in text or "lovely" in text
    assert "walk" not in text and "water" not in text and "i heard you" not in text
    assert "family" in text and turn["ended"] is False


def test_the_full_check_in_passes_the_family_message_on_and_closes_with_control_and_a_promise(client):
    call_id, _ = start(client)
    talk(client, call_id, "I am fine")  # feeling -> reflect-back -> what happens next -> family question
    asked = talk(client, call_id, "yes")
    assert "tell me" in said(asked).lower() or "listening" in said(asked).lower()
    last = talk(client, call_id, "please send some tea powder")
    assert last["ended"] is True
    text = said(last)
    assert "family" in text.lower() and "stop any time" in text.lower() or "say stop" in text.lower()
    assert "talk to you soon" in text
    assert rows(client, "SELECT 1 FROM alerts WHERE type = 'family_message'")
    call = rows(client, "SELECT state, outcome FROM calls WHERE id = %d" % call_id)[0]
    assert (call["state"], call["outcome"]) == ("ended", "replied")


def test_no_to_the_family_offer_ends_with_the_control_line_and_the_promise(client):
    call_id, _ = start(client)
    talk(client, call_id, "I am fine")
    last = talk(client, call_id, "no")
    assert last["ended"] is True
    assert "any time" in said(last) or "whenever you like" in said(last)
    assert said(last).rstrip().endswith("soon.")


def test_a_tired_answer_is_reflected_back_with_care(client):
    call_id, _ = start(client)
    turn = talk(client, call_id, "I am very tired today")
    text = said(turn).lower()
    assert "sorry" in text and ("rest" in text or "family" in text)
    assert "i heard you" not in text


def test_a_symptom_in_the_welcome_call_keeps_the_existing_symptom_flow(client):
    call_id, _ = start(client)
    turn = talk(client, call_id, "my knee hurts")
    assert rows(client, "SELECT 1 FROM alerts WHERE type = 'family_message'")
    assert "doctor" in said(turn).lower() or "hospital" in said(turn).lower()


def test_what_happens_next_without_a_saved_schedule_is_honest(client):
    call_id, _ = start(client)
    turn = talk(client, call_id, "I am fine")
    assert "Your family is still setting up your medicines. I will call" in said(turn)


def test_what_happens_next_with_a_saved_schedule_names_the_count_and_the_meal_times(client):
    from app.calls import talk as talk_mod

    ref = get_reference_data("data")
    conn = sqlite3.connect(client.app.state.settings.db_path)
    conn.row_factory = sqlite3.Row
    assert client.put("/api/setup/profile", json=profile()).status_code == 200
    patient = {"breakfast": "08:00", "lunch": "13:30", "dinner": "20:00", "bedtime": "22:00"}
    import app.rx.store as store

    original = store.active_medicines
    store.active_medicines = lambda c, pid: [
        {"is_sos": 0, "unsupported_reason": None, "slots_json": '[["breakfast", 1], ["dinner", 1]]'},
        {"is_sos": 0, "unsupported_reason": None, "slots_json": '[["breakfast", 1]]'},
        {"is_sos": 1, "unsupported_reason": None, "slots_json": "[]"},
    ]
    try:
        line = talk_mod.schedule_summary(conn, patient, [], ref, "en")
        hi = talk_mod.schedule_summary(conn, patient, [], ref, "hi")
    finally:
        store.active_medicines = original
        conn.close()
    assert line.text == "You have 2 medicines. I will call you around 8:00 and 20:00 to remind you."
    assert "2" in hi.text and "8:00" in hi.text and "20:00" in hi.text


def test_the_control_close_and_summary_lines_exist_in_en_and_hi_with_variants():
    ref = get_reference_data("data")
    for lang in ("en", "hi"):
        table = ref.phrases[lang]
        for base in ("w_next", "w_next_none", "w_control", "w_bye"):
            assert base in table and f"{base}_2" in table
        assert "{n}" in table["w_next"] and "{times}" in table["w_next"]
        assert "{n}" in table["w_next_2"] and "{times}" in table["w_next_2"]
    assert "stop any time" in ref.phrases["en"]["w_control"] and "talk to you soon" in ref.phrases["en"]["w_bye"]


def test_never_more_than_ten_patient_turns_and_no_line_twice_in_a_row(client):
    call_id, _ = start(client)
    for _ in range(30):
        turn = talk(client, call_id, "hmm")  # nothing the call can read: one soft re-ask, then it moves on
        if turn["ended"]:
            break
    assert turn["ended"] is True
    turns = rows(client, "SELECT speaker, phrase_id, text FROM call_turns ORDER BY seq")
    assert sum(1 for t in turns if t["speaker"] == "patient") <= 10
    nadi = [t["text"] for t in turns if t["speaker"] == "nadi"]
    assert all(a != b for a, b in zip(nadi, nadi[1:]))
    assert any(t["phrase_id"] and t["phrase_id"].startswith("w_reask") for t in turns)


def test_variants_rotate_for_the_same_line(client):
    call_id, _ = start(client)
    talk(client, call_id, "hmm")
    talk(client, call_id, "hmm")
    ids = [t["phrase_id"] for t in rows(client, "SELECT phrase_id FROM call_turns WHERE speaker = 'nadi' ORDER BY seq")]
    assert [i for i in ids if i and i.startswith("w_reask")] == ["w_reask"]  # once per question, then it moves on


def test_the_feeling_question_already_asked_today_is_skipped(client):
    assert client.put("/api/setup/profile", json=profile()).status_code == 200
    call_id = client.post("/api/setup/welcome-call").json()["call_id"]
    client.post(f"/api/calls/{call_id}/answer")
    conn = sqlite3.connect(client.app.state.settings.db_path)
    day = client.app.state.clock.now().astimezone(__import__("app.clock", fromlist=["IST"]).IST).date().isoformat()
    conn.execute("INSERT INTO checkin_asked (day, kind, call_id, asked_at) VALUES (?, 'feeling', 0, 'x')", (day,))
    conn.commit()
    conn.close()
    first = client.post(f"/api/calls/{call_id}/reply", json={"type": "choice", "value": "OK"}).json()
    text = said(first).lower()
    assert "how are you feeling" not in text and "walk" not in text and "water" not in text
    assert "family" in text


def test_urgent_words_inside_the_welcome_call_run_the_emergency_redirect(client):
    call_id, _ = start(client)
    turn = talk(client, call_id, "I have chest pain")
    assert turn["ended"] is True and "108" in said(turn)
    assert rows(client, "SELECT 1 FROM alerts WHERE kind = 'warning'")
    assert rows(client, "SELECT 1 FROM emergency_events")


def test_stop_words_end_the_call(client):
    call_id, _ = start(client)
    turn = talk(client, call_id, "stop calling me")
    assert turn["ended"] is True
    assert rows(client, "SELECT outcome FROM calls WHERE id = %d" % call_id)[0]["outcome"] == "stopped"


def test_every_spoken_line_is_logged_and_the_hindi_call_speaks_hindi(client):
    call_id, first = start(client, "hi")
    assert first["say"][0]["lang"] == "hi" and "कैसा महसूस" in first["say"][0]["text"]
    turn = talk(client, call_id, "main theek hoon")
    logged = rows(client, "SELECT phrase_id FROM call_turns WHERE speaker = 'nadi'")
    assert len(logged) >= 3
    assert "परिवार" in said(turn)
    last = talk(client, call_id, "नहीं")
    assert last["ended"] is True and "जल्दी" in said(last) and "रुकिए" in said(last)


def test_a_non_welcome_test_call_still_ends_on_ok(client):
    from tests.test_calls_api import ring

    call_id = ring(client)
    client.post(f"/api/calls/{call_id}/answer")
    assert client.post(f"/api/calls/{call_id}/reply", json={"type": "choice", "value": "OK"}).json()["ended"] is True


def test_an_unclear_welcome_answer_is_reasked_softly_and_nobody_is_alerted(client):
    call_id, _ = start(client)
    turn = talk(client, call_id, "blah blah")
    assert "family" not in said(turn).lower() and "Sorry" in said(turn)
    assert not rows(client, "SELECT 1 FROM alerts")
