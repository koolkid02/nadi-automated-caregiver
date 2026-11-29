"""Today's doses on the dashboard (plan 03-03, DASH-01, D-08): each of today's ring groups with an honest status.

Demo mode, the app clock at Sat 28 Nov 2026 15:00 IST, the printed sample agreed (Dolo 650 after dinner at 21:00 is the only
ring group left of the day). The only positive label is "Confirmed by patient on call": nothing here claims an independent check.
"""

from datetime import datetime, timedelta
from pathlib import Path

from app.calls.orchestrator import SLOT_GRACE
from app.clock import IST
from app.db.connection import connect
from app.db.repo import stop_calls
from tests.conftest import RX_PROFILE
from tests.test_dose_flow import agree_setup, dose_reply, next_slot, reach_meds, rows
from tests.test_dose_tick import DINNER_RING, first_call_not_yet, tick_now
from tests.test_setup_flow import open_chat_client

TODAY = "/api/doses/today"


def today(client) -> dict:
    res = client.get(TODAY)
    assert res.status_code == 200, res.text
    return res.json()


def only_dose(client) -> dict:
    [dose] = today(client)["doses"]
    return dose


def test_pending_then_confirmed_by_patient_on_call(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    view = today(client)
    assert view["day_label"] == "Sat 28 Nov" and view["empty_reason"] is None
    [dose] = view["doses"]
    assert dose["time_label"] == "21:00" and dose["when_label"] == "after dinner"
    assert dose["medicines"] == [{"name": "Dolo 650", "count_label": "1 tablet"}]
    assert (dose["status"], dose["status_label"]) == ("pending", "Pending")

    ring = next_slot(client)
    assert only_dose(client)["status_label"] == "Pending"  # ringing is still pending
    turn = reach_meds(client, ring["call_id"])
    assert dose_reply(client, ring["call_id"], "taken", turn["version"]).status_code == 200
    dose = only_dose(client)
    assert (dose["status"], dose["status_label"]) == ("taken", "Confirmed by patient on call")


def test_two_declines_read_no_response_and_two_not_yets_read_missed(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    first = next_slot(client)
    assert client.post(f"/api/calls/{first['call_id']}/decline").status_code == 200
    assert only_dose(client)["status_label"] == "Pending"  # waiting for the one re-call
    again = next_slot(client)
    assert client.post(f"/api/calls/{again['call_id']}/decline").status_code == 200
    assert only_dose(client)["status_label"] == "No response"

    client = open_chat_client(rx_open)
    agree_setup(client)
    first_call_not_yet(client)
    again = next_slot(client)
    turn = reach_meds(client, again["call_id"])
    assert dose_reply(client, again["call_id"], "not_yet", turn["version"]).status_code == 200
    dose = only_dose(client)
    assert (dose["status"], dose["status_label"]) == ("missed", "Missed")


def test_a_stopped_slot_and_a_future_group_while_calls_are_stopped_read_calls_stopped(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    first_call_not_yet(client)
    conn = connect(client.app.state.settings.db_path)
    try:
        stop_calls(conn, "patient_stop", None, client.app.state.clock.now().isoformat(timespec="microseconds"))
        conn.commit()
    finally:
        conn.close()
    tick_now(client)
    assert rows(client, "SELECT status FROM dose_slots") == [{"status": "stopped"}]
    assert only_dose(client)["status_label"] == "Calls stopped"

    client = open_chat_client(rx_open)
    agree_setup(client)
    conn = connect(client.app.state.settings.db_path)
    try:
        stop_calls(conn, "patient_stop", None, client.app.state.clock.now().isoformat(timespec="microseconds"))
        conn.commit()
    finally:
        conn.close()
    assert rows(client, "SELECT * FROM dose_slots") == []
    assert only_dose(client)["status_label"] == "Calls stopped"


def test_a_group_whose_ring_passed_with_no_call_reads_not_called(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    client.app.state.clock.jump_to(DINNER_RING + SLOT_GRACE - timedelta(seconds=1))
    assert only_dose(client)["status_label"] == "Pending"  # still inside the grace window: the tick may yet ring it
    client.app.state.clock.jump_to(DINNER_RING + SLOT_GRACE + timedelta(minutes=1))
    dose = only_dose(client)
    assert (dose["status"], dose["status_label"]) == ("not_called", "Not called")
    assert rows(client, "SELECT * FROM dose_slots") == []  # listing never invents a slot row


def test_a_schedule_saved_after_a_ring_time_never_lists_that_group(rx_open):
    client = open_chat_client(rx_open)
    client.app.state.clock.jump_to(datetime(2026, 11, 28, 8, 35, tzinfo=IST))
    agree_setup(client)
    assert [d["time_label"] for d in today(client)["doses"]] == ["21:00"]  # never Sat's 08:30 or 07:30


def test_today_is_404_without_a_profile_and_403_without_the_caregiver_view_consent(client, rx_open):
    assert client.get(TODAY).status_code == 404
    other = open_chat_client(rx_open)
    agree_setup(other)
    saved = other.put("/api/patient", json={**RX_PROFILE, "consent_calls": True, "consent_caregiver_view": False})
    assert saved.status_code == 200, saved.text
    denied = other.get(TODAY)
    assert denied.status_code == 403
    assert denied.json()["detail"] == "Caregiver view is off in the consent settings"


def test_a_day_without_doses_says_why(rx_open):
    client = rx_open()
    saved = client.put("/api/patient", json={**RX_PROFILE, "consent_calls": True, "consent_caregiver_view": True})
    assert saved.status_code == 200, saved.text
    view = today(client)
    assert view["doses"] == [] and view["empty_reason"] == "No doses are due today"


def test_no_label_or_string_claims_an_independent_check(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    labels = set()
    for step in range(4):
        labels |= {d["status_label"] for d in today(client)["doses"]}
        if step == 0:
            next_slot(client)
        elif step == 1:
            client.post(f"/api/calls/{client.get('/api/phone/state').json()['call']['id']}/decline")
        elif step == 2:
            client.app.state.clock.jump_to(DINNER_RING + SLOT_GRACE + timedelta(hours=1))
    assert "Confirmed by patient on call" not in labels  # nobody replied Taken in this walk
    banned = ("verified", "verif", "independent", "proof", "guarantee", "double-check", "checked by")
    js = client.get("/static/js/dashboard.js").text
    phrases = " ".join(
        path.read_text(encoding="utf-8") for path in sorted(Path(client.app.state.settings.nadi_data_dir).glob("phrases_*.json"))
    )
    for text in (" ".join(labels), js, phrases):
        lowered = text.lower()
        assert not [word for word in banned if word in lowered], [word for word in banned if word in lowered]
    assert "Confirmed by patient on call" in js  # the one positive label the card can show


def test_the_served_dashboard_holds_todays_doses_and_the_dose_outcome_labels(client):
    js = client.get("/static/js/dashboard.js").text
    for literal in (
        "/api/doses/today",
        "today-doses",
        "dose.changed",
        "Said taken on the call",
        "Said not yet",
        "Said not eaten yet",
        "Mentioned a warning sign",
        "Asked Nadi to stop calling",
        "Said no on the setup call",
    ):
        assert literal in js, literal
    assert "innerHTML" not in js
