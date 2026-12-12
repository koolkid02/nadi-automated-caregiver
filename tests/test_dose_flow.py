"""The dose-call tracer through the API (plan 03-01): setup agreed, Next slot rings, Nadi names the medicines, Taken is recorded.

Demo mode, the app clock at Sat 28 Nov 2026 15:00 IST. Everything is tapped; no provider is called. The helpers
agree_setup and reach_meds are what every dose test in this phase uses: reach_meds is the one place that knows how to get
from a ringing call to the turn that asks "Have you taken them?" (plan 03-05 extends it past the meal question).
"""

from pathlib import Path

import pytest

from app.calls import dose
from app.db.connection import connect
from app.refdata.loader import get_reference_data
from app.rx.readback import when_label
from app.schedule.engine import RingGroup
from tests.conftest import RX_PROFILE
from tests.test_setup_flow import open_chat_client, tap


def agree_setup(client) -> dict:
    """The printed sample through the chat and the setup call, agreed at the profile times; returns the saved plan state.

    Leaves the printed sample's schedule saved (Pan 40 before breakfast 07:30, Dolo 650 after breakfast 08:30 and after
    dinner 21:00) and the caregiver-view consent on, with the app clock where the test put it.
    """
    language = client.get("/api/patient").json()["patient"]["language"]
    saved = client.put(
        "/api/patient", json={**RX_PROFILE, "language": language, "consent_calls": True, "consent_caregiver_view": True}
    )
    assert saved.status_code == 200, saved.text
    chat = client.post("/api/chat/sample/printed").json()
    chat = tap(client, chat, "strength:650")
    chat = tap(client, chat)  # the Pan 40 doubt
    assert chat["call"]["placed"] is True, chat["call"]
    call_id = chat["call"]["call_id"]
    turn = client.post(f"/api/calls/{call_id}/answer").json()
    for option in ("yes", "time:08:00", "time:13:30", "time:20:30", "time:22:00", "yes"):
        assert option in [o["id"] for o in turn["options"]], (option, turn["options"])
        res = client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": option, "expected_version": turn["version"]})
        assert res.status_code == 200, res.text
        turn = res.json()
    assert turn["ended"] is True
    return {"setup_call_id": call_id}


def reach_meds(client, call_id: int) -> dict:
    """Answer the ringing dose call and return the turn that asks "Have you taken them?" (the one offering Taken / Not yet).

    An after-food meal call (plan 03-05, D-P5) first asks "Did you have your dinner?": this helper taps Eaten and then Skip
    (quoting each turn's version) to get past it. Quote the returned turn's version as expected_version; never a literal 0.
    """
    res = client.post(f"/api/calls/{call_id}/answer")
    assert res.status_code == 200, res.text
    turn = res.json()
    if [o["id"] for o in turn["options"]] == ["eaten", "not_eaten"]:
        turn = _tap(client, call_id, "eaten", turn["version"])
    if [o["id"] for o in turn["options"]] == ["skip"]:
        turn = _tap(client, call_id, "skip", turn["version"])
    assert [o["id"] for o in turn["options"]] == ["taken", "not_yet"], turn["options"]
    return turn


def _tap(client, call_id: int, option_id: str, version: int) -> dict:
    res = client.post(f"/api/calls/{call_id}/dose-reply", json={"option_id": option_id, "expected_version": version})
    assert res.status_code == 200, res.text
    return res.json()


def dose_reply(client, call_id: int, option_id: str, version: int):
    return client.post(f"/api/calls/{call_id}/dose-reply", json={"option_id": option_id, "expected_version": version})


def next_slot(client) -> dict:
    res = client.post("/api/demo/time-travel")
    assert res.status_code == 200, res.text
    return res.json()


def rows(client, sql: str) -> list[dict]:
    conn = connect(client.app.state.settings.db_path)
    try:
        return [dict(r) for r in conn.execute(sql)]
    finally:
        conn.close()


def said(turn: dict) -> str:
    return " ".join(s["text"] for s in turn["say"])


# -- (a) the tracer ---------------------------------------------------------------------------------


def test_next_slot_rings_a_dose_call_that_names_the_medicines_and_taken_is_recorded(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)

    ring = next_slot(client)
    assert ring["rang"] is True
    assert ring["jumped_to"] == {"label": "After dinner", "at_label": "Sat 21:00 IST"}
    state = client.get("/api/phone/state").json()["call"]
    assert state["kind"] == "dose" and state["state"] == "ringing" and state["slot_label"] == "after dinner"
    assert state["id"] == ring["call_id"]

    turn = reach_meds(client, ring["call_id"])
    text = said(turn)
    # Plan 03-05 (D-P5): an after-food meal call asks about the meal first, so the medicine line is dose_meds.
    assert text == "Did you take your after-dinner medicines? Dolo 650, one tablet"
    assert turn["say"][0]["phrase_id"] == "dose_meal_meds"
    assert turn["version"] == 1 and turn["ended"] is False and turn["state"] == "active"  # Eaten

    queue = client.app.state.bus.subscribe()
    done = dose_reply(client, ring["call_id"], "taken", turn["version"])
    assert done.status_code == 200, done.text
    done = done.json()
    assert done["ended"] is True and done["state"] == "ended" and done["expects"] == "none" and done["options"] == []
    assert said(done) == "Thank you. Good night!"  # after dinner is the last call of the day

    call = rows(client, f"SELECT state, outcome, kind, attempt_no FROM calls WHERE id = {ring['call_id']}")[0]
    assert (call["state"], call["outcome"], call["kind"], call["attempt_no"]) == ("ended", "taken", "dose", 1)
    slots = rows(client, "SELECT status, settled_at FROM dose_slots")
    assert len(slots) == 1 and slots[0]["status"] == "taken" and slots[0]["settled_at"]
    turns = rows(client, f"SELECT speaker, intent, intent_source, text FROM call_turns WHERE call_id = {ring['call_id']} ORDER BY seq")
    assert [t["speaker"] for t in turns] == ["nadi", "nadi", "patient", "nadi", "patient", "nadi"]  # the greeting and the meal question are two rows
    assert (turns[4]["intent"], turns[4]["intent_source"], turns[4]["text"]) == ("taken", "tap", "Taken")

    # Commit first, publish second: the call ends, then the slot change is told.
    types = []
    while not queue.empty():
        types.append(queue.get_nowait()["type"])
    assert types == ["call.ended", "dose.changed"]
    assert client.get("/api/phone/state").json() == {"call": None}


# -- (b) what the route refuses ---------------------------------------------------------------------


def test_dose_reply_takes_one_offered_option_at_the_current_version_once(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    ring = next_slot(client)
    call_id = ring["call_id"]

    # Ringing, not answered: refused.
    assert dose_reply(client, call_id, "taken", 0).status_code == 409
    turn = reach_meds(client, call_id)

    assert dose_reply(client, call_id, "yes", turn["version"]).status_code == 422  # not an option of this call
    assert dose_reply(client, call_id, "make-it-up", turn["version"]).status_code == 422
    assert dose_reply(client, call_id, "taken", turn["version"] + 5).status_code == 409  # a stale or invented version
    assert client.post(f"/api/calls/{call_id}/dose-reply", json={"option_id": "taken"}).status_code == 422
    body = {"option_id": "taken", "expected_version": turn["version"], "x": 1}
    assert client.post(f"/api/calls/{call_id}/dose-reply", json=body).status_code == 422
    assert client.post(f"/api/calls/{call_id}/dose-reply", json={"option_id": "t" * 21, "expected_version": 0}).status_code == 422
    assert dose_reply(client, 9999, "taken", 0).status_code == 404
    # Nothing above changed the call or the slot.
    assert rows(client, "SELECT status FROM dose_slots") == [{"status": "calling"}]
    assert client.get("/api/phone/state").json()["call"]["state"] == "active"

    assert dose_reply(client, call_id, "taken", turn["version"]).status_code == 200
    assert dose_reply(client, call_id, "taken", turn["version"]).status_code == 409  # a second tap
    assert dose_reply(client, call_id, "taken", turn["version"] + 1).status_code == 409
    assert rows(client, "SELECT status FROM dose_slots") == [{"status": "taken"}]
    assert rows(client, "SELECT COUNT(*) AS n FROM call_turns WHERE speaker = 'patient'")[0]["n"] >= 1
    assert rows(client, f"SELECT COUNT(*) AS n FROM call_turns WHERE call_id = {call_id} AND speaker = 'patient' AND intent = 'taken'")[0]["n"] == 1


def test_dose_reply_on_a_test_call_is_refused(rx_open):
    client = open_chat_client(rx_open)
    ring = next_slot(client)  # no schedule: the Phase 1 test call
    assert ring["rang"] is True
    call_id = ring["call_id"]
    assert client.post(f"/api/calls/{call_id}/answer").status_code == 200
    assert dose_reply(client, call_id, "taken", 0).status_code == 409
    assert rows(client, f"SELECT state, outcome FROM calls WHERE id = {call_id}") == [{"state": "active", "outcome": None}]
    assert rows(client, "SELECT * FROM dose_slots") == []


def test_not_yet_is_never_recorded_as_taken(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    ring = next_slot(client)
    turn = reach_meds(client, ring["call_id"])
    done = dose_reply(client, ring["call_id"], "not_yet", turn["version"]).json()
    assert said(done) == "Okay, I'll call you again in 15 minutes."
    assert rows(client, f"SELECT outcome FROM calls WHERE id = {ring['call_id']}") == [{"outcome": "not_yet"}]
    assert "taken" not in {r["status"] for r in rows(client, "SELECT status FROM dose_slots")}


# -- (c) Hindi --------------------------------------------------------------------------------------


def test_a_hindi_profile_hears_the_hindi_medicine_line_and_sees_the_hindi_taps(rx_open):
    client = open_chat_client(rx_open, language="hi")
    agree_setup(client)
    ring = next_slot(client)
    assert ring["rang"] is True
    turn = reach_meds(client, ring["call_id"])
    text = said(turn)
    assert "Dolo 650" in text and "एक गोली" in text and "रात के खाने के बाद" in text
    assert [o["label"] for o in turn["options"]] == ["ले ली", "अभी नहीं"]
    assert all(s["lang"] == "hi" for s in turn["say"])
    done = dose_reply(client, ring["call_id"], "taken", turn["version"]).json()
    assert said(done) == "धन्यवाद। शुभ रात्रि!"  # the after-dinner call is the last of the day


# -- (d) the test call is retired once a schedule exists -------------------------------------------


def test_the_test_call_rings_without_a_schedule_and_never_once_one_exists(rx_open):
    client = open_chat_client(rx_open)
    first = next_slot(client)
    assert first["rang"] is True
    assert rows(client, f"SELECT kind FROM calls WHERE id = {first['call_id']}") == [{"kind": "test"}]
    assert client.post(f"/api/calls/{first['call_id']}/decline").status_code == 200

    agree_setup(client)
    for _ in range(4):
        step = next_slot(client)
        if step["rang"]:
            assert client.post(f"/api/calls/{step['call_id']}/decline").status_code == 200
    kinds = [r["kind"] for r in rows(client, "SELECT kind FROM calls ORDER BY id")]
    assert kinds.count("test") == 1  # only the one rung before the schedule was saved
    assert "dose" in kinds


# -- (e) the pure opening line ---------------------------------------------------------------------


def test_the_opening_for_an_after_food_group_says_dose_open_on_the_first_call():
    ref = get_reference_data(Path("data"))
    items = [dose.DoseItem(name="Dolo 650", count=1.0, form="tablet", food="PC", matched_brand="Dolo 650")]
    first = dose.opening(items, "dinner", "after", 1, "en", ref)
    assert [s.phrase_id for s in first] == ["dose_open"]
    assert first[0].text.endswith("Have you taken them?")
    again = dose.opening(items, "dinner", "after", 2, "en", ref)
    assert [s.phrase_id for s in again] == ["dose_recall_open"]
    assert "Dolo 650, one tablet, after dinner" in again[0].text
    two = dose.opening(
        [dose.DoseItem(name="Pan 40", count=1.0, form="tablet"), dose.DoseItem(name="Dolo 650", count=2.0, form="tablet")],
        "breakfast",
        "before",
        1,
        "en",
        ref,
    )
    assert "Pan 40, one tablet and Dolo 650, two tablets, before breakfast" in two[0].text
    assert dose.slot_label("bedtime", "at") == when_label("bedtime", "at") == "at bedtime"


def test_dose_names_are_slot_values_never_template_text():
    ref = get_reference_data(Path("data"))
    nasty = dose.DoseItem(name="{when} {items}", count=1.0, form="tablet")
    text = dose.opening([nasty], "dinner", "after", 1, "en", ref)[0].text
    assert "{when} {items}, one tablet, after dinner" in text


def test_group_items_snapshot_the_food_and_matched_brand():
    from datetime import date, datetime

    from app.clock import IST

    group = RingGroup(date(2026, 11, 28), "dinner", "after", datetime(2026, 11, 28, 21, 0, tzinfo=IST), (("7", 1.0),))
    row = {"matched_brand": None, "brand": "Dolo", "form": "capsule", "food": "PC"}
    [item] = dose.items_for_group(group, {"7": row})
    assert (item.name, item.count, item.form, item.food, item.matched_brand) == ("Dolo", 1.0, "capsule", "PC", None)
    assert pytest.approx(item.count) == 1.0
