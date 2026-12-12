import sqlite3
from datetime import timedelta

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

HINT = "Save a patient profile with call consent to get calls."


def profile(**over):
    return {
        "name": "Kamla Devi",
        "phone": "9876543210",
        "language": "en",
        "caregiver_name": "Asha Rao",
        "caregiver_phone": "9123456780",
        "consent_calls": True,
        "consent_caregiver_view": False,
        **over,
    }


def save(client, **over):
    res = client.put("/api/patient", json=profile(**over))
    assert res.status_code == 200, res.text


def ring(client, **over):
    save(client, **over)
    res = client.post("/api/demo/time-travel")
    assert res.status_code == 200
    assert res.json()["rang"] is True
    return res.json()["call_id"]


def db_rows(settings, sql):
    conn = sqlite3.connect(settings.db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


# ---- time travel ---------------------------------------------------------------


def test_clock_endpoint_shape_when_not_shifted(client):
    body = client.get("/api/clock").json()
    assert set(body) == {"now_iso", "now_label", "offset_seconds", "offset_label"}
    assert body["offset_seconds"] == 0 and body["offset_label"] == ""
    assert body["now_label"].endswith(" IST")


def test_time_travel_with_consent_rings_the_phone(client):
    save(client)
    res = client.post("/api/demo/time-travel").json()
    assert res["rang"] is True and res["hint"] is None
    assert res["jumped_to"]["label"] in {"Breakfast", "Lunch", "Dinner", "Bedtime"}
    assert res["jumped_to"]["at_label"].endswith(" IST")
    assert res["clock"]["offset_label"] != ""

    state = client.get("/api/phone/state").json()["call"]
    assert state["state"] == "ringing" and state["id"] == res["call_id"]
    assert state["language"] == "en"

    shifted = client.get("/api/clock").json()
    assert shifted["offset_seconds"] != 0 and shifted["offset_label"] != ""


def test_time_travel_publishes_events(client):
    save(client)
    queue = client.app.state.bus.subscribe()
    client.post("/api/demo/time-travel")
    types = []
    while not queue.empty():
        types.append(queue.get_nowait()["type"])
    assert "call.incoming" in types and "clock.changed" in types


def test_time_travel_without_consent_moves_the_clock_but_never_rings(client, settings):
    save(client, consent_calls=False)
    res = client.post("/api/demo/time-travel").json()
    assert res["rang"] is False and res["call_id"] is None
    assert res["hint"] == HINT
    assert res["clock"]["offset_seconds"] != 0
    assert client.get("/api/phone/state").json() == {"call": None}
    assert db_rows(settings, "SELECT * FROM calls") == []


def test_time_travel_with_no_profile_moves_the_clock_with_the_hint(client, settings):
    res = client.post("/api/demo/time-travel").json()
    assert res["rang"] is False and res["hint"] == HINT
    assert res["clock"]["offset_seconds"] != 0
    assert db_rows(settings, "SELECT * FROM calls") == []


def test_each_press_goes_to_the_next_slot(client):
    save(client)
    first = client.post("/api/demo/time-travel").json()
    second = client.post("/api/demo/time-travel").json()
    assert first["jumped_to"]["at_label"] != second["jumped_to"]["at_label"]
    assert second["clock"]["offset_seconds"] > first["clock"]["offset_seconds"]


def test_reset_clears_offset_and_calls_but_keeps_the_profile(client, settings):
    call_id = ring(client)
    client.post(f"/api/calls/{call_id}/answer")
    queue = client.app.state.bus.subscribe()

    res = client.post("/api/demo/reset")
    assert res.status_code == 200
    assert res.json()["offset_seconds"] == 0 and res.json()["offset_label"] == ""
    assert client.get("/api/clock").json()["offset_seconds"] == 0
    assert db_rows(settings, "SELECT * FROM calls") == []
    assert db_rows(settings, "SELECT * FROM call_turns") == []
    assert client.get("/api/patient").json()["patient"]["name"] == "Kamla Devi"
    types = []
    while not queue.empty():
        types.append(queue.get_nowait()["type"])
    assert "calls.reset" in types and "clock.changed" in types


def test_the_offset_survives_an_app_restart(settings):
    with TestClient(create_app(settings)) as first:
        first.post("/api/demo/time-travel")
        offset = first.get("/api/clock").json()["offset_seconds"]
    assert offset != 0
    with TestClient(create_app(settings)) as second:
        assert abs(second.get("/api/clock").json()["offset_seconds"] - offset) < 5


# ---- answer / reply / decline --------------------------------------------------


def test_answer_returns_the_english_test_line_and_logs_a_turn(client, settings):
    call_id = ring(client)
    res = client.post(f"/api/calls/{call_id}/answer")
    assert res.status_code == 200
    turn = res.json()
    assert turn["say"][0]["text"] == "Hi, I am Nadi. I am an automated call, and I am here to take care of you."
    assert turn["say"][0]["lang"] == "en"
    # Committed Bulbul audio is served once data/audio/ holds it; browser voice (None) otherwise.
    audio_url = turn["say"][0]["audio_url"]
    assert audio_url is None or audio_url.startswith("/audio/")
    assert turn["expects"] == "reply" and turn["quick_replies"] == ["OK"] and turn["ended"] is False
    assert client.get("/api/phone/state").json()["call"]["state"] == "active"
    turns = db_rows(settings, "SELECT speaker, phrase_id FROM call_turns ORDER BY seq")
    assert [(t["speaker"], t["phrase_id"]) for t in turns] == [("nadi", "test_call")]


def test_answer_uses_the_hindi_line_for_a_hindi_profile(client):
    call_id = ring(client, language="hi")
    turn = client.post(f"/api/calls/{call_id}/answer").json()
    assert turn["say"][0]["lang"] == "hi"
    assert turn["say"][0]["text"] == "नमस्ते, मैं Nadi हूँ। यह एक ऑटोमैटिक कॉल है, और मैं आपका ध्यान रखने के लिए यहाँ हूँ।"


def test_reply_ok_records_an_ack_turn_and_ends_the_call(client, settings):
    call_id = ring(client)
    client.post(f"/api/calls/{call_id}/answer")
    res = client.post(f"/api/calls/{call_id}/reply", json={"type": "choice", "value": "OK"})
    assert res.status_code == 200
    turn = res.json()
    assert turn["ended"] is True and turn["expects"] == "none"
    assert turn["received"] == {"kind": "tap", "text": "OK", "note": "Reply received"}
    patient_turn = db_rows(settings, "SELECT * FROM call_turns WHERE speaker = 'patient'")[0]
    assert (patient_turn["intent"], patient_turn["intent_source"], patient_turn["text"]) == ("ack", "tap", "OK")
    call = db_rows(settings, "SELECT * FROM calls")[0]
    assert (call["state"], call["outcome"]) == ("ended", "replied")
    assert client.get("/api/phone/state").json() == {"call": None}


def test_reply_value_outside_the_quick_replies_is_rejected(client):
    call_id = ring(client)
    client.post(f"/api/calls/{call_id}/answer")
    res = client.post(f"/api/calls/{call_id}/reply", json={"type": "choice", "value": "Taken"})
    assert res.status_code == 422
    assert client.get("/api/phone/state").json()["call"]["state"] == "active"


def test_reply_on_a_call_that_was_not_answered_is_409(client):
    call_id = ring(client)
    res = client.post(f"/api/calls/{call_id}/reply", json={"type": "choice", "value": "OK"})
    assert res.status_code == 409


def test_second_answer_is_409(client):
    call_id = ring(client)
    assert client.post(f"/api/calls/{call_id}/answer").status_code == 200
    res = client.post(f"/api/calls/{call_id}/answer")
    assert res.status_code == 409 and res.json()["detail"] == "call is no longer ringing"


def test_unknown_call_is_404(client):
    save(client)
    assert client.post("/api/calls/999/answer").status_code == 404
    assert client.post("/api/calls/999/decline").status_code == 404


def test_decline_ends_the_call_as_declined(client, settings):
    call_id = ring(client)
    queue = client.app.state.bus.subscribe()
    res = client.post(f"/api/calls/{call_id}/decline")
    assert res.status_code == 200 and res.json()["outcome"] == "declined"
    call = db_rows(settings, "SELECT * FROM calls")[0]
    assert (call["state"], call["outcome"]) == ("ended", "declined")
    assert queue.get_nowait()["type"] == "call.ended"
    assert client.get("/api/phone/state").json() == {"call": None}
    assert client.post(f"/api/calls/{call_id}/answer").status_code == 409


def test_a_call_ringing_past_the_timeout_cannot_be_answered(client, settings):
    call_id = ring(client)
    client.app.state.clock.offset_seconds += 31  # 31 s of app time pass
    res = client.post(f"/api/calls/{call_id}/answer")
    assert res.status_code == 409
    call = db_rows(settings, "SELECT * FROM calls")[0]
    assert (call["state"], call["outcome"]) == ("ended", "no_answer")


def test_phone_state_does_not_show_a_stale_ring(client):
    ring(client)
    client.app.state.clock.offset_seconds += 31
    assert client.get("/api/phone/state").json() == {"call": None}


# ---- the scheduler -------------------------------------------------------------


def test_scheduler_has_exactly_one_five_second_tick_job(tmp_path):
    settings = Settings(
        nadi_runtime_dir=tmp_path / "runtime",
        sarvam_api_key="",
        nadi_scheduler_enabled=True,
    )
    with TestClient(create_app(settings)) as c:
        jobs = c.app.state.scheduler.get_jobs()
        assert [j.id for j in jobs] == ["tick"]
        job = jobs[0]
        assert job.max_instances == 1
        assert job.coalesce is True
        assert job.trigger.interval == timedelta(seconds=5)


def test_scheduler_is_off_when_disabled(client):
    assert client.app.state.scheduler is None


# ---- the caregiver call log (PROF-03) -----------------------------------------


def test_recent_calls_is_404_without_a_profile(client):
    assert client.get("/api/calls/recent").status_code == 404


def test_recent_calls_is_403_when_caregiver_view_consent_is_off(client):
    ring(client, consent_caregiver_view=False)
    res = client.get("/api/calls/recent")
    assert res.status_code == 403
    assert res.json()["detail"] == "Caregiver view is off in the consent settings"


def test_recent_calls_lists_a_replied_call_when_consent_is_on(client):
    call_id = ring(client, consent_caregiver_view=True)
    ringing = client.get("/api/calls/recent").json()["calls"][0]
    assert ringing["outcome"] is None and ringing["reply"] is None

    client.post(f"/api/calls/{call_id}/answer")
    client.post(f"/api/calls/{call_id}/reply", json={"type": "choice", "value": "OK"})
    calls = client.get("/api/calls/recent").json()["calls"]
    assert len(calls) == 1
    row = calls[0]
    assert row["id"] == call_id and row["kind"] == "test"
    assert row["outcome"] == "replied" and row["reply"] == "OK"
    assert row["slot_label"] in {"breakfast", "lunch", "dinner", "bedtime"}
    assert row["started_label"].endswith(" IST")


def test_recent_calls_shows_declined_and_no_answer_outcomes_newest_first(client):
    first = ring(client, consent_caregiver_view=True)
    client.post(f"/api/calls/{first}/decline")
    second = client.post("/api/demo/time-travel").json()["call_id"]
    client.app.state.clock.offset_seconds += 31
    client.get("/api/phone/state")  # the stale ring is ended on read
    calls = client.get("/api/calls/recent").json()["calls"]
    assert [c["id"] for c in calls] == [second, first]
    assert [c["outcome"] for c in calls] == ["no_answer", "declined"]


def test_recent_calls_is_empty_after_reset(client):
    ring(client, consent_caregiver_view=True)
    client.post("/api/demo/reset")
    res = client.get("/api/calls/recent")
    assert res.status_code == 200 and res.json() == {"calls": []}


def test_recent_calls_is_capped_at_ten(client):
    save(client, consent_caregiver_view=True)
    for _ in range(12):
        client.post("/api/demo/time-travel")
        state = client.get("/api/phone/state").json()["call"]
        if state:
            client.post(f"/api/calls/{state['id']}/decline")
    assert len(client.get("/api/calls/recent").json()["calls"]) == 10


# ---- double submit (review WR-02) -----------------------------------------------


def _stale_active(monkeypatch):
    """Make the handler see the call as still 'active' after another request already ended it."""
    import app.api.calls as calls_module

    real = calls_module._call_row

    def stale(conn, call_id):
        row = real(conn, call_id)
        return {"id": row["id"], "state": "active", "language": row["language"]}

    monkeypatch.setattr(calls_module, "_call_row", stale)


def test_losing_the_end_race_on_a_tap_reply_is_409_with_no_duplicate_turns(client, settings, monkeypatch):
    call_id = ring(client)
    client.post(f"/api/calls/{call_id}/answer")
    assert client.post(f"/api/calls/{call_id}/reply", json={"type": "choice", "value": "OK"}).status_code == 200
    _stale_active(monkeypatch)
    res = client.post(f"/api/calls/{call_id}/reply", json={"type": "choice", "value": "OK"})
    assert res.status_code == 409
    seqs = [r["seq"] for r in db_rows(settings, "SELECT seq FROM call_turns ORDER BY seq")]
    assert seqs == [1, 2, 3]


def test_losing_the_end_race_on_a_voice_reply_is_409_with_no_duplicate_turns(client, settings, monkeypatch):
    call_id = ring(client)
    client.post(f"/api/calls/{call_id}/answer")
    files = {"audio": ("rec.webm", b"x" * 400, "audio/webm")}
    assert client.post(f"/api/calls/{call_id}/reply-voice", files=files).status_code == 200
    _stale_active(monkeypatch)
    res = client.post(f"/api/calls/{call_id}/reply-voice", files=files)
    assert res.status_code == 409
    seqs = [r["seq"] for r in db_rows(settings, "SELECT seq FROM call_turns ORDER BY seq")]
    assert seqs == [1, 2, 3]


def test_losing_the_race_publishes_no_second_call_ended_event(client, monkeypatch):
    call_id = ring(client)
    client.post(f"/api/calls/{call_id}/answer")
    published = []
    real_publish = client.app.state.bus.publish
    monkeypatch.setattr(
        client.app.state.bus, "publish", lambda kind, data: (published.append(kind), real_publish(kind, data))[1]
    )
    client.post(f"/api/calls/{call_id}/reply", json={"type": "choice", "value": "OK"})
    _stale_active(monkeypatch)
    client.post(f"/api/calls/{call_id}/reply", json={"type": "choice", "value": "OK"})
    assert published.count("call.ended") == 1


def test_call_turns_has_a_unique_call_seq_index(client, settings):
    call_id = ring(client)
    client.post(f"/api/calls/{call_id}/answer")
    conn = sqlite3.connect(settings.db_path)
    try:
        try:
            conn.execute(
                "INSERT INTO call_turns (call_id, seq, speaker, text, created_at) VALUES (?, 1, 'nadi', 'dup', 'now')",
                (call_id,),
            )
            raised = False
        except sqlite3.IntegrityError:
            raised = True
    finally:
        conn.close()
    assert raised


def test_init_db_removes_old_duplicate_turns_before_creating_the_index(tmp_path):
    from app.db.connection import init_db

    db = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE call_turns (
            id INTEGER PRIMARY KEY AUTOINCREMENT, call_id INTEGER NOT NULL, seq INTEGER NOT NULL,
            speaker TEXT NOT NULL, phrase_id TEXT, intent TEXT, intent_source TEXT, text TEXT,
            created_at TEXT NOT NULL);
        INSERT INTO call_turns (call_id, seq, speaker, text, created_at) VALUES
            (1, 2, 'patient', 'first', 't'), (1, 2, 'patient', 'second', 't'), (1, 3, 'nadi', 'x', 't');
        """
    )
    conn.commit()
    conn.close()
    init_db(db)
    conn = sqlite3.connect(db)
    try:
        rows = conn.execute("SELECT seq, text FROM call_turns ORDER BY seq").fetchall()
    finally:
        conn.close()
    assert rows == [(2, "first"), (3, "x")]
