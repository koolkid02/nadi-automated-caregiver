"""Typed medicines, typed answers and "Change something" in the chat (plan 02.1-04), through the API.

Same harness as the tracer (tests/test_setup_flow.py): demo mode, the app clock at Sat 28 Nov 2026 15:00 IST, a saved
profile with call consent, no provider called.
"""

import json

from app.db.connection import connect
from tests.test_setup_flow import calls_rows, open_chat_client, reply

TYPED_LABEL = "Typed by you, not read from a photo"
TIMES = ("time:08:00", "time:13:30", "time:20:30", "time:22:00")


def db(client):
    return connect(client.app.state.settings.db_path)


def type_in(client, text):
    return client.post("/api/chat/typed", json={"text": text})


def rows(client, sql, *args):
    conn = db(client)
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def walk_call(client, chat):
    """Answer the ringing setup call, Yes, the four suggested meal times, Yes to the plan; returns the call id."""
    call_id = chat["call"]["call_id"]
    turn = client.post(f"/api/calls/{call_id}/answer").json()
    for option in ("yes", *TIMES, "yes"):
        res = reply(client, call_id, option, turn["version"])
        assert res.status_code == 200, res.text
        turn = res.json()
    assert turn["ended"] is True
    return call_id


# -- the tracer: one typed line reaches the setup call and the saved schedule ---------------------------------


def test_one_typed_line_asks_nothing_places_the_setup_call_and_saves_the_senders_own_values(rx_open, rx_env):
    client = open_chat_client(rx_open)

    res = type_in(client, "Dolo 650 1-0-1 after food 5 days")
    assert res.status_code == 200, res.text
    chat = res.json()
    rx_id = chat["prescription_id"]
    assert chat["stage"] == "calling" and chat["call"]["placed"] is True
    assert chat["quick_replies"] == []  # nothing is in doubt: no question was asked
    sender = chat["messages"][0]
    assert sender["who"] == "sender" and sender["text"] == "Dolo 650 1-0-1 after food 5 days"
    assert sender["label"] == TYPED_LABEL  # labelled as typed, never as read from a photo
    assert all("audio_url" not in m for m in chat["messages"])
    assert not (rx_env.nadi_runtime_dir / "uploads" / f"{rx_id}.jpg").exists()  # a typed prescription has no photo

    stored = rows(client, "SELECT source, provenance_kind, status, photo_name FROM prescriptions WHERE id = ?", rx_id)
    assert stored == [{"source": "typed", "provenance_kind": "live", "status": "confirming", "photo_name": None}]
    assert [c["kind"] for c in calls_rows(client)] == ["setup"]

    walk_call(client, chat)

    meds = rows(
        client,
        "SELECT brand, strength, food, pattern_code, slots_json, duration_days, ongoing, origin, start_date, end_date "
        "FROM medicines WHERE prescription_id = ? AND active = 1",
        rx_id,
    )
    assert len(meds) == 1
    med = meds[0]
    assert (med["brand"], med["strength"], med["food"], med["pattern_code"]) == ("Dolo 650", "650", "PC", "1-0-1")
    assert (med["duration_days"], med["ongoing"], med["origin"]) == (5, 0, "caregiver")  # the sender's own, not extracted
    assert json.loads(med["slots_json"]) == [["breakfast", 1.0], ["dinner", 1.0]]
    assert (med["start_date"], med["end_date"]) == ("2026-11-28", "2026-12-02")

    # After a Yes the dose times are the meal times plus the after-food offset: 08:30 and 21:00 for the 5 days.
    groups = client.get("/api/schedule/upcoming").json()["groups"]
    assert sorted({g["time_label"] for g in groups}) == ["08:30", "21:00"]

    final = client.get("/api/chat/state").json()
    assert final["stage"] == "agreed"
    assert final["messages"][-1]["text"] == "Test Patient said yes. The medicine schedule is saved."  # no photo claim
    assert final["messages"][0]["label"] == TYPED_LABEL


def test_the_typed_text_is_bounded_and_a_message_without_a_medicine_name_is_a_422_with_the_help_line(rx_open):
    client = open_chat_client(rx_open)
    too_long = type_in(client, "Dolo 650 " * 200)
    assert too_long.status_code == 422
    assert type_in(client, "").status_code == 422
    assert client.post("/api/chat/typed", json={"text": "Dolo 650", "extra": 1}).status_code == 422

    none = type_in(client, "1-0-1 after food 5 days")
    assert none.status_code == 422
    assert none.json()["detail"] == (
        "I couldn't find a medicine name in that. Type one medicine per line, like: Dolo 650 1-0-1 after food 5 days."
    )
    assert rows(client, "SELECT COUNT(*) AS n FROM prescriptions")[0]["n"] == 0  # nothing was created


def test_typing_without_a_profile_is_a_409(client):
    assert type_in(client, "Dolo 650 1-0-1 after food 5 days").status_code == 409
