"""The Phase 2.1 tracer through the API (plan 02.1-02): a sample in the chat, two doubt taps, the setup call by tap, Yes.

Demo mode, the app clock at Sat 28 Nov 2026 15:00 IST, a saved profile with call consent. Everything is tapped; nothing
is spoken or typed, and no provider is called.
"""

import json

import pytest

from tests.conftest import RX_PROFILE

PLAN = "I'll call you at 7:30 for Pan 40, before breakfast; at 8:30 for Dolo 650, after breakfast; and at 21:00 for Dolo 650, after dinner."


def open_chat_client(rx_open, consent=True, language="en"):
    client = rx_open(language)
    saved = client.put("/api/patient", json={**RX_PROFILE, "language": language, "consent_calls": consent})
    assert saved.status_code == 200, saved.text
    return client


def tap(client, chat, option_id=None):
    """Tap one quick reply of the chat (the first when no id is given); returns the new chat response."""
    reply = next(r for r in chat["quick_replies"] if option_id is None or r["id"] == option_id)
    res = client.post(
        f"/api/chat/{chat['prescription_id']}/answer",
        json={"type": "choice", "value": reply["id"], "medicine_id": reply["medicine_id"], "expected_version": chat["version"]},
    )
    assert res.status_code == 200, res.text
    return res.json()


def test_the_tracer_from_chat_to_saved_schedule(rx_open, rx_env):
    client = open_chat_client(rx_open)
    queue = client.app.state.bus.subscribe()

    chat = client.post("/api/chat/sample/printed").json()
    rx_id = chat["prescription_id"]
    assert chat["stage"] == "doubts" and chat["call"] is None
    sender = chat["messages"][0]
    assert sender["who"] == "sender" and sender["label"] == "Hand-written fixture (not recorded output)"
    assert all("audio_url" not in m for m in chat["messages"])  # chat lines are text only, never voiced (D-02)
    assert (rx_env.nadi_runtime_dir / "uploads" / f"{rx_id}.jpg").is_file()

    # Only the doubtful items are asked, one at a time, by tap (D-03).
    assert [r["id"] for r in chat["quick_replies"]] == ["strength:500", "strength:650"]
    chat = tap(client, chat, "strength:650")
    assert chat["stage"] == "doubts" and chat["call"] is None
    second = chat
    chat = tap(client, chat)  # the second doubt: Pan 40
    assert second["messages"] and chat["call"] is not None
    assert chat["call"]["placed"] is True and chat["call"]["reason"] is None
    assert chat["stage"] == "calling"
    texts = [m["text"] for m in chat["messages"]]
    assert "Thank you, everything is clear." in texts
    assert any(t.startswith("Nadi is calling Test Patient now") for t in texts)

    ringing = client.get("/api/phone/state").json()["call"]
    assert ringing["state"] == "ringing" and ringing["kind"] == "setup" and ringing["id"] == chat["call"]["call_id"]
    call_id = ringing["id"]

    opened = client.post(f"/api/calls/{call_id}/answer")
    assert opened.status_code == 200, opened.text
    opened = opened.json()
    assert opened["say"][0]["phrase_id"] == "setup_open" and opened["version"] == 0
    assert [o["id"] for o in opened["options"]] == ["yes", "no", "not_now"]

    turn = opened
    for option in ("yes", "time:08:00", "time:13:30", "time:20:30", "time:22:00"):
        assert option in [o["id"] for o in turn["options"]], (option, turn["options"])
        res = client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": option, "expected_version": turn["version"]})
        assert res.status_code == 200, res.text
        turn = res.json()
        assert turn["ended"] is False and turn["state"] == "active"
    plan_say = [s["text"] for s in turn["say"]]
    assert PLAN in plan_say
    assert [o["id"] for o in turn["options"]] == ["yes", "no", "not_now"]

    # The same plan is in the chat once Nadi has told it (D-08).
    state = client.get("/api/chat/state").json()
    assert state["stage"] == "calling" and state["plan_message"]
    assert state["plan_message"] in [m["text"] for m in state["messages"]]
    assert "7:30: Pan 40, before breakfast" in state["plan_message"]
    assert client.get(f"/api/rx/{rx_id}/photo").status_code == 200  # nothing is saved before the yes

    done = client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": "yes", "expected_version": turn["version"]})
    assert done.status_code == 200, done.text
    done = done.json()
    assert done["ended"] is True and done["state"] == "ended"
    assert [s["phrase_id"] for s in done["say"]] == ["setup_agreed"]

    events = []
    while not queue.empty():
        events.append(queue.get_nowait())
    types = [e["type"] for e in events]
    assert "schedule.changed" in types and "call.ended" in types and "setup.changed" in types
    assert next(e for e in events if e["type"] == "call.ended")["data"]["outcome"] == "agreed"
    assert client.get("/api/phone/state").json() == {"call": None}

    from app.db.connection import connect

    conn = connect(rx_env.db_path)
    try:
        call = conn.execute("SELECT state, outcome, kind FROM calls WHERE id = ?", (call_id,)).fetchone()
        assert (call["state"], call["outcome"], call["kind"]) == ("ended", "agreed", "setup")
        rx = conn.execute("SELECT status, photo_deleted_at FROM prescriptions WHERE id = ?", (rx_id,)).fetchone()
        assert rx["status"] == "confirmed" and rx["photo_deleted_at"] is not None
        meds = conn.execute("SELECT brand FROM medicines WHERE prescription_id = ? AND active = 1 ORDER BY position", (rx_id,)).fetchall()
        assert [m["brand"] for m in meds] == ["Dolo 650", "Pan 40", "Combiflam"]
        patient = conn.execute("SELECT breakfast, lunch, dinner, bedtime FROM patients WHERE id = 1").fetchone()
        assert tuple(patient) == ("08:00", "13:30", "20:30", "22:00")
        setup_row = conn.execute("SELECT outcome FROM setup_calls WHERE call_id = ?", (call_id,)).fetchone()
        assert setup_row["outcome"] == "agreed"
        turns = conn.execute("SELECT speaker, intent, intent_source FROM call_turns WHERE call_id = ? ORDER BY seq", (call_id,)).fetchall()
        assert [t["speaker"] for t in turns][:3] == ["nadi", "patient", "nadi"]
        assert [t["intent"] for t in turns if t["speaker"] == "patient"][:2] == ["yes", "time:08:00"]
    finally:
        conn.close()

    upcoming = client.get("/api/schedule/upcoming").json()
    assert upcoming["groups"]
    assert client.get(f"/api/rx/{rx_id}/photo").status_code == 404
    assert not (rx_env.nadi_runtime_dir / "uploads" / f"{rx_id}.jpg").exists()
    final = client.get("/api/chat/state").json()
    assert final["stage"] == "agreed"
    assert "The medicine schedule is saved" in final["messages"][-1]["text"]


# -- Task 2: the routes refuse what they must --------------------------------------------------


def to_summary(client):
    """Sample, 650, Pan 40: the chat answer that leaves nothing open (and so tries to place the setup call)."""
    chat = client.post("/api/chat/sample/printed").json()
    chat = tap(client, chat, "strength:650")
    return tap(client, chat)  # the Pan 40 doubt: its first option


def calls_rows(client):
    from app.db.connection import connect

    conn = connect(client.app.state.settings.db_path)
    try:
        return [dict(r) for r in conn.execute("SELECT id, kind, state, outcome FROM calls ORDER BY id")]
    finally:
        conn.close()


def reply(client, call_id, option_id, version):
    return client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": option_id, "expected_version": version})


def test_no_profile_means_no_chat_and_no_call(client):
    assert client.post("/api/chat/sample/printed").status_code == 409
    assert client.get("/api/chat/state").json()["stage"] == "empty"
    assert calls_rows(client) == []


def test_without_call_consent_the_last_answer_places_no_call_until_consent_is_saved(rx_open):
    client = open_chat_client(rx_open, consent=False)
    chat = to_summary(client)
    assert chat["call"] == {"placed": False, "call_id": None, "reason": "no_consent"}
    assert chat["stage"] == "ready"
    assert any("has not said yes yet" in m["text"] for m in chat["messages"])
    assert [r["kind"] for r in chat["quick_replies"]] == ["call"]
    assert calls_rows(client) == [] and client.get("/api/phone/state").json() == {"call": None}

    # Asking again without consent still places nothing.
    again = client.post(f"/api/chat/{chat['prescription_id']}/call").json()
    assert again["call"]["reason"] == "no_consent" and calls_rows(client) == []

    saved = client.put("/api/patient", json={**RX_PROFILE, "consent_calls": True})
    assert saved.status_code == 200
    placed = client.post(f"/api/chat/{chat['prescription_id']}/call").json()
    assert placed["call"]["placed"] is True and placed["stage"] == "calling"
    ringing = client.get("/api/phone/state").json()["call"]
    assert ringing["kind"] == "setup" and ringing["state"] == "ringing"


def test_a_busy_line_and_a_second_placement_are_refused(rx_open):
    client = open_chat_client(rx_open)
    test_call = client.post("/api/demo/time-travel").json()
    assert test_call["rang"] is True
    chat = to_summary(client)
    assert chat["call"] == {"placed": False, "call_id": None, "reason": "busy"}
    assert chat["stage"] == "ready" and any("another call" in m["text"] for m in chat["messages"])
    assert [r["kind"] for r in chat["quick_replies"]] == ["call"]

    assert client.post(f"/api/calls/{test_call['call_id']}/decline").status_code == 200
    placed = client.post(f"/api/chat/{chat['prescription_id']}/call").json()
    assert placed["call"]["placed"] is True
    second = client.post(f"/api/chat/{chat['prescription_id']}/call").json()
    assert second["call"]["placed"] is False and second["call"]["reason"] == "already"
    assert second["call"]["call_id"] is None and second["stage"] == "calling"
    assert [c["kind"] for c in calls_rows(client)] == ["test", "setup"]


def test_setup_reply_only_takes_an_offered_option_at_the_current_version(rx_open):
    client = open_chat_client(rx_open)
    call_id = to_summary(client)["call"]["call_id"]
    # Ringing, not answered: a reply is refused.
    assert reply(client, call_id, "yes", 0).status_code == 409
    opened = client.post(f"/api/calls/{call_id}/answer").json()
    assert opened["version"] == 0

    assert reply(client, call_id, "time:08:00", 0).status_code == 422  # not offered at the agreement step
    assert reply(client, call_id, "make-it-up", 0).status_code == 422
    assert reply(client, call_id, "yes", 7).status_code == 409  # a stale or invented version
    assert client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": "yes"}).status_code == 422
    assert client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": "yes", "expected_version": 0, "x": 1}).status_code == 422
    assert client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": "y" * 41, "expected_version": 0}).status_code == 422
    assert reply(client, 9999, "yes", 0).status_code == 404
    # Nothing above changed the call: it is still at version 0 asking the agreement.
    again = client.get("/api/phone/state").json()["call"]["turn"]
    assert again["version"] == 0 and [o["id"] for o in again["options"]] == ["yes", "no", "not_now"]

    first = reply(client, call_id, "yes", 0)
    assert first.status_code == 200 and first.json()["version"] == 1
    assert reply(client, call_id, "yes", 0).status_code == 409  # the same tap twice

    # A meal time that was not suggested is not accepted either.
    assert reply(client, call_id, "time:03:00", 1).status_code == 422

    # A suggested time is accepted and moves the call on; an active call can no longer be declined.
    assert reply(client, call_id, "time:08:00", 1).status_code == 200
    assert client.post(f"/api/calls/{call_id}/decline").status_code == 409


def test_a_reply_to_an_ended_setup_call_is_refused(rx_open):
    client = open_chat_client(rx_open)
    call_id = to_summary(client)["call"]["call_id"]
    client.post(f"/api/calls/{call_id}/answer")
    no = reply(client, call_id, "no", 0)
    assert no.status_code == 200 and no.json()["ended"] is True
    assert reply(client, call_id, "yes", 1).status_code == 409
    row = next(c for c in calls_rows(client) if c["id"] == call_id)
    assert (row["state"], row["outcome"]) == ("ended", "not_now")  # a No is Not now (D-P6)


def test_setup_reply_on_a_phase_1_test_call_is_refused(rx_open):
    client = open_chat_client(rx_open)
    ring = client.post("/api/demo/time-travel").json()
    assert ring["rang"] is True
    client.post(f"/api/calls/{ring['call_id']}/answer")
    assert reply(client, ring["call_id"], "yes", 0).status_code == 409
    assert client.post(f"/api/calls/{ring['call_id']}/reply", json={"type": "choice", "value": "OK"}).status_code == 200


def test_the_chat_routes_refuse_a_readback_session_and_a_bad_id(rx_open):
    client = open_chat_client(rx_open)
    turn = client.post("/api/rx/sample/printed").json()  # a Phase 2 read-back session
    rx_id = turn["prescription_id"]
    body = {"type": "choice", "value": "strength:650", "medicine_id": "m1", "expected_version": turn["version"]}
    assert client.post(f"/api/chat/{rx_id}/answer", json=body).status_code == 409
    assert client.post(f"/api/chat/{rx_id}/call").status_code == 409
    assert client.get("/api/chat/state").json()["stage"] == "empty"  # the newest prescription is not a chat

    for bad in ("not-an-id", "A" * 32, "../etc", "0" * 31):
        assert client.post(f"/api/chat/{bad}/answer", json=body).status_code == 404, bad
        assert client.post(f"/api/chat/{bad}/call").status_code == 404, bad
    assert client.post(f"/api/chat/{'0' * 32}/answer", json=body).status_code == 404
    assert client.post("/api/chat/sample/not-a-sample").status_code == 404
    assert client.post(f"/api/chat/{rx_id}/answer", json={**body, "extra": 1}).status_code == 422


def test_a_reload_rebuilds_the_chat_without_moving_the_version(rx_open, rx_env):
    from app.db.connection import connect

    def stored_version(rx_id):
        conn = connect(rx_env.db_path)
        try:
            return conn.execute("SELECT version FROM prescriptions WHERE id = ?", (rx_id,)).fetchone()["version"]
        finally:
            conn.close()

    client = open_chat_client(rx_open)
    empty = client.get("/api/chat/state").json()
    assert empty["stage"] == "empty" and empty["prescription_id"] is None
    assert [m["text"] for m in empty["messages"]] == ["Send a photo of the prescription, or type the medicines."]

    chat = client.post("/api/chat/sample/printed").json()
    rx_id = chat["prescription_id"]
    for step in range(3):
        before = stored_version(rx_id)
        state = client.get("/api/chat/state").json()
        assert state == client.get("/api/chat/state").json()
        assert stored_version(rx_id) == before == chat["version"]
        assert state["stage"] == chat["stage"] and state["version"] == chat["version"]
        assert state["quick_replies"] == chat["quick_replies"]
        assert {m["id"] for m in state["messages"]} <= {m["id"] for m in chat["messages"]}
        if chat["stage"] != "doubts":
            break
        chat = tap(client, chat, "strength:650" if step == 0 else None)
    assert chat["stage"] == "calling"
    state = client.get("/api/chat/state").json()
    assert state["stage"] == "calling" and state["call"]["call_id"] == chat["call"]["call_id"]
    assert state["plan_message"] is None and state["quick_replies"] == []


def test_chat_lines_are_never_voiced_but_the_call_is(rx_open, monkeypatch):
    client = open_chat_client(rx_open)
    spoken = []
    tts = client.app.state.providers.tts
    real = tts.audio_url

    async def spy(text, lang):
        spoken.append(text)
        return await real(text, lang)

    monkeypatch.setattr(tts, "audio_url", spy)
    chat = to_summary(client)
    assert chat["call"]["placed"] is True and spoken == []
    client.get("/api/chat/state")
    assert spoken == []
    opened = client.post(f"/api/calls/{chat['call']['call_id']}/answer").json()
    assert spoken == [opened["say"][0]["text"]]


def test_a_failed_save_at_yes_ends_the_call_and_keeps_the_prescription_and_its_photo(rx_open, rx_env, monkeypatch):
    from app.db.connection import connect
    from app.rx.machine import FinaliseError

    client = open_chat_client(rx_open)
    chat = to_summary(client)
    rx_id, call_id = chat["prescription_id"], chat["call"]["call_id"]
    turn = client.post(f"/api/calls/{call_id}/answer").json()
    for option in ("yes", "time:08:00", "time:13:30", "time:20:30", "time:22:00"):
        turn = reply(client, call_id, option, turn["version"]).json()

    def boom(session, ctx):
        raise FinaliseError("no")

    monkeypatch.setattr("app.api.chat.finalise_rows", boom)
    res = reply(client, call_id, "yes", turn["version"])
    assert res.status_code == 200, res.text  # the patient is told, not shown an error
    told = res.json()
    assert told["ended"] is True and [s["phrase_id"] for s in told["say"]] == ["setup_failed"]
    assert told["say"][0]["text"].startswith("Sorry, I couldn't save the plan")

    conn = connect(rx_env.db_path)
    try:
        call = conn.execute("SELECT state, outcome FROM calls WHERE id = ?", (call_id,)).fetchone()
        assert (call["state"], call["outcome"]) == ("ended", "setup_failed")
        stored = conn.execute("SELECT state_json, outcome FROM setup_calls WHERE call_id = ?", (call_id,)).fetchone()
        assert stored["outcome"] == "setup_failed" and json.loads(stored["state_json"])["outcome"] is None  # never "agreed"
        spoken = conn.execute("SELECT phrase_id FROM call_turns WHERE call_id = ? AND speaker = 'nadi'", (call_id,)).fetchall()
        assert spoken[-1]["phrase_id"] == "setup_failed"
        rx = conn.execute("SELECT status, photo_deleted_at FROM prescriptions WHERE id = ?", (rx_id,)).fetchone()
        assert rx["status"] == "confirming" and rx["photo_deleted_at"] is None
        assert conn.execute("SELECT COUNT(*) FROM medicines").fetchone()[0] == 0
        patient = conn.execute("SELECT breakfast, lunch, dinner, bedtime FROM patients WHERE id = 1").fetchone()
        assert tuple(patient) == ("08:00", "13:30", "20:30", "22:00")  # the profile's own default times, untouched
    finally:
        conn.close()
    assert client.get(f"/api/rx/{rx_id}/photo").status_code == 200
    assert client.get("/api/schedule/upcoming").json()["groups"] == []
    status = client.get("/api/setup/status").json()
    assert status["status"] == "setup_failed" and "schedule is saved" not in status["label"]
    assert "Nothing is saved" in status["label"]
    state = client.get("/api/chat/state").json()
    assert state["stage"] == "ready" and [r["kind"] for r in state["quick_replies"]] == ["call"]
    assert state["plan_message"] is None
    assert not any("schedule is saved" in m["text"] for m in state["messages"])
