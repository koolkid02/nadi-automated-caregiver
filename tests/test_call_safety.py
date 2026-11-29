"""Warning signs and a stop on the setup call and the test call (plan 03-06, D-04, D-05, D-P6, D-P7, SAFE-01, CALL-11, WR-04).

A scripted fake STT stands in for Saaras and a fake LLM for the live model: these tests make no live call. The
transcript is never stored on any of these paths (call_turns.text is NULL for speech, alerts are filled templates).
"""

import re

from app.db.connection import connect
from app.db.repo import calls_stopped, recent_alerts
from tests.test_setup_flow import open_chat_client
from tests.test_setup_voice import ScriptedSTT, ring_and_answer, speak, use_stt

NAME = "Test Patient"
WARNING_ALERT = f"{NAME} mentioned a warning sign on a call. Nadi told them to see a doctor right now."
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


def test_setup_voice_sends_the_brand_names_as_keyterms_and_a_server_timing_header(rx_open):
    client, stt, call_id, turn = at_first_meal_question(rx_open, "saadhe aath")
    res = speak(client, call_id, turn["version"])
    assert res.status_code == 200, res.text
    keyterms = stt.calls[-1]["keyterms"]
    assert "Dolo 650" in keyterms and len(keyterms) <= 50 and all(len(k) <= 64 for k in keyterms)
    assert re.fullmatch(r"stt;dur=\d+(\.\d+)?, total;dur=\d+(\.\d+)?", res.headers["Server-Timing"])
