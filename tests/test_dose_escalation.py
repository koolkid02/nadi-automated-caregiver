"""The escalation tracer (plan 03-03, ESC-02, DASH-03): two missed doses in a row put one alert on the dashboard.

Demo mode, the app clock at Sat 28 Nov 2026 15:00 IST, the printed sample agreed with the caregiver-view consent on.
Sat 21:00 After dinner ends No response (decline, decline); Sun 07:30 Before breakfast ends Missed (Not yet twice).
"""

from app.refdata.loader import get_reference_data, phrase
from app.rx.readback import fill
from tests.conftest import RX_PROFILE
from tests.test_dose_flow import agree_setup, dose_reply, next_slot, reach_meds, rows
from tests.test_setup_flow import open_chat_client


def miss_by_decline(client) -> None:
    """The next ring group: declined, then declined again on its re-call (No response)."""
    first = next_slot(client)
    assert first["rang"] is True, first
    assert client.post(f"/api/calls/{first['call_id']}/decline").status_code == 200
    again = next_slot(client)
    assert again["jumped_to"]["label"] == "Re-call" and again["rang"] is True, again
    assert client.post(f"/api/calls/{again['call_id']}/decline").status_code == 200


def miss_by_not_yet(client) -> None:
    """The next ring group: Not yet on the call and Not yet on its re-call (Missed)."""
    first = next_slot(client)
    assert first["rang"] is True, first
    turn = reach_meds(client, first["call_id"])
    assert dose_reply(client, first["call_id"], "not_yet", turn["version"]).status_code == 200
    again = next_slot(client)
    assert again["jumped_to"]["label"] == "Re-call" and again["rang"] is True, again
    turn = reach_meds(client, again["call_id"])
    assert dose_reply(client, again["call_id"], "not_yet", turn["version"]).status_code == 200


def missed_alerts(client) -> list[dict]:
    return rows(client, "SELECT * FROM alerts WHERE kind = 'missed_doses' ORDER BY id")


def test_two_missed_doses_in_a_row_raise_one_alert_the_caregiver_can_acknowledge(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    ref = get_reference_data(client.app.state.settings.nadi_data_dir)
    expected = fill(phrase(ref, "en", "alert_missed_doses"), patient=RX_PROFILE["name"])
    queue = client.app.state.bus.subscribe()

    miss_by_decline(client)
    assert missed_alerts(client) == []  # one miss is not an incident
    assert rows(client, "SELECT status FROM dose_slots") == [{"status": "no_response"}]
    miss_by_not_yet(client)
    assert [r["status"] for r in rows(client, "SELECT status FROM dose_slots ORDER BY ring_at")] == ["no_response", "missed"]

    [alert] = missed_alerts(client)
    assert alert["message"] == expected == "Test Patient has missed two doses in a row. Please check on them."
    created = []
    while not queue.empty():
        event = queue.get_nowait()
        if event["type"] == "alert.created":
            created.append(event["data"])
    assert created == [{"id": alert["id"], "kind": "missed_doses", "message": expected}]  # published after the commit

    listed = client.get("/api/alerts").json()
    assert listed["hidden_by_consent"] is False
    [entry] = [a for a in listed["alerts"] if a["kind"] == "missed_doses"]
    assert entry["id"] == alert["id"] and entry["message"] == expected and entry["acknowledged"] is False
    assert entry["kind_label"] == "Missed doses" and entry["created_label"].endswith("IST")

    done = client.post(f"/api/alerts/{alert['id']}/acknowledge")
    assert done.status_code == 200 and done.json()["acknowledged"] is True
    [entry] = [a for a in client.get("/api/alerts").json()["alerts"] if a["kind"] == "missed_doses"]
    assert entry["acknowledged"] is True and entry["acknowledged_label"].endswith("IST")  # still listed


def test_the_served_dashboard_holds_the_alerts_card_wiring(client):
    js = client.get("/static/js/dashboard.js").text
    for literal in ("/api/alerts", "/acknowledge", "Acknowledge", "alert.acknowledged", "alert--warning", "Alerts"):
        assert literal in js
    assert "innerHTML" not in js
