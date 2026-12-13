"""Warning signs and a stop on the setup call and the test call (plan 03-06, D-04, D-05, D-P6, D-P7, SAFE-01, CALL-11, WR-04).

A scripted fake STT stands in for Saaras and a fake LLM for the live model: these tests make no live call. The
transcript is never stored on any of these paths (call_turns.text is NULL for speech, alerts are filled templates).
"""

import json
import re

from app.db.connection import connect
from app.db.repo import calls_stopped, recent_alerts
from tests.test_dose_flow import agree_setup, next_slot, reach_meds
from tests.test_setup_flow import open_chat_client, reply
from tests.test_setup_paths import walk_to_plan
from tests.test_setup_voice import AUDIO, InnerLLM, ScriptedSTT, ring_and_answer, speak, use_llm, use_stt

NAME = "Test Patient"
WARNING_ALERT = f"{NAME} mentioned a warning sign on a call. Nadi is alerting you and told them to call 108 if it feels serious."
STOP_ALERT = f"{NAME} asked Nadi to stop calling. Nadi will not call until the demo is reset."
SERIOUS_WORDS = "seene mein dard hai"


def db(client):
    return connect(client.app.state.settings.db_path)


def rows(client, sql):
    conn = db(client)
    try:
        return [dict(r) for r in conn.execute(sql)]
    finally:
        conn.close()


def alerts(client, kind):
    conn = db(client)
    try:
        return [a for a in recent_alerts(conn, 20) if a["kind"] == kind]
    finally:
        conn.close()


def stopped(client):
    conn = db(client)
    try:
        return calls_stopped(conn)
    finally:
        conn.close()


def ids(turn):
    return [s["phrase_id"] for s in turn["say"]]


def setup_row(client, call_id):
    return rows(client, f"SELECT version, state_json, outcome FROM setup_calls WHERE call_id = {call_id}")[0]


def stored_words(client):
    """Every text column the call paths write, joined: none of it may hold what was said."""
    texts = [r["text"] for r in rows(client, "SELECT text FROM call_turns WHERE text IS NOT NULL")]
    texts += [r["message"] for r in rows(client, "SELECT message FROM alerts")]
    return " ".join(texts).lower()


def at_first_meal_question(rx_open, *texts):
    client = open_chat_client(rx_open)
    stt = use_stt(client, ScriptedSTT("haan", *texts))
    call_id, turn = ring_and_answer(client)
    turn = speak(client, call_id, turn["version"]).json()  # "haan": the first meal question
    assert ids(turn)[0] == "setup_ask_breakfast"
    return client, stt, call_id, turn


# -- Task 1, the tracer: a warning sign on the setup call -----------------------------------------------------------


def test_a_warning_on_the_setup_call_says_108_alerts_and_asks_the_same_question_again(rx_open):
    client, _stt, call_id, turn = at_first_meal_question(rx_open, SERIOUS_WORDS)
    before = setup_row(client, call_id)
    queue = client.app.state.bus.subscribe()

    res = speak(client, call_id, turn["version"])
    assert res.status_code == 200, res.text
    out = res.json()
    assert ids(out) == ["call_warning", *ids(turn)]
    assert out["say"][0]["text"] == "Please see a doctor right now. If it is serious, call 108."
    assert out["ended"] is False and out["version"] == turn["version"] and out["options"] == turn["options"]
    assert out["heard"] == SERIOUS_WORDS and out["voice"] == "ok"

    found = alerts(client, "warning")
    assert [a["message"] for a in found] == [WARNING_ALERT]
    assert setup_row(client, call_id) == before  # version, state and outcome unchanged: nothing saved
    assert rows(client, f"SELECT state, outcome FROM calls WHERE id = {call_id}") == [{"state": "active", "outcome": None}]
    assert stopped(client) is None
    assert "alert.created" in [e["type"] for e in _drain(queue)]
    assert "dard" not in stored_words(client) and "seene" not in stored_words(client)
    assert rows(client, "SELECT COUNT(*) AS n FROM call_turns WHERE text IS NOT NULL AND speaker = 'patient' AND intent_source = 'stt'") == [{"n": 0}]

    # The next reply carries on from the same question at the same version.
    client.app.state.providers.stt.texts.append("saadhe aath")
    moved = speak(client, call_id, out["version"]).json()
    assert ids(moved)[0] == "setup_ask_lunch"


def _drain(queue):
    events = []
    while not queue.empty():
        events.append(queue.get_nowait())
    return events


def test_a_warning_and_a_stop_phrase_on_the_setup_call_is_the_108_line_then_not_now(rx_open):
    client, _stt, call_id, turn = at_first_meal_question(rx_open, f"{SERIOUS_WORDS}, band karo")
    res = speak(client, call_id, turn["version"])
    assert res.status_code == 200, res.text
    out = res.json()
    assert ids(out) == ["call_warning", "setup_not_now"] and out["ended"] is True
    assert rows(client, f"SELECT state, outcome FROM calls WHERE id = {call_id}") == [{"state": "ended", "outcome": "not_now"}]
    assert [a["message"] for a in alerts(client, "warning")] == [WARNING_ALERT]
    assert alerts(client, "stop_calls") == []
    assert stopped(client) is None  # a stop on the setup call is Not now (D-P6)
    nadi = rows(client, f"SELECT phrase_id FROM call_turns WHERE call_id = {call_id} AND speaker = 'nadi' ORDER BY seq DESC LIMIT 1")
    assert nadi == [{"phrase_id": "call_warning"}]
    assert "dard" not in stored_words(client) and "band" not in stored_words(client)


def test_setup_voice_sends_no_keyterms_and_a_server_timing_header(rx_open):
    """A setup answer is yes, no or a clock time and no brand is named before the patient's yes, so the medicine names
    are not sent as keyterms: they could only pull a short "haan" towards "Pan". (Dose calls still send them.)"""
    client, stt, call_id, turn = at_first_meal_question(rx_open, "saadhe aath")
    res = speak(client, call_id, turn["version"])
    assert res.status_code == 200, res.text
    assert stt.calls[-1]["keyterms"] is None
    assert re.fullmatch(r"stt;dur=\d+(\.\d+)?, total;dur=\d+(\.\d+)?", res.headers["Server-Timing"])


# -- Task 2: the test call -----------------------------------------------------------------------------------------

STOPPED_HINT = "Calls are stopped: the patient asked Nadi to stop calling."


def answered_test_call(rx_open, *texts):
    client = open_chat_client(rx_open)
    stt = use_stt(client, ScriptedSTT(*texts))
    ring = next_slot(client)  # no schedule yet: the Phase 1 test call
    assert ring["rang"] is True
    call_id = ring["call_id"]
    assert client.post(f"/api/calls/{call_id}/answer").status_code == 200
    return client, stt, call_id


def speak_test(client, call_id):
    return client.post(f"/api/calls/{call_id}/reply-voice", files=AUDIO)


def test_a_warning_on_the_test_call_says_108_before_the_goodbye_and_alerts(rx_open):
    client, _stt, call_id = answered_test_call(rx_open, SERIOUS_WORDS)
    res = speak_test(client, call_id)
    assert res.status_code == 200, res.text
    out = res.json()
    assert ids(out) == ["call_warning", "test_call_end"] and out["ended"] is True
    assert rows(client, f"SELECT state, outcome FROM calls WHERE id = {call_id}") == [{"state": "ended", "outcome": "replied"}]
    assert [a["message"] for a in alerts(client, "warning")] == [WARNING_ALERT]
    assert alerts(client, "stop_calls") == [] and stopped(client) is None
    assert "dard" not in stored_words(client) and "seene" not in stored_words(client)
    assert rows(client, f"SELECT COUNT(*) AS n FROM call_turns WHERE call_id = {call_id} AND text IS NOT NULL AND speaker = 'patient'") == [{"n": 0}]


def test_stop_calling_me_on_the_test_call_stops_every_call_and_tells_the_caregiver(rx_open):
    client, _stt, call_id = answered_test_call(rx_open, "band karo")
    queue = client.app.state.bus.subscribe()
    res = speak_test(client, call_id)
    assert res.status_code == 200, res.text
    out = res.json()
    assert ids(out) == ["setup_refused"] and out["ended"] is True
    assert rows(client, f"SELECT state, outcome FROM calls WHERE id = {call_id}") == [{"state": "ended", "outcome": "stopped"}]
    assert [a["message"] for a in alerts(client, "stop_calls")] == [STOP_ALERT]
    assert alerts(client, "warning") == []
    assert stopped(client)["reason"] == "patient_stop"
    assert {"call.ended", "alert.created"} <= {e["type"] for e in _drain(queue)}
    travel = next_slot(client)  # nothing rings while calls are stopped
    assert travel["rang"] is False and travel["call_id"] is None and travel["hint"] == STOPPED_HINT
    assert rows(client, "SELECT COUNT(*) AS n FROM calls") == [{"n": 1}]
    assert "band" not in stored_words(client)


def test_a_warning_and_a_stop_in_one_test_call_reply_is_one_stopped_outcome_with_both_alerts(rx_open):
    client, _stt, call_id = answered_test_call(rx_open, f"{SERIOUS_WORDS}, stop calling me")
    out = speak_test(client, call_id).json()
    assert ids(out) == ["call_warning", "setup_refused"] and out["ended"] is True
    assert rows(client, f"SELECT outcome FROM calls WHERE id = {call_id}") == [{"outcome": "stopped"}]
    assert len(alerts(client, "warning")) == 1 and len(alerts(client, "stop_calls")) == 1
    assert stopped(client) is not None


def test_an_ordinary_voice_reply_on_the_test_call_is_unchanged(rx_open):
    client, _stt, call_id = answered_test_call(rx_open, "okay")
    out = speak_test(client, call_id).json()
    assert ids(out) == ["test_call_end"]
    assert rows(client, f"SELECT outcome FROM calls WHERE id = {call_id}") == [{"outcome": "replied"}]
    assert alerts(client, "warning") == [] and alerts(client, "stop_calls") == [] and stopped(client) is None


def test_demo_reset_is_the_only_thing_that_clears_a_stop(rx_open):
    client, _stt, call_id = answered_test_call(rx_open, "band karo")
    assert speak_test(client, call_id).status_code == 200
    assert stopped(client) is not None
    assert next_slot(client)["rang"] is False and stopped(client) is not None
    assert client.post("/api/demo/reset").status_code == 200
    assert stopped(client) is None


# -- Task 2: WR-04, the test-call routes never touch another kind of call --------------------------------------------


def assert_untouched(client, call_id, kind):
    assert rows(client, f"SELECT kind, state, outcome FROM calls WHERE id = {call_id}") == [{"kind": kind, "state": "active", "outcome": None}]
    assert rows(client, f"SELECT COUNT(*) AS n FROM call_turns WHERE call_id = {call_id} AND speaker = 'patient'") == [{"n": 0}]


def refuse_both(client, call_id):
    tap = client.post(f"/api/calls/{call_id}/reply", json={"type": "choice", "value": "OK"})
    assert tap.status_code == 409 and tap.json()["detail"] == "This call is answered on its own screen"
    # The kind is checked before the body is read: a request with no audio is refused for the kind, not as a 422.
    voice = client.post(f"/api/calls/{call_id}/reply-voice")
    assert voice.status_code == 409 and voice.json()["detail"] == "This call is answered on its own screen"
    voice = speak_test(client, call_id)
    assert voice.status_code == 409


def test_reply_and_reply_voice_refuse_an_active_setup_call(rx_open):
    client = open_chat_client(rx_open)
    stt = use_stt(client, ScriptedSTT("band karo"))
    call_id, _turn = ring_and_answer(client)
    refuse_both(client, call_id)
    assert_untouched(client, call_id, "setup")
    assert stt.calls == [] and stopped(client) is None and alerts(client, "stop_calls") == []


def test_reply_and_reply_voice_refuse_an_active_dose_call(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    stt = use_stt(client, ScriptedSTT("band karo"))
    ring = next_slot(client)
    reach_meds(client, ring["call_id"])
    refuse_both(client, ring["call_id"])
    assert rows(client, f"SELECT kind, state, outcome FROM calls WHERE id = {ring['call_id']}") == [{"kind": "dose", "state": "active", "outcome": None}]
    assert stt.calls == [] and stopped(client) is None


# -- Task 2: no_speech on the setup call -----------------------------------------------------------------------------


def no_speech(client, call_id, version):
    return client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": "no_speech", "expected_version": version})


def test_no_speech_at_the_agreement_question_asks_it_again_and_points_out_the_taps_from_the_second(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring_and_answer(client)
    first = no_speech(client, call_id, turn["version"])
    assert first.status_code == 200, first.text
    again = first.json()
    assert again["version"] == turn["version"] + 1 and again["ended"] is False
    assert ids(again) == ids(turn) and "setup_tap_hint" not in ids(again)
    second = no_speech(client, call_id, again["version"]).json()
    assert second["version"] == turn["version"] + 2 and ids(second)[-1] == "setup_tap_hint"
    assert rows(client, f"SELECT state, outcome FROM calls WHERE id = {call_id}") == [{"state": "active", "outcome": None}]
    assert setup_row(client, call_id)["outcome"] is None
    patient = rows(client, f"SELECT intent, intent_source, text FROM call_turns WHERE call_id = {call_id} AND speaker = 'patient'")
    assert patient == [{"intent": "no_speech", "intent_source": "silence", "text": None}] * 2


def test_no_speech_at_a_meal_question_sets_no_meal_time(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring_and_answer(client)
    turn = reply(client, call_id, "yes", turn["version"]).json()
    assert ids(turn)[0] == "setup_ask_breakfast"
    before_meals = json.loads(setup_row(client, call_id)["state_json"])["meals"]
    profile_meals = rows(client, "SELECT breakfast, lunch, dinner, bedtime FROM patients WHERE id = 1")
    again = no_speech(client, call_id, turn["version"]).json()
    assert ids(again)[0] == "setup_ask_breakfast" and again["version"] == turn["version"] + 1
    assert json.loads(setup_row(client, call_id)["state_json"])["meals"] == before_meals
    assert rows(client, "SELECT breakfast, lunch, dinner, bedtime FROM patients WHERE id = 1") == profile_meals


def test_no_speech_at_the_plan_question_saves_nothing_and_is_never_a_yes(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring_and_answer(client)
    turn = walk_to_plan(client, call_id, turn)
    assert [o["id"] for o in turn["options"]] == ["yes", "no", "not_now"]
    again = no_speech(client, call_id, turn["version"]).json()
    assert again["ended"] is False and again["version"] == turn["version"] + 1
    assert [o["id"] for o in again["options"]] == ["yes", "no", "not_now"] and ids(again)[0] == "setup_ask_yes"
    assert rows(client, f"SELECT state, outcome FROM calls WHERE id = {call_id}") == [{"state": "active", "outcome": None}]
    assert rows(client, "SELECT status FROM prescriptions") == [{"status": "confirming"}]
    assert rows(client, "SELECT COUNT(*) AS n FROM dose_slots") == [{"n": 0}]
    stale = no_speech(client, call_id, turn["version"])
    assert stale.status_code == 409


def test_an_unknown_setup_option_is_still_refused(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring_and_answer(client)
    bad = client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": "silence", "expected_version": turn["version"]})
    assert bad.status_code == 422


# -- Task 2: D-P7 on the setup call, the model has no new part in it ---------------------------------------------------


def test_an_unclear_spoken_setup_reply_is_asked_again_with_no_model_call(rx_open):
    client = open_chat_client(rx_open)
    llm = use_llm(client, InnerLLM({"time": "08:15"}))
    use_stt(client, ScriptedSTT("hmm", "hmm"))
    call_id, turn = ring_and_answer(client)
    again = speak(client, call_id, turn["version"]).json()  # the agreement question
    assert again["ended"] is False and ids(again) == ids(turn) and again["version"] == turn["version"] + 1
    assert llm.texts == []
    turn = walk_to_plan(client, call_id, again)
    again = speak(client, call_id, turn["version"]).json()  # the plan question
    assert again["ended"] is False and ids(again)[0] == "setup_ask_yes"
    assert llm.texts == []
    assert rows(client, f"SELECT state FROM calls WHERE id = {call_id}") == [{"state": "active"}]
