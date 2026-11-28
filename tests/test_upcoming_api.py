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


# -- Task 2: the dashboard never hides where the data came from ----------------------------

HAND_WRITTEN = "Hand-written fixture (not recorded output)"
RECORDED = "Recorded Sarvam Document AI output"
SOS_LINE = "When needed — no reminder"
NOT_SCHEDULED_LINE = "I can't schedule this — please ask your doctor or pharmacist"


def every_entry(body):
    return [m for g in body["groups"] for m in g["medicines"]] + body["sos"] + body["not_scheduled"]


def test_the_hand_written_fixture_is_labelled_on_every_entry_and_once_in_the_notes(rx_client, rx_walk):
    confirm_sample(rx_client, rx_walk, "printed")
    body = upcoming(rx_client)
    entries = every_entry(body)
    assert entries and len(body["groups"]) >= 2
    for entry in entries:
        assert entry["provenance_kind"] == "hand_written"
        assert entry["provenance_label"] == HAND_WRITTEN
    assert body["provenance_notes"] == [HAND_WRITTEN]


def test_a_recorded_row_is_labelled_and_a_live_row_adds_no_note(rx_client, rx_walk, rx_env):
    from app.db.connection import connect

    confirm_sample(rx_client, rx_walk, "printed")
    conn = connect(rx_env.db_path)
    try:
        conn.execute("UPDATE medicines SET provenance_kind = 'recorded' WHERE brand = 'Dolo 650'")
        conn.execute("UPDATE medicines SET provenance_kind = 'live' WHERE brand = 'Pan 40'")
        conn.execute("UPDATE medicines SET provenance_kind = 'live' WHERE brand = 'Combiflam'")
        conn.commit()
    finally:
        conn.close()
    body = upcoming(rx_client)
    by_name = {m["name"]: m for m in every_entry(body)}
    assert by_name["Dolo 650"]["provenance_label"] == RECORDED
    assert by_name["Pan 40"]["provenance_kind"] == "live" and by_name["Pan 40"]["provenance_label"] is None
    assert by_name["Combiflam"]["provenance_label"] is None
    assert body["provenance_notes"] == [RECORDED]

    conn = connect(rx_env.db_path)
    try:
        conn.execute("UPDATE medicines SET provenance_kind = 'live'")
        conn.commit()
    finally:
        conn.close()
    assert upcoming(rx_client)["provenance_notes"] == []


def test_combiflam_is_listed_as_when_needed_and_never_in_a_group(rx_client, rx_walk):
    confirm_sample(rx_client, rx_walk, "printed")
    body = upcoming(rx_client)
    assert [(m["name"], m["line"]) for m in body["sos"]] == [("Combiflam", SOS_LINE)]
    assert all("Combiflam" not in names(g) for g in body["groups"])
    assert body["not_scheduled"] == []


def _weekly_row(position, brand, **over):
    row = {
        "position": position, "brand": brand, "matched_brand": None, "generic_ingredients": None,
        "strength": None, "form": "tablet", "dose_count": 1, "pattern_code": "1-0-0", "slots_json": "[]",
        "food": None, "is_sos": 0, "unsupported_reason": None, "duration_days": None, "ongoing": 0,
        "start_date": None, "end_date": None, "origin": "extracted", "original_json": "{}",
    }
    row.update(over)
    return row


def test_an_unsupported_medicine_is_not_scheduled_and_never_in_a_group(rx_client, rx_env):
    from app.db.connection import connect
    from app.rx import store

    rx_id = start_sample(rx_client, "printed")["prescription_id"]
    daily = _weekly_row(
        1, "Dolo 650", slots_json='[["breakfast", 1]]', food="PC", start_date="2026-11-29", end_date="2026-12-05",
    )
    weekly = _weekly_row(2, "Alendronate 70", unsupported_reason="weekly")
    conn = connect(rx_env.db_path)
    try:
        store.finalise(conn, rx_id, [daily, weekly], "2026-11-28T15:00:00+05:30")
    finally:
        conn.close()
    body = upcoming(rx_client)
    assert [(m["name"], m["line"]) for m in body["not_scheduled"]] == [("Alendronate 70", NOT_SCHEDULED_LINE)]
    assert body["sos"] == []
    assert all("Alendronate 70" not in names(g) for g in body["groups"])
    assert names(body["groups"][0]) == ["Dolo 650"]
    assert body["not_scheduled"][0]["provenance_label"] == HAND_WRITTEN


def test_a_caregiver_added_medicine_is_labelled_as_added_not_as_a_fixture(rx_client, rx_env):
    from app.db.connection import connect
    from app.rx import store

    rx_id = start_sample(rx_client, "printed")["prescription_id"]
    extracted = _weekly_row(1, "Dolo 650", slots_json='[["breakfast", 1]]', start_date="2026-11-29", end_date="2026-12-05")
    added = _weekly_row(2, "Vitamin D", slots_json='[["dinner", 1]]', start_date="2026-11-28", origin="caregiver")
    conn = connect(rx_env.db_path)
    try:
        store.finalise(conn, rx_id, [extracted, added], "2026-11-28T15:00:00+05:30")
    finally:
        conn.close()
    body = upcoming(rx_client)
    labels = {m["name"]: m["provenance_label"] for g in body["groups"] for m in g["medicines"]}
    assert labels == {"Vitamin D": "Added by caregiver", "Dolo 650": HAND_WRITTEN}
    assert body["provenance_notes"] == ["Added by caregiver", HAND_WRITTEN]


def test_the_served_dashboard_modules_show_the_provenance_note(rx_client):
    js = rx_client.get("/static/js/upcoming.js").text
    assert "provenance_label" in js and "provenance_notes" in js and "provenance-note" in js
    assert "mountUpcoming" in rx_client.get("/static/js/dashboard.js").text
    css = rx_client.get("/static/css/app.css").text
    assert ".provenance-note" in css and ".upcoming" in css
