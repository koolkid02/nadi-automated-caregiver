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
    assert none.json()["detail"] == (  # no drugs.csv brand in it: the fixed small-talk line, never a medicine doubt
        "I can help with your medicines. Please send a photo of your prescription, or type the medicine names."
    )
    assert rows(client, "SELECT COUNT(*) AS n FROM prescriptions")[0]["n"] == 0  # nothing was created


def test_typing_without_a_profile_is_a_409(client):
    assert type_in(client, "Dolo 650 1-0-1 after food 5 days").status_code == 409


# -- typed answers while a doubt is open (D-03, D-10) ---------------------------------------------------------


def type_answer(client, chat, text):
    return client.post(
        f"/api/chat/{chat['prescription_id']}/answer",
        json={"type": "text", "value": text, "expected_version": chat["version"]},
    )


def stored_medicine(client, rx_id, medicine_id):
    from app.rx import store

    conn = db(client)
    try:
        session = store.load_session(conn, rx_id)
    finally:
        conn.close()
    return next(m for m in session.medicines if m.id == medicine_id)


def test_a_typed_answer_at_a_doubt_is_understood_as_an_answer_and_a_bare_yes_only_asks_again(rx_open):
    client = open_chat_client(rx_open)
    chat = client.post("/api/chat/sample/printed").json()
    rx_id = chat["prescription_id"]
    assert [r["id"] for r in chat["quick_replies"]] == ["strength:500", "strength:650"]

    again = type_answer(client, chat, "haan")  # a bare yes never settles a closed choice
    assert again.status_code == 200, again.text
    again = again.json()
    assert again["stage"] == "doubts" and again["call"] is None
    assert [r["id"] for r in again["quick_replies"]] == ["strength:500", "strength:650"]
    assert stored_medicine(client, rx_id, "m1").fields["strength"].source != "caregiver_text"

    picked = type_answer(client, again, "500 nahi 650")
    assert picked.status_code == 200, picked.text
    picked = picked.json()
    assert picked["stage"] == "doubts"
    assert {r["medicine_id"] for r in picked["quick_replies"]} == {"m2"}  # on to the next doubt: Pan 40
    strength = stored_medicine(client, rx_id, "m1").fields["strength"]
    assert (strength.value, strength.source) == ("650", "caregiver_text")
    assert rows(client, "SELECT COUNT(*) AS n FROM prescriptions")[0]["n"] == 1  # an answer is never a new prescription


def test_a_typed_answer_is_checked_like_a_tapped_one(rx_open):
    client = open_chat_client(rx_open)
    chat = client.post("/api/chat/sample/printed").json()
    assert type_answer(client, chat, "").status_code == 422
    assert client.post(
        f"/api/chat/{chat['prescription_id']}/answer", json={"type": "text", "value": "x" * 201, "expected_version": chat["version"]}
    ).status_code == 422
    stale = client.post(
        f"/api/chat/{chat['prescription_id']}/answer", json={"type": "text", "value": "650", "expected_version": chat["version"] + 5}
    )
    assert stale.status_code == 409


# -- Change something: edit, remove or add before the call (D-04) --------------------------------------------


def setup_call_ringing(client):
    """The printed sample answered to the end of its doubts: the setup call is ringing."""
    chat = client.post("/api/chat/sample/printed").json()
    from tests.test_setup_flow import tap

    chat = tap(client, chat, "strength:650")
    chat = tap(client, chat)
    assert chat["stage"] == "calling"
    return chat


def not_now(client, chat):
    """Answer the ringing setup call with Not now; returns the chat as it is then."""
    call_id = chat["call"]["call_id"]
    turn = client.post(f"/api/calls/{call_id}/answer").json()
    done = reply(client, call_id, "not_now", turn["version"])
    assert done.status_code == 200 and done.json()["ended"] is True
    state = client.get("/api/chat/state").json()
    assert state["stage"] == "not_now"
    return state


def edit(client, chat, medicine_id, fields, version=None):
    return client.post(
        f"/api/chat/{chat['prescription_id']}/medicines/{medicine_id}/edit",
        json={"fields": fields, "expected_version": chat["version"] if version is None else version},
    )


def delete(client, chat, medicine_id):
    return client.request(
        "DELETE", f"/api/chat/{chat['prescription_id']}/medicines/{medicine_id}", json={"expected_version": chat["version"]}
    )


def test_nothing_can_be_changed_while_the_setup_call_rings_or_is_in_progress(rx_open):
    client = open_chat_client(rx_open)
    chat = setup_call_ringing(client)
    assert [m["id"] for m in chat["medicines"]] == ["m1", "m2", "m3"]  # the panel's list
    version = chat["version"]

    def refused(res):
        assert res.status_code == 409, res.text
        assert res.json()["detail"] == "Wait until the call ends"

    refused(edit(client, chat, "m1", {"duration": "7"}))
    refused(delete(client, chat, "m3"))
    refused(client.post(f"/api/chat/{chat['prescription_id']}/medicines", json={"expected_version": version}))

    client.post(f"/api/calls/{chat['call']['call_id']}/answer")  # picked up: still in progress
    refused(edit(client, chat, "m1", {"duration": "7"}))
    refused(delete(client, chat, "m3"))

    state = client.get("/api/chat/state").json()
    assert state["version"] == version and state["stage"] == "calling"  # nothing moved
    assert rows(client, "SELECT COUNT(*) AS n FROM calls WHERE kind = 'setup'")[0]["n"] == 1


def test_editing_after_not_now_is_read_back_and_correct_places_a_new_setup_call(rx_open):
    client = open_chat_client(rx_open)
    chat = not_now(client, setup_call_ringing(client))

    res = edit(client, chat, "m1", {"duration": "7"})
    assert res.status_code == 200, res.text
    read_back = res.json()
    assert read_back["stage"] == "doubts" and read_back["call"] is None  # read back first: no call yet
    assert "correct" in [r["id"] for r in read_back["quick_replies"]]
    assert all("audio_url" not in m for m in read_back["messages"])
    med = stored_medicine(client, chat["prescription_id"], "m1")
    assert med.status == "pending" and med.fields["duration_days"].source == "caregiver_text"
    assert len(rows(client, "SELECT id FROM calls WHERE kind = 'setup'")) == 1

    from tests.test_setup_flow import tap

    done = tap(client, read_back, "correct")
    assert done["stage"] == "calling" and done["call"]["placed"] is True
    assert len(rows(client, "SELECT id FROM calls WHERE kind = 'setup'")) == 2  # a new setup call, the old one stays ended

    walk_call(client, done)
    dolo = rows(client, "SELECT duration_days FROM medicines WHERE prescription_id = ? AND brand = 'Dolo 650'", chat["prescription_id"])
    assert dolo == [{"duration_days": 7}]


def test_a_refused_field_is_a_422_with_its_message_and_changes_nothing(rx_open):
    client = open_chat_client(rx_open)
    chat = not_now(client, setup_call_ringing(client))
    bad = edit(client, chat, "m1", {"duration": "soon"})
    assert bad.status_code == 422
    assert "duration" in bad.json()["errors"]
    assert client.get("/api/chat/state").json()["version"] == chat["version"]
    assert edit(client, chat, "m1", {"duration": "7"}, version=chat["version"] + 3).status_code == 409


def test_remove_drops_the_medicine_from_the_plan_and_the_call_is_placed_again(rx_open):
    client = open_chat_client(rx_open)
    chat = not_now(client, setup_call_ringing(client))
    res = delete(client, chat, "m3")  # Combiflam
    assert res.status_code == 200, res.text
    after = res.json()
    assert [m["id"] for m in after["medicines"]] == ["m1", "m2"]
    assert after["stage"] == "calling" and after["call"]["placed"] is True  # nothing was open: the call again
    walk_call(client, after)
    brands = rows(client, "SELECT brand FROM medicines WHERE prescription_id = ? AND active = 1 ORDER BY position", chat["prescription_id"])
    assert [b["brand"] for b in brands] == ["Dolo 650", "Pan 40"]


def test_the_last_medicine_cannot_be_removed(rx_open):
    client = open_chat_client(rx_open, consent=False)
    chat = type_in(client, "Dolo 650 1-0-1 after food 5 days").json()
    assert chat["stage"] == "ready"
    res = delete(client, chat, "m1")
    assert res.status_code == 422
    assert res.json()["detail"] == "Keep at least one medicine. To start again, send a new prescription."
    assert [m["id"] for m in client.get("/api/chat/state").json()["medicines"]] == ["m1"]


def test_a_missed_medicine_is_added_then_filled_in_read_back_and_planned(rx_open):
    client = open_chat_client(rx_open)
    chat = not_now(client, setup_call_ringing(client))

    added = client.post(f"/api/chat/{chat['prescription_id']}/medicines", json={"expected_version": chat["version"]})
    assert added.status_code == 200, added.text
    added = added.json()
    assert added["stage"] == "doubts" and added["quick_replies"] == [] and added["edit_medicine_id"] == "m4"
    assert [m["id"] for m in added["medicines"]][-1] == "m4"

    fields = {"brand": "Dolo", "strength": "500", "pattern": "1-0-1", "duration": "3"}
    read_back = edit(client, added, "m4", fields)
    assert read_back.status_code == 200, read_back.text
    read_back = read_back.json()
    assert read_back["edit_medicine_id"] is None and "correct" in [r["id"] for r in read_back["quick_replies"]]
    assert stored_medicine(client, chat["prescription_id"], "m4").origin == "caregiver"  # labelled as added by the sender

    from tests.test_setup_flow import tap

    done = tap(client, read_back, "correct")
    assert done["stage"] == "calling"
    walk_call(client, done)
    brands = rows(
        client, "SELECT brand, origin FROM medicines WHERE prescription_id = ? AND active = 1 ORDER BY position", chat["prescription_id"]
    )
    assert [(b["brand"], b["origin"]) for b in brands][-1] == ("Dolo 500", "caregiver")
    assert len(brands) == 4


def test_the_chat_routes_for_changes_refuse_a_readback_session_and_a_bad_id(rx_open):
    client = open_chat_client(rx_open)
    rx_id = client.post("/api/rx/sample/printed").json()["prescription_id"]  # a Phase 2 read-back session
    assert client.post(f"/api/chat/{rx_id}/medicines", json={"expected_version": 0}).status_code == 409
    assert client.post(f"/api/chat/{rx_id}/medicines/m1/edit", json={"fields": {"duration": "7"}, "expected_version": 0}).status_code == 409
    assert client.post("/api/chat/not-an-id/medicines", json={"expected_version": 0}).status_code == 404


# -- pins on the served source -----------------------------------------------------------------------------


def test_the_chat_page_types_answers_and_changes_with_text_only_dom_and_the_phase_2_editor(client):
    chat_js = client.get("/static/js/chat.js").text
    confirm_js = client.get("/static/js/confirm.js").text
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML"):
        assert forbidden not in chat_js
    assert "export function editor" in confirm_js and 'import { editor } from "./confirm.js"' in chat_js
    assert "/api/chat/typed" in chat_js and 'type: "text"' in chat_js and "expected_version: current.version" in chat_js
    assert "Change something" in chat_js and "Really remove?" in chat_js and "Add a missed medicine" in chat_js
    assert "Wait until the call ends" in chat_js
    for stage in ('"doubts"', '"ready"', '"not_now"', '"no_answer"'):
        assert stage in chat_js[chat_js.index("const CHANGE_STAGES") : chat_js.index("const CHANGE_STAGES") + 140]
    assert '"calling"' not in chat_js[chat_js.index("const CHANGE_STAGES") : chat_js.index("const CHANGE_STAGES") + 140]



# -- Save schedule: the caregiver's one meal-times screen, no patient call -------------------------------------


def test_save_schedule_saves_with_the_caregivers_times_and_no_call(rx_open):
    client = open_chat_client(rx_open)
    chat = not_now(client, setup_call_ringing(client))
    assert chat["meals"] == {"breakfast": "08:00", "lunch": "13:30", "dinner": "20:30", "bedtime": "22:00"}
    calls_before = rows(client, "SELECT COUNT(*) AS n FROM calls")[0]["n"]
    times = {"breakfast": "07:30", "lunch": "13:00", "dinner": "20:00", "bedtime": "22:30"}
    res = client.post(f"/api/chat/{chat['prescription_id']}/save-schedule", json=times)
    assert res.status_code == 200, res.text
    saved = res.json()
    assert saved["stage"] == "agreed"
    assert "No call was made" in " ".join(m["text"] for m in saved["messages"])
    assert rows(client, "SELECT status FROM prescriptions")[0]["status"] == "confirmed"
    patient = rows(client, "SELECT breakfast, lunch, dinner, bedtime FROM patients WHERE id = 1")[0]
    assert patient == times
    assert rows(client, "SELECT COUNT(*) AS n FROM medicines WHERE active = 1")[0]["n"] > 0
    assert rows(client, "SELECT COUNT(*) AS n FROM calls")[0]["n"] == calls_before


def test_save_schedule_refuses_bad_or_unordered_times_and_saves_nothing(rx_open):
    client = open_chat_client(rx_open)
    chat = not_now(client, setup_call_ringing(client))
    url = f"/api/chat/{chat['prescription_id']}/save-schedule"
    ok = {"breakfast": "08:00", "lunch": "13:30", "dinner": "20:30", "bedtime": "22:00"}
    assert client.post(url, json={**ok, "lunch": "07:00"}).status_code == 422  # not in order
    assert client.post(url, json={**ok, "bedtime": "25:00"}).status_code == 422
    assert client.post(url, json={**ok, "bedtime": "late"}).status_code == 422
    assert client.post(url, json={**ok, "extra": 1}).status_code == 422
    assert rows(client, "SELECT status FROM prescriptions")[0]["status"] == "confirming"
