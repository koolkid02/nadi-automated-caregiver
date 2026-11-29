"""Re-call, missed, no response, time travel, restart and idempotency of the dose tick (plan 03-01, D-03, D-06, D-07).

Demo mode, the app clock at Sat 28 Nov 2026 15:00 IST, the printed sample agreed (Dolo 650 after dinner at 21:00 is the
first ring). Calls are answered through the API by tap; the tick is also run directly where a test needs an explicit
clock or a second app on the same database.
"""

import asyncio
import json
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from app.calls.bus import EventBus
from app.calls.orchestrator import ACTIVE_TIMEOUT, RING_TIMEOUT, SLOT_GRACE, end_call, expire_ringing, tick
from app.calls.dose_store import RECALL_AFTER
from app.clock import IST
from app.db.connection import connect
from app.db.repo import stop_calls
from app.main import create_app
from tests.conftest import RX_PROFILE
from tests.test_dose_flow import agree_setup, dose_reply, next_slot, reach_meds, rows, said
from tests.test_setup_flow import open_chat_client
from tests.test_upcoming_api import confirm_sample

DINNER_RING = datetime(2026, 11, 28, 21, 0, tzinfo=IST)


def tick_now(client, now=None):
    state = client.app.state
    return asyncio.run(
        tick(db_path=state.settings.db_path, bus=state.bus, now=now or state.clock.now(), providers=None, ref=state.ref)
    )


def slot(client) -> dict:
    [only] = rows(client, "SELECT * FROM dose_slots")
    return only


def dose_calls(client) -> list[dict]:
    return rows(client, "SELECT * FROM calls WHERE kind = 'dose' ORDER BY id")


def when(value: str) -> datetime:
    return datetime.fromisoformat(value)


def first_call_not_yet(client) -> tuple[int, dict]:
    ring = next_slot(client)
    turn = reach_meds(client, ring["call_id"])
    assert dose_reply(client, ring["call_id"], "not_yet", turn["version"]).status_code == 200
    return ring["call_id"], turn


# -- Not yet: one re-call, and Next slot lands on it ----------------------------------------------


def test_not_yet_gets_one_recall_15_minutes_later_and_next_slot_lands_on_it(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    first_id, _ = first_call_not_yet(client)

    waiting = slot(client)
    ended = rows(client, f"SELECT ended_at, outcome FROM calls WHERE id = {first_id}")[0]
    assert ended["outcome"] == "not_yet" and waiting["status"] == "waiting"
    assert when(waiting["recall_at"]) == when(ended["ended_at"]) + RECALL_AFTER

    jump = next_slot(client)
    assert jump["jumped_to"]["label"] == "Re-call" and jump["rang"] is True
    assert client.app.state.clock.now() >= when(waiting["recall_at"]) + timedelta(seconds=1)
    second_id = jump["call_id"]
    second = rows(client, f"SELECT attempt_no, group_id, slot_at, slot_label FROM calls WHERE id = {second_id}")[0]
    assert (second["attempt_no"], second["group_id"], second["slot_at"], second["slot_label"]) == (2, waiting["id"], None, "after dinner")

    turn = reach_meds(client, second_id)
    assert turn["say"][0]["phrase_id"] == "dose_recall_open"
    assert said(turn) == "This is Nadi again. Have you taken your medicines now: Dolo 650, one tablet, after dinner?"
    assert dose_reply(client, second_id, "taken", turn["version"]).status_code == 200
    assert slot(client)["status"] == "taken" and len(dose_calls(client)) == 2


# -- two attempts without Taken: Missed or No response ---------------------------------------------


def test_declined_on_both_attempts_is_no_response(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    first = next_slot(client)
    assert client.post(f"/api/calls/{first['call_id']}/decline").status_code == 200
    assert slot(client)["status"] == "waiting"  # a decline counts like Not yet: it gets the one re-call
    again = next_slot(client)
    assert again["jumped_to"]["label"] == "Re-call" and again["rang"] is True
    assert client.post(f"/api/calls/{again['call_id']}/decline").status_code == 200
    assert slot(client)["status"] == "no_response"
    assert tick_now(client).reason in ("no_due_slot", "calls_stopped")
    assert len(dose_calls(client)) == 2


def test_a_ring_nobody_answers_twice_is_no_response(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    assert next_slot(client)["rang"] is True
    missed = next_slot(client)  # lands on the ring timeout, not on the next meal
    assert missed["jumped_to"]["label"] == "Missed call" and missed["rang"] is False
    assert slot(client)["status"] == "waiting"
    again = next_slot(client)
    assert again["jumped_to"]["label"] == "Re-call" and again["rang"] is True
    assert next_slot(client)["jumped_to"]["label"] == "Missed call"
    assert slot(client)["status"] == "no_response"
    assert [c["outcome"] for c in dose_calls(client)] == ["no_answer", "no_answer"]


def test_not_yet_on_both_attempts_is_missed_and_the_second_says_the_final_goodbye(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    first_call_not_yet(client)
    jump = next_slot(client)
    turn = reach_meds(client, jump["call_id"])
    done = dose_reply(client, jump["call_id"], "not_yet", turn["version"]).json()
    assert done["say"][0]["phrase_id"] == "dose_not_yet_final"
    assert said(done) == "Okay. Please take them when you can. Goodbye."
    assert slot(client)["status"] == "missed"
    assert [c["outcome"] for c in dose_calls(client)] == ["not_yet", "not_yet"]


def test_an_outcome_other_than_taken_or_stopped_follows_the_same_rule(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    state = client.app.state
    for attempt in (1, 2):
        ring = next_slot(client)
        assert ring["rang"] is True
        reach_meds(client, ring["call_id"])
        conn = connect(state.settings.db_path)
        try:
            assert end_call(conn, ring["call_id"], "warning", state.clock.now(), ("active",))
            conn.execute(
                "INSERT INTO call_turns (call_id, seq, speaker, intent, intent_source, created_at) "
                "VALUES (?, (SELECT MAX(seq) + 1 FROM call_turns WHERE call_id = ?), 'patient', 'warning', 'stt', ?)",
                (ring["call_id"], ring["call_id"], state.clock.now().isoformat(timespec="microseconds")),
            )
            conn.commit()
        finally:
            conn.close()
        tick_now(client)
        assert slot(client)["status"] == ("waiting" if attempt == 1 else "missed")


def test_next_slot_while_a_dose_call_rings_lands_on_its_timeout_then_on_the_recall(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    ring = next_slot(client)
    created = when(rows(client, f"SELECT created_at FROM calls WHERE id = {ring['call_id']}")[0]["created_at"])

    jump = next_slot(client)
    assert jump["jumped_to"]["label"] == "Missed call" and jump["rang"] is False
    landed = client.app.state.clock.now() - created
    assert RING_TIMEOUT + timedelta(seconds=1) <= landed < RING_TIMEOUT + timedelta(seconds=5)  # +31 s, not the next meal
    assert rows(client, f"SELECT state, outcome FROM calls WHERE id = {ring['call_id']}") == [{"state": "ended", "outcome": "no_answer"}]
    assert slot(client)["status"] == "waiting"

    recall = next_slot(client)
    assert recall["jumped_to"]["label"] == "Re-call" and recall["rang"] is True
    assert rows(client, f"SELECT attempt_no FROM calls WHERE id = {recall['call_id']}") == [{"attempt_no": 2}]


# -- two ring groups at one instant ----------------------------------------------------------------


def test_two_ring_groups_at_the_same_instant_both_ring_one_after_the_other(rx_open, rx_walk):
    client = open_chat_client(rx_open)
    saved = client.put(
        "/api/patient",
        json={
            **RX_PROFILE,
            "consent_calls": True,
            "consent_caregiver_view": True,
            "meal_times": {"breakfast": "08:00", "lunch": "13:30", "dinner": "20:30", "bedtime": "21:00"},
        },
    )
    assert saved.status_code == 200, saved.text
    confirm_sample(client, rx_walk, "neat")  # Glycomet 500 after dinner (20:30 + 30), Atorva 10 at bedtime (21:00)

    first = next_slot(client)
    assert first["rang"] is True
    assert tick_now(client).reason == "busy"  # the second group waits for the line
    assert client.post(f"/api/calls/{first['call_id']}/decline").status_code == 200
    second = tick_now(client)
    assert second.rang is True and second.call_id != first["call_id"]
    labels = [c["slot_label"] for c in dose_calls(client)]
    assert sorted(labels) == ["after dinner", "at bedtime"]
    assert client.post(f"/api/calls/{second.call_id}/decline").status_code == 200
    assert tick_now(client).rang is False  # each group rang once; their re-calls are 15 minutes away
    assert len(rows(client, "SELECT * FROM dose_slots")) == 2
    assert len(dose_calls(client)) == 2


# -- idempotency and restart -----------------------------------------------------------------------


def test_repeated_ticks_never_add_a_second_row_for_the_same_attempt(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    client.app.state.clock.jump_to(DINNER_RING + timedelta(seconds=1))
    first = tick_now(client)
    assert first.rang is True
    for offset in (1, 2, 5):
        assert tick_now(client, DINNER_RING + timedelta(seconds=1 + offset)).rang is False
    assert client.post(f"/api/calls/{first.call_id}/decline").status_code == 200
    assert tick_now(client).rang is False  # the group has its row; the re-call is not due yet
    assert len(rows(client, "SELECT * FROM dose_slots")) == 1
    pairs = rows(client, "SELECT group_id, attempt_no FROM calls WHERE kind = 'dose'")
    assert pairs == [{"group_id": slot(client)["id"], "attempt_no": 1}]


def test_a_restart_between_ring_and_answer_leaves_the_same_call_ringing(rx_open, rx_env):
    client = open_chat_client(rx_open)
    agree_setup(client)
    ring = next_slot(client)
    before = client.get("/api/phone/state").json()["call"]
    assert before["id"] == ring["call_id"] and before["state"] == "ringing"

    with TestClient(create_app(rx_env)) as restarted:  # a second app on the same database: the clock offset is persisted
        assert tick_now(restarted).rang is False
        assert len(dose_calls(restarted)) == 1 and len(rows(restarted, "SELECT * FROM dose_slots")) == 1
        again = restarted.get("/api/phone/state").json()["call"]
        assert again["id"] == ring["call_id"] and again["kind"] == "dose" and again["state"] == "ringing"
        turn = reach_meds(restarted, ring["call_id"])
        assert dose_reply(restarted, ring["call_id"], "taken", turn["version"]).status_code == 200
        assert rows(restarted, "SELECT status FROM dose_slots") == [{"status": "taken"}]


# -- boundaries ------------------------------------------------------------------------------------


def test_a_recall_whose_window_passed_while_the_app_was_down_is_never_rung_late(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    first_call_not_yet(client)
    waiting = slot(client)
    client.app.state.clock.jump_to(when(waiting["recall_at"]) + SLOT_GRACE + timedelta(seconds=1))
    result = tick_now(client)
    assert result.rang is False
    assert slot(client)["status"] == "missed"  # someone answered the first call, so Missed, not No response
    assert len(dose_calls(client)) == 1


def test_a_schedule_saved_after_a_ring_time_never_rings_that_group(rx_open):
    client = open_chat_client(rx_open)
    client.app.state.clock.jump_to(datetime(2026, 11, 28, 8, 35, tzinfo=IST))
    agree_setup(client)  # saved at 08:35: Sat's 08:30 after-breakfast group is already behind it
    result = tick_now(client)
    assert (result.rang, result.reason) == (False, "no_due_slot")
    assert rows(client, "SELECT * FROM dose_slots") == [] and dose_calls(client) == []
    jump = next_slot(client)
    assert jump["jumped_to"]["label"] == "After dinner"  # never Sat's 08:30
    assert jump["rang"] is True


def test_while_calls_are_stopped_a_waiting_slot_becomes_stopped(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    first_call_not_yet(client)
    assert slot(client)["status"] == "waiting"
    conn = connect(client.app.state.settings.db_path)
    try:
        stop_calls(conn, "patient_stop", None, client.app.state.clock.now().isoformat(timespec="microseconds"))
        conn.commit()
    finally:
        conn.close()
    assert tick_now(client).reason == "calls_stopped"
    assert slot(client)["status"] == "stopped"


def test_an_active_call_is_abandoned_five_minutes_after_its_last_turn_not_its_answer(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    ring = next_slot(client)
    reach_meds(client, ring["call_id"])
    call = rows(client, f"SELECT answered_at FROM calls WHERE id = {ring['call_id']}")[0]
    answered = when(call["answered_at"])
    last = answered + timedelta(minutes=4)
    conn = connect(client.app.state.settings.db_path)
    bus = EventBus()
    try:
        conn.execute(
            "INSERT INTO call_turns (call_id, seq, speaker, intent, intent_source, created_at) "
            "VALUES (?, (SELECT MAX(seq) + 1 FROM call_turns WHERE call_id = ?), 'patient', 'unclear', 'tap', ?)",
            (ring["call_id"], ring["call_id"], last.isoformat(timespec="microseconds")),
        )
        conn.commit()
        assert expire_ringing(conn, bus, answered + timedelta(minutes=6)) == []  # 2 minutes after the last turn
        assert expire_ringing(conn, bus, last + ACTIVE_TIMEOUT) == []  # exactly 5 minutes: not yet
        assert expire_ringing(conn, bus, last + ACTIVE_TIMEOUT + timedelta(seconds=1)) == [ring["call_id"]]
    finally:
        conn.close()
    assert rows(client, f"SELECT outcome FROM calls WHERE id = {ring['call_id']}") == [{"outcome": "abandoned"}]


def test_demo_reset_clears_dose_records_and_keeps_the_profile_and_the_schedule(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    first_call_not_yet(client)
    assert rows(client, "SELECT * FROM dose_slots")
    assert client.post("/api/demo/reset").status_code == 200
    assert rows(client, "SELECT * FROM dose_slots") == []
    assert rows(client, "SELECT * FROM calls") == [] and rows(client, "SELECT * FROM call_turns") == []
    assert client.get("/api/patient").json()["patient"]["name"] == RX_PROFILE["name"]
    active = rows(client, "SELECT brand FROM medicines WHERE active = 1")
    assert {r["brand"] for r in active} >= {"Dolo 650", "Pan 40"}
    assert json.loads(json.dumps(active))  # the saved schedule is untouched
