"""The dashboard's upcoming doses (plan 02-07): the next ring groups from the confirmed schedule, in IST.

The rx_client fixture puts the app clock at Sat 28 Nov 2026 15:00 IST with default meal times
(breakfast 08:00, dinner 20:30, bedtime 22:00), so the first rings are 21:00 after dinner and 22:00 at bedtime.
"""

from datetime import datetime

from app.clock import IST


def start_sample(client, sample_id):
    res = client.post(f"/api/rx/sample/{sample_id}")
    assert res.status_code == 200, res.text
    return res.json()


def confirm_sample(client, walk, sample_id):
    summary = walk(client, start_sample(client, sample_id))
    res = client.post(f"/api/rx/{summary['prescription_id']}/confirm", json={"expected_version": summary["version"]})
    assert res.status_code == 200, res.text
    return summary["prescription_id"]


def upcoming(client, **params):
    res = client.get("/api/schedule/upcoming", params=params)
    assert res.status_code == 200, res.text
    return res.json()


def names(group):
    return [m["name"] for m in group["medicines"]]


def test_the_tracer_confirm_the_neat_sample_and_see_the_next_doses(rx_client, rx_walk):
    confirm_sample(rx_client, rx_walk, "neat")
    body = upcoming(rx_client)
    assert body["empty_reason"] is None
    groups = body["groups"]
    first, second, third = groups[:3]
    assert (first["day_label"], first["time_label"], first["phase_label"]) == ("Sat 28 Nov", "21:00", "after dinner")
    assert first["at_label"] == "Sat 21:00 IST" and first["at_iso"].startswith("2026-11-28T21:00:00")
    assert names(first) == ["Glycomet 500"]
    assert first["medicines"][0]["count_label"] == "1 tablet"
    assert first["medicines"][0]["food_label"] == "after food"
    assert (second["time_label"], second["phase_label"]) == ("22:00", "at bedtime")
    assert names(second) == ["Atorva 10"]
    # Telma has no food instruction, so it rings with the after-food group (D-07).
    assert (third["day_label"], third["time_label"], third["phase_label"]) == ("Sun 29 Nov", "08:30", "after breakfast")
    assert names(third) == ["Glycomet 500", "Telma 40"]


def test_limit_caps_the_groups_and_is_validated(rx_client, rx_walk):
    confirm_sample(rx_client, rx_walk, "neat")
    assert len(upcoming(rx_client, limit=2)["groups"]) == 2
    assert rx_client.get("/api/schedule/upcoming", params={"limit": 0}).status_code == 422
    assert rx_client.get("/api/schedule/upcoming", params={"limit": 21}).status_code == 422


def test_no_profile_says_so(client):
    body = upcoming(client)
    assert body["groups"] == [] and body["empty_reason"] == "Save a patient profile first"


def test_no_confirmed_prescription_says_so(rx_client):
    body = upcoming(rx_client)
    assert body["groups"] == [] and body["empty_reason"] == "No confirmed prescription yet"


def test_time_travel_moves_the_list_on(rx_client, rx_walk):
    confirm_sample(rx_client, rx_walk, "neat")
    rx_client.app.state.clock.jump_to(datetime(2026, 11, 28, 21, 30, tzinfo=IST))
    first = upcoming(rx_client)["groups"][0]
    assert (first["time_label"], first["phase_label"]) == ("22:00", "at bedtime")
