"""The emergency redirect (SIMULATED): chest pain on a call alerts the caregiver, rings the caregiver's simulated phone,
connects on answer, climbs the contact ladder, checks back on the patient every 5 minutes (3 rounds) and stops on
acknowledgement. Time is the app clock (jump_to + the real tick); no model and no real call is involved."""

import asyncio
import dataclasses
import json
from datetime import timedelta
from pathlib import Path

import pytest

from app.calls.orchestrator import tick
from app.db.connection import connect
from tests.conftest import RX_PROFILE
from tests.test_dose_flow import agree_setup, rows
from tests.test_dose_voice import ring, voice
from tests.test_setup_flow import open_chat_client
from tests.test_setup_voice import ScriptedSTT, use_stt

DATA = Path("data")
EN_LINE = "I'm alerting Care right now. Please stay where you are. If it feels serious, please call 108."


def make_client(rx_open, language="en", view=True):
    client = rx_open(language)
    saved = client.put("/api/patient", json={**RX_PROFILE, "language": language, "consent_calls": True, "consent_caregiver_view": view})
    assert saved.status_code == 200, saved.text
    return client


def set_contacts(client, *names):
    conn = connect(client.app.state.settings.db_path)
    try:
        conn.execute("DELETE FROM patient_contacts")
        for position, name in enumerate(names):
            conn.execute("INSERT INTO patient_contacts (patient_id, position, name, phone) VALUES (1, ?, ?, '9123456780')", (position, name))
        conn.commit()
    finally:
        conn.close()


def sql(client, statement, *args):
    conn = connect(client.app.state.settings.db_path)
    try:
        conn.execute(statement, args)
        conn.commit()
    finally:
        conn.close()


def run_tick(client):
    state = client.app.state
    return asyncio.run(tick(db_path=state.settings.db_path, bus=state.bus, now=state.clock.now(), providers=None, ref=state.ref))


def step(client, seconds):
    """Move the app clock on and run the real tick twice (a patient call placed in the first expires before the second)."""
    clock = client.app.state.clock
    clock.jump_to(clock.now() + timedelta(seconds=seconds))
    run_tick(client)
    clock.jump_to(clock.now() + timedelta(seconds=31))
    run_tick(client)


def simulate(client):
    res = client.post("/api/demo/simulate-emergency")
    assert res.status_code == 200, res.text
    return res.json()


def em(client):
    return rows(client, "SELECT * FROM emergency_events ORDER BY id DESC")[0]


def cg_calls(client):
    return rows(client, "SELECT contact_name, state, round, role FROM caregiver_calls ORDER BY id")


def patient_calls(client):
    return [r["slot_label"] for r in rows(client, "SELECT slot_label FROM calls WHERE kind = 'emergency' ORDER BY id")]


def urgent_alerts(client):
    return rows(client, "SELECT id, title, status, quote, severity FROM alerts WHERE type = 'urgent' ORDER BY id")


def caregiver_state(client):
    return client.get("/api/caregiver-phone/state").json()


# -- a dose call with chest pain ----------------------------------------------------------------------------------------


def chest_pain_call(rx_open, text="I have a little chest pain"):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT(text))
    call_id, turn = ring(client)
    done = voice(client, call_id, turn["version"]).json()
    return client, call_id, done


def test_chest_pain_says_the_calm_line_alerts_once_and_rings_the_caregiver(rx_open):
    client, call_id, done = chest_pain_call(rx_open)
    line = " ".join(s["text"] for s in done["say"])
    assert line == EN_LINE and "108" in line and "Care" in line
    assert "see a doctor" not in line.lower()
    assert rows(client, f"SELECT outcome FROM calls WHERE id = {call_id}")[0]["outcome"] == "warning"
    assert len(urgent_alerts(client)) == 1
    e = em(client)
    assert e["status"] == "alerting" and e["source"] == "dose_call" and e["call_id"] == call_id
    assert cg_calls(client) == [{"contact_name": "Care Giver", "state": "ringing", "round": 1, "role": "caregiver"}]
    seen = caregiver_state(client)
    assert seen["call"]["state"] == "ringing" and seen["emergency"]["quote"] == "I have a little chest pain"
    assert seen["emergency"]["patient_nickname"]


def test_the_patients_words_are_not_stored_by_the_emergency_tables(rx_open):
    client, _call_id, _done = chest_pain_call(rx_open)
    stored = json.dumps(rows(client, "SELECT * FROM emergency_events") + rows(client, "SELECT * FROM caregiver_calls")).lower()
    assert "chest" not in stored and "pain" not in stored


def test_i_took_it_but_chest_pain_records_the_dose_and_still_redirects(rx_open):
    client, _call_id, done = chest_pain_call(rx_open, "haan le li, but chest pain")
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "taken"
    assert done["say"][0]["phrase_id"] == "emergency_alerting"
    assert em(client)["status"] == "alerting" and len(urgent_alerts(client)) == 1


def test_a_second_chest_pain_while_it_runs_does_not_start_a_second_emergency(rx_open):
    client = make_client(rx_open)
    simulate(client)
    simulate(client)
    assert len(rows(client, "SELECT id FROM emergency_events")) == 1 and len(cg_calls(client)) == 1


def test_a_headache_never_starts_the_redirect(rx_open):
    client, _call_id, done = chest_pain_call(rx_open, "I have a headache")
    assert rows(client, "SELECT id FROM emergency_events") == [] and urgent_alerts(client) == []
    assert all(s["phrase_id"] != "emergency_alerting" for s in done["say"])


def test_a_headache_asked_in_ask_nadi_never_starts_the_redirect(rx_open):
    client = make_client(rx_open)
    body = client.post("/api/app/ask", json={"text": "I have a headache"}).json()
    assert "alerting" not in body["answer"].lower()
    assert rows(client, "SELECT id FROM emergency_events") == []


def test_ask_nadi_chest_pain_redirects_with_the_same_line(rx_open):
    client = make_client(rx_open)
    body = client.post("/api/app/ask", json={"text": "I have chest pain"}).json()
    assert body["kind"] == "warning" and body["answer"] == EN_LINE
    assert em(client)["source"] == "ask" and caregiver_state(client)["emergency"]["quote"] == "I have chest pain"


# -- answer, connect, acknowledge ---------------------------------------------------------------------------------------


def test_answer_connects_and_tells_the_patient_then_acknowledge_stops_everything(rx_open):
    client = make_client(rx_open)
    simulate(client)
    call = caregiver_state(client)["call"]
    queue = client.app.state.bus.subscribe()
    assert client.post(f"/api/caregiver-phone/calls/{call['id']}/answer").json()["ok"] is True
    assert em(client)["status"] == "connected"
    types = []
    while not queue.empty():
        types.append(queue.get_nowait()["type"])
    assert "caregiver.answered" in types and "call.incoming" in types
    assert patient_calls(client) == ["connecting"]
    strip = client.get("/api/emergency/state").json()["active"]
    assert strip["status"] == "connected" and strip["line"] == "Connected to Care (simulated)"
    ringing = rows(client, "SELECT id FROM calls WHERE kind = 'emergency'")[0]["id"]
    turn = client.post(f"/api/calls/{ringing}/answer").json()
    assert turn["say"][0]["text"] == "I'm connecting you to Care now."

    assert client.post(f"/api/emergency/{em(client)['id']}/acknowledge").json()["status"] == "acknowledged"
    assert em(client)["status"] == "acknowledged" and em(client)["acknowledged_by"] == "caregiver"
    assert rows(client, "SELECT status FROM alerts WHERE type = 'urgent'")[0]["status"] == "handled"
    assert caregiver_state(client)["call"] is None
    before = patient_calls(client)
    step(client, 700)
    assert patient_calls(client) == before and len(cg_calls(client)) == 1


def test_connecting_line_in_hindi_and_the_hang_up_keeps_the_emergency_open(rx_open):
    client = make_client(rx_open, "hi")
    simulate(client)
    call = caregiver_state(client)["call"]
    client.post(f"/api/caregiver-phone/calls/{call['id']}/answer")
    assert client.post(f"/api/caregiver-phone/calls/{call['id']}/hangup").json()["ok"] is True
    assert em(client)["status"] == "connected" and caregiver_state(client)["call"] is None
    ringing = rows(client, "SELECT id FROM calls WHERE kind = 'emergency'")[0]["id"]
    turn = client.post(f"/api/calls/{ringing}/answer").json()
    assert "जोड़" in turn["say"][0]["text"]


def test_marking_the_urgent_alert_handled_acknowledges_the_emergency(rx_open):
    client = make_client(rx_open)
    simulate(client)
    alert_id = urgent_alerts(client)[0]["id"]
    sql(client, "UPDATE alerts SET status = 'handled' WHERE id = ?", alert_id)
    run_tick(client)
    assert em(client)["status"] == "acknowledged" and em(client)["acknowledged_by"] == "alert"
    before = patient_calls(client)
    step(client, 700)
    assert patient_calls(client) == before


# -- the ladder ---------------------------------------------------------------------------------------------------------


def test_a_decline_rings_the_next_contact(rx_open):
    client = make_client(rx_open)
    set_contacts(client, "Priya Rao", "Neighbour Sam")
    simulate(client)
    first = caregiver_state(client)["call"]
    assert first["contact_name"] == "Priya Rao" and first["role"] == "caregiver"
    assert client.post(f"/api/caregiver-phone/calls/{first['id']}/decline").json()["ok"] is True
    second = caregiver_state(client)["call"]
    assert second["contact_name"] == "Neighbour Sam" and second["role"] == "contact"
    assert [c["state"] for c in cg_calls(client)] == ["declined", "ringing"]
    assert em(client)["status"] == "alerting"


def test_no_answer_in_sixty_seconds_rings_the_next_contact(rx_open):
    client = make_client(rx_open)
    set_contacts(client, "Priya Rao", "Neighbour Sam")
    simulate(client)
    clock = client.app.state.clock
    clock.jump_to(clock.now() + timedelta(seconds=30))
    run_tick(client)
    assert [c["state"] for c in cg_calls(client)] == ["ringing"]  # still inside the 60 s
    clock.jump_to(clock.now() + timedelta(seconds=35))
    run_tick(client)
    assert [c["state"] for c in cg_calls(client)] == ["no_answer", "ringing"]
    assert caregiver_state(client)["call"]["contact_name"] == "Neighbour Sam"


def test_after_the_last_contact_fails_the_patient_is_told_and_a_high_severity_alert_is_written(rx_open):
    client = make_client(rx_open)
    set_contacts(client, "Priya Rao")
    simulate(client)
    step(client, 61)
    assert em(client)["status"] == "unreached"
    assert patient_calls(client)[0] == "unreached"
    ringing = rows(client, "SELECT id FROM calls WHERE kind = 'emergency'")[0]["id"]
    assert ringing  # her phone rang with the fixed line
    alerts = [a for a in urgent_alerts(client) if a["title"] == "Could not reach family"]
    assert len(alerts) == 1 and alerts[0]["severity"] == "urgent" and alerts[0]["status"] == "open"
    step(client, 1)
    assert len([a for a in urgent_alerts(client) if a["title"] == "Could not reach family"]) == 1  # once, not every tick
    line = client.get("/api/emergency/state").json()["active"]["line"]
    assert line == "Could not reach your family. Please call 108 now."


def test_the_unreached_call_says_the_fixed_line(rx_open):
    client = make_client(rx_open)
    simulate(client)
    clock = client.app.state.clock
    clock.jump_to(clock.now() + timedelta(seconds=61))
    run_tick(client)
    call_id = rows(client, "SELECT id FROM calls WHERE kind = 'emergency' AND slot_label = 'unreached'")[0]["id"]
    turn = client.post(f"/api/calls/{call_id}/answer").json()
    assert turn["say"][0]["text"] == "I couldn't reach your family. Please call 108 now."
    assert client.get("/api/phone/state").json()["call"]["turn"]["say"][0]["phrase_id"] == "emergency_unreached"


def test_no_contacts_says_could_not_reach_at_once_and_alerts(rx_open):
    client = make_client(rx_open)
    sql(client, "DELETE FROM patient_contacts")
    sql(client, "UPDATE patients SET caregiver_name = '', caregiver_phone = ''")
    said = simulate(client)["say"]
    assert said == "I couldn't reach your family. Please call 108 now."
    assert em(client)["status"] == "unreached" and cg_calls(client) == []
    assert [a["title"] for a in urgent_alerts(client)].count("Could not reach family") == 1


# -- the check-back ----------------------------------------------------------------------------------------------------


def test_follow_up_calls_every_five_minutes_three_rounds_then_stop(rx_open):
    client = make_client(rx_open)
    simulate(client)
    step(client, 61)  # the first ladder runs out: unreached
    assert patient_calls(client).count("followup") == 0
    for expected in (1, 2, 3):
        step(client, 300)
        assert patient_calls(client).count("followup") == expected, patient_calls(client)
        assert em(client)["round"] == expected + 1 and len(cg_calls(client)) == expected + 1  # each round re-rings the ladder once
    step(client, 300)
    step(client, 61)
    assert patient_calls(client).count("followup") == 3
    assert em(client)["status"] == "resolved" and em(client)["followups_done"] == 3


def test_a_follow_up_call_asks_the_fixed_check_back_line(rx_open):
    client = make_client(rx_open)
    simulate(client)
    step(client, 61)
    clock = client.app.state.clock
    clock.jump_to(clock.now() + timedelta(seconds=300))
    run_tick(client)  # one tick: the check-back call is still ringing
    call_id = rows(client, "SELECT id FROM calls WHERE kind = 'emergency' AND slot_label = 'followup'")[0]["id"]
    turn = client.post(f"/api/calls/{call_id}/answer").json()
    assert turn["say"][0]["text"] == "This is Nadi. Are you feeling okay? Has someone reached you?" and turn["quick_replies"] == ["OK"]
    done = client.post(f"/api/calls/{call_id}/reply", json={"type": "choice", "value": "OK"}).json()
    assert done["ended"] is True
    assert em(client)["status"] != "acknowledged"  # a tap by the patient is not a human reaching her


def test_acknowledgement_after_the_first_follow_up_stops_the_rest(rx_open):
    client = make_client(rx_open)
    simulate(client)
    step(client, 61)
    step(client, 300)
    assert patient_calls(client).count("followup") == 1
    client.post(f"/api/emergency/{em(client)['id']}/acknowledge")
    step(client, 300)
    step(client, 300)
    assert patient_calls(client).count("followup") == 1


def test_a_busy_phone_defers_a_follow_up_and_does_not_count_it(rx_open):
    client = make_client(rx_open)
    simulate(client)
    clock = client.app.state.clock
    sql(client, "INSERT INTO calls (patient_id, kind, language, state, created_at) VALUES (1, 'dose', 'en', 'active', ?)", (clock.now() + timedelta(seconds=290)).isoformat())
    clock.jump_to(clock.now() + timedelta(seconds=301))
    run_tick(client)
    assert em(client)["followups_done"] == 0


# -- the family's rules -------------------------------------------------------------------------------------------------


def test_urgent_words_off_keeps_only_the_108_line_and_no_alert_no_redirect(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("chest pain"))
    call_id, turn = ring(client)
    sql(client, "INSERT INTO patient_settings (patient_id, urgent_words, updated_at) VALUES (1, 0, '2026-11-28T00:00:00+00:00')")
    done = voice(client, call_id, turn["version"]).json()
    assert [s["phrase_id"] for s in done["say"]] == ["call_warning"] and "108" in done["say"][0]["text"]
    assert urgent_alerts(client) == [] and rows(client, "SELECT id FROM emergency_events") == []


def test_without_the_caregiver_view_consent_only_the_108_line_is_said(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("chest pain"))
    call_id, turn = ring(client)
    assert client.put("/api/patient", json={**RX_PROFILE, "consent_calls": True, "consent_caregiver_view": False}).status_code == 200
    done = voice(client, call_id, turn["version"]).json()
    assert [s["phrase_id"] for s in done["say"]] == ["call_warning"]
    assert rows(client, "SELECT id FROM emergency_events") == []
    assert caregiver_state(client)["emergency"] is None
    assert simulate(client)["started"] is False


def test_quiet_hours_do_not_hold_the_check_back_calls(rx_open):
    client = make_client(rx_open)
    client.app.state.clock.jump_to(client.app.state.clock.now().replace(hour=19, minute=0))  # 00:30 IST
    sql(client, "INSERT INTO patient_profile (patient_id, quiet_from, quiet_to, quiet_enabled, updated_at) VALUES (1, '22:00', '07:00', 1, '2026-11-28T00:00:00+00:00')")
    simulate(client)
    step(client, 61)
    step(client, 300)
    assert patient_calls(client).count("followup") == 1


def test_calls_stopped_still_rings_the_caregiver_but_not_the_patient(rx_open):
    client = make_client(rx_open)
    sql(client, "INSERT INTO app_state (key, value) VALUES ('calls_stopped', '{\"reason\": \"patient_stop\"}')")
    simulate(client)
    assert len(cg_calls(client)) == 1
    step(client, 61)
    step(client, 300)
    assert patient_calls(client) == []


# -- Hindi --------------------------------------------------------------------------------------------------------------


def test_hindi_lines_keep_108_name_the_caregiver_and_the_caregiver_phone_speaks_hindi(rx_open):
    client = make_client(rx_open, "hi")
    said = simulate(client)["say"]
    assert "108" in said and "Care" in said and "डॉक्टर" not in said
    seen = caregiver_state(client)
    assert seen["lang"] == "hi" and seen["words"]["cg_with_her"] == "मैं उनके साथ हूँ"
    assert seen["emergency"]["quote"] == "मुझे सीने में थोड़ा दर्द है"


def test_hindi_setup_phrases_exist_for_every_english_key():
    en = json.loads((DATA / "emergency_phrases_en.json").read_text(encoding="utf-8"))["phrases"]
    hi = json.loads((DATA / "emergency_phrases_hi.json").read_text(encoding="utf-8"))["phrases"]
    assert set(en) == set(hi)


@pytest.mark.parametrize("lang", ["en", "hi"])
def test_no_line_diagnoses_or_says_you_have_and_the_108_line_is_never_dropped(lang):
    phrases = json.loads((DATA / f"emergency_phrases_{lang}.json").read_text(encoding="utf-8"))["phrases"]
    blob = json.dumps(phrases, ensure_ascii=False).lower()
    assert "diagnos" not in blob and "you have" not in blob
    assert "108" in phrases["alerting"] and "108" in phrases["unreached"]


# -- API ----------------------------------------------------------------------------------------------------------------


def test_the_caregiver_phone_routes_refuse_what_is_not_ringing(rx_open):
    client = make_client(rx_open)
    assert client.post("/api/caregiver-phone/calls/99/answer").status_code == 409
    assert client.post("/api/caregiver-phone/calls/99/decline").status_code == 409
    assert client.post("/api/caregiver-phone/calls/99/hangup").status_code == 409
    assert client.post("/api/emergency/99/acknowledge").status_code == 409
    idle = caregiver_state(client)
    assert idle["emergency"] is None and idle["call"] is None and idle["words"]["cg_with_her"] == "I'm with her"
    simulate(client)
    call = caregiver_state(client)["call"]
    assert client.post(f"/api/caregiver-phone/calls/{call['id']}/hangup").status_code == 409  # not answered yet
    assert client.post(f"/api/caregiver-phone/calls/{call['id']}/answer").status_code == 200
    assert client.post(f"/api/caregiver-phone/calls/{call['id']}/answer").status_code == 409
    assert client.post(f"/api/caregiver-phone/calls/{call['id']}/decline").status_code == 409


def test_the_patient_strip_follows_the_emergency(rx_open):
    client = make_client(rx_open)
    assert client.get("/api/emergency/state").json()["active"] is None
    simulate(client)
    assert client.get("/api/emergency/state").json()["active"]["line"] == "Nadi is contacting Care (simulated)"
    client.post(f"/api/emergency/{em(client)['id']}/acknowledge")
    assert client.get("/api/emergency/state").json()["active"]["line"] == "Care is with you."


def test_demo_reset_clears_the_emergency_tables(rx_open):
    client = make_client(rx_open)
    simulate(client)
    client.post("/api/demo/reset")
    assert rows(client, "SELECT id FROM emergency_events") == [] and rows(client, "SELECT id FROM caregiver_calls") == []


# -- the pages and their scripts ----------------------------------------------------------------------------------------


def test_the_caregiver_phone_page_is_served_and_says_it_is_simulated(client):
    html = client.get("/caregiver-phone").text
    assert 'id="cp-screen"' in html and "Simulated phone. No real call is placed." in html
    assert "/static/js/caregiver_phone.js" in html and "/static/css/caregiver_phone.css" in html


def test_caregiver_phone_scripts_use_textcontent_only_and_the_documented_routes():
    main = Path("app/web/js/caregiver_phone.js").read_text()
    view = Path("app/web/js/caregiver_phone_view.js").read_text()
    for source in (main, view):
        assert "innerHTML" not in source and "insertAdjacentHTML" not in source and "eval(" not in source
    assert "/api/caregiver-phone/state" in main and "/api/caregiver-phone/calls/" in main and "/api/emergency/" in main
    assert "startRing" in main and "stopRing" in main and "/api/events" not in main  # the shared sse.js owns the stream
    assert 'href: "tel:108"' in view and "cg_sim_banner" in view and "cg_with_her" in view and "cg_cant_reach" in view
    assert "emergency.started" in main and "caregiver.ringing" in main and "caregiver.answered" in main


def test_the_patient_phone_has_the_demo_controls_and_the_strip():
    demo = Path("app/web/js/phone_emergency.js").read_text()
    main = Path("app/web/js/phone_main.js").read_text()
    assert "/caregiver-phone" in demo and "Simulate emergency (demo)" in demo and "/api/demo/simulate-emergency" in demo
    assert "innerHTML" not in demo and "/api/emergency/state" in demo
    assert "appendEmergencyDemo" in main and "mountEmergencyStrip" in main and '"emergency"' in main
    assert "emergency:" in Path("app/web/js/phone_call.js").read_text()


def test_acknowledging_after_unreached_also_closes_the_could_not_reach_card(rx_open):
    """The Railway demo showed 'nobody answered' still open and urgent after the caregiver connected and pressed I'm with her."""
    client = make_client(rx_open)
    simulate(client)
    step(client, 61)  # the ladder runs out: the unreached card is written
    assert any(a["title"] == "Could not reach family" and a["status"] == "open" for a in urgent_alerts(client))
    assert client.post(f"/api/emergency/{em(client)['id']}/acknowledge").status_code == 200
    still_open = [a for a in urgent_alerts(client) if a["title"] == "Could not reach family" and a["status"] == "open"]
    assert still_open == [], still_open
