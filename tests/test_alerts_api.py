"""One alert per incident, consent per alert kind and a safe Acknowledge (plan 03-03, ESC-02, DASH-03, D-03, D-09, D-P1, D-P6).

Misses are made at the SQL level for speed (a dose_slots row in 'calling' plus an ended dose call for attempt 2, then
dose_store.settle with the real ReferenceData); tests/test_dose_escalation.py proves the same path through the API. Warning,
stop_calls and an old setup_refused alert are inserted with repo.add_alert (plan 03-02 owns the routes that write the first
two). Alerts are asserted by kind, never by a total count across kinds.
"""

from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from app.calls import dose_store
from app.calls.dose_store import MISSED_INCIDENT_KEY
from app.clock import IST
from app.db.connection import connect
from app.db.repo import add_alert
from app.main import create_app
from tests.conftest import RX_PROFILE
from tests.test_dose_escalation import miss_by_decline, missed_alerts
from tests.test_dose_flow import agree_setup, next_slot, rows
from tests.test_dose_tick import DINNER_RING, tick_now
from tests.test_setup_flow import open_chat_client

BASE = datetime(2026, 11, 28, 6, 0, tzinfo=IST)


def with_profile(client, view: bool = True) -> None:
    saved = client.put("/api/patient", json={**RX_PROFILE, "consent_calls": True, "consent_caregiver_view": view})
    assert saved.status_code == 200, saved.text


def db(client):
    return connect(client.app.state.settings.db_path)


def put_alert(client, kind: str, message: str, at: str) -> int:
    conn = db(client)
    try:
        alert_id = add_alert(conn, kind, message, at)
        conn.commit()
    finally:
        conn.close()
    return alert_id


def add_slot(client, n: int, outcome: str | None = "declined", status: str = "calling", attempt: int = 2) -> int:
    """Ring group number n (n hours after 06:00 IST): 'calling' with an ended dose call, or inserted at `status` directly."""
    now = client.app.state.clock.now()
    ring = BASE + timedelta(hours=n)
    conn = db(client)
    try:
        slot_id = conn.execute(
            "INSERT INTO dose_slots (patient_id, group_key, day, meal, phase, ring_at, items_json, status, created_at) "
            "VALUES (1, ?, ?, 'dinner', 'after', ?, '[]', ?, ?)",
            (f"test|{n}", ring.date().isoformat(), dose_store._iso(ring), status, dose_store._iso(now)),
        ).lastrowid
        if status == "calling":
            conn.execute(
                "INSERT INTO calls (patient_id, kind, slot_label, group_id, attempt_no, language, state, outcome, created_at, ended_at) "
                "VALUES (1, 'dose', 'after dinner', ?, ?, 'en', 'ended', ?, ?, ?)",
                (slot_id, attempt, outcome, dose_store._iso(now), dose_store._iso(now)),
            )
        conn.commit()
    finally:
        conn.close()
    return slot_id


def settle_now(client) -> list:
    state = client.app.state
    conn = db(client)
    try:
        events = dose_store.settle(conn, state.clock.now(), state.ref)
        conn.commit()
    finally:
        conn.close()
    return events


def miss(client, n: int) -> list:
    add_slot(client, n, "declined")
    return settle_now(client)


def taken(client, n: int) -> list:
    add_slot(client, n, "taken", attempt=1)
    return settle_now(client)


def incident(client) -> list[dict]:
    return rows(client, f"SELECT value FROM app_state WHERE key = '{MISSED_INCIDENT_KEY}'")


def kinds(client, *kind: str) -> list[dict]:
    marks = ",".join("?" for _ in kind)
    conn = db(client)
    try:
        return [dict(r) for r in conn.execute(f"SELECT * FROM alerts WHERE kind IN ({marks}) ORDER BY id", kind)]
    finally:
        conn.close()


# -- one alert per incident ---------------------------------------------------------------------------------------


def test_miss_miss_is_one_alert_a_third_miss_adds_none_and_a_taken_opens_a_new_incident(rx_open):
    client = rx_open()
    with_profile(client)
    assert miss(client, 1) == [("dose.changed", {"slot_id": 1, "status": "no_response"})] and missed_alerts(client) == []
    miss(client, 2)
    assert len(missed_alerts(client)) == 1 and len(incident(client)) == 1
    miss(client, 3)
    assert len(missed_alerts(client)) == 1  # a third miss in the same incident
    taken(client, 4)
    assert incident(client) == []  # the next Taken closes the incident
    miss(client, 5)
    assert len(missed_alerts(client)) == 1
    miss(client, 6)
    assert len(missed_alerts(client)) == 2


def test_a_restart_between_the_second_and_third_miss_adds_no_second_alert(rx_open, rx_env):
    client = rx_open()
    with_profile(client)
    miss(client, 1)
    miss(client, 2)
    assert len(missed_alerts(client)) == 1
    with TestClient(create_app(rx_env)) as restarted:
        miss(restarted, 3)
        assert len(missed_alerts(restarted)) == 1


def test_settling_again_with_nothing_new_adds_no_alert_and_no_event(rx_open):
    client = rx_open()
    with_profile(client)
    miss(client, 1)
    assert [e for e in miss(client, 2) if e[0] == "alert.created"] != []
    assert settle_now(client) == []
    assert settle_now(client) == []
    assert len(missed_alerts(client)) == 1


def test_a_stopped_slot_between_two_misses_is_ignored(rx_open):
    client = rx_open()
    with_profile(client)
    miss(client, 1)
    add_slot(client, 2, None, status="stopped")
    miss(client, 3)
    assert len(missed_alerts(client)) == 1


def test_a_recall_that_ends_after_the_next_group_rang_still_counts_in_ring_time_order(rx_open):
    client = rx_open()
    with_profile(client)
    older = add_slot(client, 1, "declined", attempt=1)  # its first call ended: settle moves it to waiting, not finished
    miss(client, 2)  # the newer group is missed first
    assert missed_alerts(client) == []
    assert rows(client, f"SELECT status FROM dose_slots WHERE id = {older}") == [{"status": "waiting"}]
    conn = db(client)
    try:
        # What placing the re-call does: waiting -> calling, plus the attempt-2 call row (here ended at once).
        conn.execute("UPDATE dose_slots SET status = 'calling' WHERE id = ? AND status = 'waiting'", (older,))
        conn.execute(
            "INSERT INTO calls (patient_id, kind, slot_label, group_id, attempt_no, language, state, outcome, created_at, ended_at) "
            "VALUES (1, 'dose', 'after dinner', ?, 2, 'en', 'ended', 'declined', ?, ?)",
            (older, "2026-11-28T09:30:00.000000+00:00", "2026-11-28T09:31:00.000000+00:00"),
        )
        conn.commit()
    finally:
        conn.close()
    settle_now(client)  # the older group's re-call finishes last
    assert len(missed_alerts(client)) == 1


def test_acknowledging_does_not_close_the_incident(rx_open):
    client = rx_open()
    with_profile(client)
    miss(client, 1)
    miss(client, 2)
    [alert] = missed_alerts(client)
    assert client.post(f"/api/alerts/{alert['id']}/acknowledge").status_code == 200
    assert len(incident(client)) == 1
    miss(client, 3)
    assert len(missed_alerts(client)) == 1


# -- consent per alert kind ---------------------------------------------------------------------------------------


def test_without_the_caregiver_view_consent_warnings_and_stop_requests_are_still_listed_and_acknowledgeable(rx_open):
    client = rx_open()
    with_profile(client, view=False)
    warning = put_alert(client, "warning", "Test Patient mentioned a warning sign.", "2026-11-28T09:00:00+00:00")
    stop = put_alert(client, "stop_calls", "Test Patient asked Nadi to stop calling.", "2026-11-28T09:01:00+00:00")
    miss(client, 1)
    events = miss(client, 2)
    [alert] = missed_alerts(client)

    listed = client.get("/api/alerts").json()
    assert listed["hidden_by_consent"] is True
    assert [a["kind"] for a in listed["alerts"]] == ["stop_calls", "warning"]  # newest first, no missed_doses
    assert [a["kind_label"] for a in listed["alerts"]] == ["Calls stopped", "Warning sign"]
    assert client.post(f"/api/alerts/{warning}/acknowledge").status_code == 200
    assert client.post(f"/api/alerts/{stop}/acknowledge").status_code == 200
    denied = client.post(f"/api/alerts/{alert['id']}/acknowledge")
    assert denied.status_code == 403
    assert missed_alerts(client)[0]["acknowledged_at"] is None
    created = [data for kind, data in events if kind == "alert.created"]
    assert created == [{"id": alert["id"], "kind": "missed_doses"}]  # no message text without the consent


def test_with_the_consent_every_kind_is_listed_newest_first_and_an_old_row_is_labelled_alert(rx_open):
    client = rx_open()
    with_profile(client, view=True)
    old = put_alert(client, "setup_refused", "Test Patient said no.", "2026-11-28T08:00:00+00:00")
    put_alert(client, "stop_calls", "stop", "2026-11-28T09:00:00+00:00")
    put_alert(client, "warning", "warn", "2026-11-28T09:01:00+00:00")
    miss(client, 1)
    events = miss(client, 2)
    listed = client.get("/api/alerts").json()
    assert listed["hidden_by_consent"] is False
    assert [a["kind"] for a in listed["alerts"]] == ["missed_doses", "warning", "stop_calls", "setup_refused"]
    assert [a["kind_label"] for a in listed["alerts"]] == ["Missed doses", "Warning sign", "Calls stopped", "Alert"]
    assert listed["alerts"][-1]["id"] == old
    [data] = [data for kind, data in events if kind == "alert.created"]
    assert data["message"] == "Test Patient has missed two doses in a row. Please check on them."

    client.put("/api/patient", json={**RX_PROFILE, "consent_calls": True, "consent_caregiver_view": False})
    assert [a["kind"] for a in client.get("/api/alerts").json()["alerts"]] == ["warning", "stop_calls"]
    assert client.post(f"/api/alerts/{old}/acknowledge").status_code == 403  # an old gated kind needs the consent too


# -- acknowledge edges --------------------------------------------------------------------------------------------


def test_acknowledge_unknown_id_is_404_a_non_integer_422_and_twice_is_200_with_one_event(rx_open):
    client = rx_open()
    with_profile(client)
    alert_id = put_alert(client, "warning", "Test Patient mentioned a warning sign.", "2026-11-28T09:00:00+00:00")
    assert client.post("/api/alerts/9999/acknowledge").status_code == 404
    assert client.post("/api/alerts/abc/acknowledge").status_code == 422
    queue = client.app.state.bus.subscribe()
    first = client.post(f"/api/alerts/{alert_id}/acknowledge")
    stamp = kinds(client, "warning")[0]["acknowledged_at"]
    second = client.post(f"/api/alerts/{alert_id}/acknowledge")
    assert first.status_code == second.status_code == 200
    assert first.json()["acknowledged"] is second.json()["acknowledged"] is True
    assert kinds(client, "warning")[0]["acknowledged_at"] == stamp and stamp is not None
    events = []
    while not queue.empty():
        events.append(queue.get_nowait())
    assert [e["type"] for e in events] == ["alert.acknowledged"] and events[0]["data"] == {"id": alert_id}


def test_listing_alerts_without_a_profile_is_404(client):
    assert client.get("/api/alerts").status_code == 404


# -- demo reset ---------------------------------------------------------------------------------------------------


def test_demo_reset_clears_alerts_and_the_incident_and_two_misses_afterwards_raise_a_new_alert(rx_open):
    client = rx_open()
    with_profile(client)
    miss(client, 1)
    miss(client, 2)
    assert len(missed_alerts(client)) == 1 and len(incident(client)) == 1
    assert client.post("/api/demo/reset").status_code == 200
    assert rows(client, "SELECT * FROM alerts") == [] and incident(client) == []
    client.app.state.clock.jump_to(datetime(2026, 11, 28, 15, 0, tzinfo=IST))
    miss(client, 3)
    miss(client, 4)
    assert len(missed_alerts(client)) == 1


# -- ring groups that were never called ----------------------------------------------------------------------------


def agree_at_six(client) -> None:
    client.app.state.clock.jump_to(BASE)
    agree_setup(client)  # saved at 06:00: Sat's 07:30, 08:30 and 21:00 groups are all part of the schedule


def test_uncalled_ring_groups_read_not_called_and_never_raise_an_alert(rx_open):
    client = open_chat_client(rx_open)
    agree_at_six(client)
    queue = client.app.state.bus.subscribe()
    client.app.state.clock.jump_to(datetime(2026, 11, 28, 22, 0, tzinfo=IST))  # every ring passed SLOT_GRACE with no tick
    view = client.get("/api/doses/today").json()
    assert [(d["time_label"], d["status_label"]) for d in view["doses"]] == [
        ("07:30", "Not called"),
        ("08:30", "Not called"),
        ("21:00", "Not called"),
    ]
    assert settle_now(client) == []
    assert missed_alerts(client) == [] and incident(client) == [] and rows(client, "SELECT * FROM dose_slots") == []
    while not queue.empty():
        assert queue.get_nowait()["type"] != "alert.created"


def test_one_miss_then_a_not_called_group_raises_no_alert(rx_open):
    client = open_chat_client(rx_open)
    agree_at_six(client)
    miss_by_decline(client)  # 07:30: No response
    client.app.state.clock.jump_to(datetime(2026, 11, 28, 22, 0, tzinfo=IST))  # 08:30 and 21:00 are never called
    view = client.get("/api/doses/today").json()
    assert [d["status_label"] for d in view["doses"]] == ["No response", "Not called", "Not called"]
    assert missed_alerts(client) == [] and incident(client) == []


def test_miss_then_not_called_then_miss_counts_as_two_in_a_row(rx_open):
    client = open_chat_client(rx_open)
    agree_at_six(client)
    miss_by_decline(client)  # 07:30: No response
    client.app.state.clock.jump_to(DINNER_RING + timedelta(seconds=1))  # 08:30 is long past SLOT_GRACE: never called
    assert tick_now(client).rang is True  # the 21:00 group rings
    ring = rows(client, "SELECT id FROM calls WHERE kind = 'dose' ORDER BY id DESC LIMIT 1")[0]["id"]
    assert client.post(f"/api/calls/{ring}/decline").status_code == 200
    again = next_slot(client)
    assert again["jumped_to"]["label"] == "Re-call" and again["rang"] is True
    assert missed_alerts(client) == []
    assert client.post(f"/api/calls/{again['call_id']}/decline").status_code == 200
    assert len(missed_alerts(client)) == 1  # the 08:30 group has no row, so it neither breaks nor adds to the streak
    statuses = [d["status_label"] for d in client.get("/api/doses/today").json()["doses"]]
    assert statuses == ["No response", "Not called", "No response"]
