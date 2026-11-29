"""The Phase 2.1 tracer through the API (plan 02.1-02): a sample in the chat, two doubt taps, the setup call by tap, Yes.

Demo mode, the app clock at Sat 28 Nov 2026 15:00 IST, a saved profile with call consent. Everything is tapped; nothing
is spoken or typed, and no provider is called.
"""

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


def tap_call(client, call_id, option_id):
    state = client.get("/api/phone/state").json()["call"]
    return client.post(
        f"/api/calls/{call_id}/setup-reply", json={"option_id": option_id, "expected_version": state["turn"]["version"]}
    )


def to_the_call(client):
    """Sample, 650, then the next doubt's first option; returns (chat after the last doubt, the ringing call)."""
    chat = client.post("/api/chat/sample/printed")
    assert chat.status_code == 200, chat.text
    chat = chat.json()
    assert chat["stage"] == "doubts"
    chat = tap(client, chat, "strength:650")
    assert chat["stage"] == "doubts"
    return chat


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
