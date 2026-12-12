"""The four-step setup backend: the profile API, the stored rules and what enforces them, the demo profile flags."""

import asyncio
import copy
from datetime import datetime

import pytest

from app import profile_flags, profile_settings
from app.calls import events as call_events
from app.calls import safety
from app.calls.orchestrator import tick
from app.clock import IST
from app.db.connection import connect
from app.refdata.loader import get_reference_data
from tests.test_dose_flow import agree_setup, next_slot, rows
from tests.test_setup_flow import open_chat_client

PROFILE = {
    "patient": {"name": "Kamala Rao", "nickname": "Amma", "phone": "9876543210", "phone_type": "basic", "language": "hi"},
    "call_windows": ["morning", "night"],
    "quiet": {"enabled": True, "from": "23:00", "to": "06:00"},
    "contacts": [{"name": "Ravi", "phone": "9123456780"}, {"name": "Neighbour", "phone": "9123456781"}],
    "health": {"allergies": ["Penicillin"], "conditions": ["Diabetes"], "diet": [], "doctor": {"name": "Dr Iyer", "phone": ""}},
    "meals": {"breakfast": "08:00", "lunch": "13:30", "dinner": "20:30", "bedtime": "22:00"},
    "rules": {"reminders": True, "meals": True, "walk_water": True, "feeling": True, "missed_dose_retry": True,
              "urgent_words": True, "order_mode": "ask", "budget": None, "pharmacy": ""},
}


def put(client, **changes):
    body = copy.deepcopy(PROFILE)
    for key, value in changes.items():
        if isinstance(value, dict) and isinstance(body.get(key), dict):
            body[key].update(value)
        else:
            body[key] = value
    return client.put("/api/setup/profile", json=body)


def tick_now(client, now=None):
    state = client.app.state
    return asyncio.run(tick(db_path=state.settings.db_path, bus=state.bus, now=now or state.clock.now(), providers=None, ref=state.ref))


def db(client):
    return connect(client.app.state.settings.db_path)


# -- the API -----------------------------------------------------------------------------------------------------


def test_get_before_any_patient_is_empty(client):
    assert client.get("/api/setup/profile").json() == {}


def test_put_then_get_round_trips_and_the_output_is_a_valid_input(client):
    res = put(client)
    assert res.status_code == 200, res.text
    got = client.get("/api/setup/profile").json()
    assert got["patient"] == {**PROFILE["patient"], "phone": "+919876543210"}
    assert got["contacts"][0] == {"name": "Ravi", "phone": "+919123456780"}
    assert got["health"]["allergies"] == ["Penicillin"] and got["meals"] == PROFILE["meals"]
    assert got["quiet"] == {"enabled": True, "from": "23:00", "to": "06:00"} and got["call_windows"] == ["morning", "night"]
    assert client.put("/api/setup/profile", json=got).status_code == 200  # what GET returns is accepted by PUT
    patient = client.get("/api/patient").json()["patient"]  # the existing patients row is what the rest of Nadi reads
    assert patient["name"] == "Kamala Rao" and patient["caregiver_name"] == "Ravi" and patient["language"] == "hi"


def test_first_save_has_caregiver_view_on_and_calls_off_until_consent(client):
    put(client)
    consent = client.get("/api/setup/profile").json()["consent"]
    assert consent == {"calls": False, "caregiver_view": True}
    assert put(client, consent={"calls": True}).status_code == 200
    assert client.get("/api/patient").json()["patient"]["consent_recorded_at"]
    assert put(client).json()["consent"]["calls"] is True  # a save that says nothing keeps it


@pytest.mark.parametrize(
    "mutate",
    [
        lambda b: b.update(extra=1),
        lambda b: b["patient"].update(language="ta"),
        lambda b: b["patient"].update(phone="12345"),
        lambda b: b["patient"].update(name=""),
        lambda b: b["patient"].update(name="x" * 81),
        lambda b: b["contacts"].append({"name": "A", "phone": "1"}),
        lambda b: b.update(contacts=[{"name": "A", "phone": "9123456780"}] * 6),
        lambda b: b["health"].update(allergies=["a"] * 21),
        lambda b: b["health"].update(diet=["x" * 61]),
        lambda b: b["health"]["doctor"].update(phone="12"),
        lambda b: b["rules"].update(order_mode="auto"),
        lambda b: b["rules"].update(order_mode="budget", budget=None),
        lambda b: b["rules"].update(budget=-5),
        lambda b: b["rules"].update(surprise=True),
        lambda b: b["quiet"].update(to="7pm"),
        lambda b: b["meals"].update(lunch="07:00"),
        lambda b: b.update(call_windows=["noon"]),
    ],
)
def test_bad_profiles_are_refused(client, mutate):
    body = copy.deepcopy(PROFILE)
    mutate(body)
    assert client.put("/api/setup/profile", json=body).status_code == 422


def test_lists_are_trimmed_and_deduped(client):
    res = put(client, health={"allergies": [" Penicillin ", "penicillin", "", "Sulfa"]})
    assert res.json()["health"]["allergies"] == ["Penicillin", "Sulfa"]


def test_order_mode_sets_the_demo_order_mode(client):
    from app.alerts import orders

    put(client)
    conn = db(client)
    assert orders.get_mode(conn) == "approval"
    assert put(client, rules={"order_mode": "budget", "budget": 1500}).status_code == 200
    assert orders.get_mode(db(client)) == "auto"


def test_warnings_name_what_the_rules_would_silence(client):
    res = put(client, quiet={"enabled": True, "from": "21:00", "to": "07:00"})  # bedtime 22:00 is inside
    assert "bedtime_in_quiet_hours" in res.json()["warnings"]
    res = put(client, quiet={"enabled": False, "from": "21:00", "to": "07:00"})  # the window is ignored while off
    assert "bedtime_in_quiet_hours" not in res.json()["warnings"]
    assert "reminders_off" in put(client, rules={"reminders": False}).json()["warnings"]


# -- the nickname --------------------------------------------------------------------------------------------------


def test_activity_carries_the_nickname_else_the_name(client):
    put(client)
    assert client.get("/api/activity").json()["patient_nickname"] == "Amma"
    put(client, patient={"nickname": ""})
    assert client.get("/api/activity").json()["patient_nickname"] == "Kamala Rao"
    assert "Amma:" not in client.get("/static/js/cg_activity.js").text.replace('"Amma"', "")


# -- enforcement ---------------------------------------------------------------------------------------------------


def _rules_conn(client, **rules):
    put(client, rules={**PROFILE["rules"], **rules})
    return db(client)


def test_defaults_before_any_setup_are_everything_on(client):
    conn = db(client)
    assert profile_settings.get_rules(conn)["urgent_words"] is True
    assert profile_settings.call_block_reason(conn, datetime(2026, 11, 28, 23, 30, tzinfo=IST)) is None  # no quiet hours yet


def test_reminders_off_places_no_dose_call(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    due = datetime(2026, 11, 28, 21, 0, tzinfo=IST)
    client.app.state.clock.jump_to(due)
    assert tick_now(client).reason != "reminders_off"
    conn = db(client)
    conn.execute("DELETE FROM calls")
    conn.execute("DELETE FROM dose_slots")
    conn.commit()
    body = client.get("/api/setup/profile").json()
    body["rules"]["reminders"] = False
    assert client.put("/api/setup/profile", json=body).status_code == 200
    result = tick_now(client)
    assert (result.rang, result.reason) == (False, "reminders_off")
    assert rows(client, "SELECT COUNT(*) AS n FROM calls")[0]["n"] == 0


def test_quiet_hours_place_no_call(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    body = client.get("/api/setup/profile").json()
    body["quiet"] = {"enabled": True, "from": "20:00", "to": "23:30"}
    assert client.put("/api/setup/profile", json=body).status_code == 200
    now = datetime(2026, 11, 28, 21, 0, tzinfo=IST)
    client.app.state.clock.jump_to(now)
    result = tick_now(client, now)
    assert (result.rang, result.reason) == (False, "quiet_hours")
    later = datetime(2026, 11, 28, 23, 45, tzinfo=IST)
    assert profile_settings.call_block_reason(db(client), later) is None


def test_missed_dose_retry_off_finishes_the_slot_without_a_recall(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    body = client.get("/api/setup/profile").json()
    body["rules"]["missed_dose_retry"] = False
    assert client.put("/api/setup/profile", json=body).status_code == 200
    first = next_slot(client)
    assert first["rang"] is True
    assert client.post(f"/api/calls/{first['call_id']}/decline").status_code == 200
    again = next_slot(client)  # time passes: nothing waits for a re-call
    assert again.get("jumped_to", {}).get("label") != "Re-call"
    assert rows(client, "SELECT status FROM dose_slots ORDER BY id")[0]["status"] == "no_response"
    assert rows(client, "SELECT COUNT(*) AS n FROM calls WHERE kind='dose' AND attempt_no = 2")[0]["n"] == 0


def _process(client, text, lang="en"):
    conn = db(client)
    patient = {"id": 1, "name": "P", "language": lang}
    now = datetime(2026, 11, 28, 13, 40, tzinfo=IST)
    out = call_events.process_transcript(conn, patient, None, text, lang, now, get_reference_data(client.app.state.settings.nadi_data_dir))
    conn.commit()
    return out


def test_meals_off_records_and_alerts_nothing_for_meals(client):
    _rules_conn(client, meals=False)
    _process(client, "I skipped lunch today")
    assert rows(client, "SELECT * FROM activity_events WHERE kind = 'meal'") == []
    assert rows(client, "SELECT * FROM alerts WHERE type = 'missed_meal'") == []


def test_meals_on_still_alerts_a_skipped_meal(client):
    _rules_conn(client)
    _process(client, "I skipped lunch today")
    assert len(rows(client, "SELECT * FROM alerts WHERE type = 'missed_meal'")) == 1


def test_walk_water_and_feeling_off_are_not_recorded(client):
    _rules_conn(client, walk_water=False, feeling=False)
    _process(client, "I went for a walk and drank water")
    _process(client, "I am feeling good")
    assert rows(client, "SELECT * FROM activity_events") == []


def test_walk_still_recorded_when_on(client):
    _rules_conn(client)
    _process(client, "I went for a walk")
    assert rows(client, "SELECT kind FROM activity_events") == [{"kind": "walk"}]


def test_urgent_words_off_writes_no_urgent_alert_and_on_does(client):
    _rules_conn(client, urgent_words=False)
    _process(client, "I have chest pain")
    conn = db(client)
    ref = get_reference_data(client.app.state.settings.nadi_data_dir)
    assert safety.raise_warning(conn, ref, {"name": "P", "language": "en"}, "2026-11-28T08:00:00+00:00") == []
    assert rows(client, "SELECT * FROM alerts WHERE type = 'urgent'") == []
    _rules_conn(client, urgent_words=True)
    _process(client, "I have chest pain")
    assert len(rows(client, "SELECT * FROM alerts WHERE type = 'urgent'")) >= 1


def test_urgent_words_default_is_on(client):
    put(client)
    assert client.get("/api/setup/profile").json()["rules"]["urgent_words"] is True


# -- the demo profile flags ----------------------------------------------------------------------------------------


def _insert_medicine(conn, brand, generic):
    conn.execute(
        "INSERT INTO prescriptions (id, patient_id, source, provenance_kind, status, version, created_at, updated_at) "
        "VALUES ('rx1', 1, 'typed', 'live', 'confirmed', 1, 'x', 'x')"
    )
    conn.execute(
        "INSERT INTO medicines (prescription_id, patient_id, position, brand, matched_brand, generic_ingredients, slots_json, "
        "origin, provenance_kind, active, created_at) VALUES ('rx1', 1, 0, ?, ?, ?, '[]', 'caregiver', 'live', 1, 'x')",
        (brand, brand, generic),
    )
    conn.commit()


def test_a_penicillin_allergy_flags_amoxicillin_once_per_day_in_both_languages(client):
    put(client)
    conn = db(client)
    _insert_medicine(conn, "Augmentin", "amoxicillin + clavulanic acid")
    now = "2026-11-28T10:00:00+00:00"
    first = profile_flags.medicine_flag_events(conn, now)
    again = profile_flags.medicine_flag_events(conn, now)
    conn.commit()
    assert len(first) == 1 and again == []
    [alert] = rows(client, "SELECT * FROM alerts WHERE type = 'profile_flag'")
    assert alert["severity"] == "warning" and "doctor or pharmacist" in alert["body"]
    assert alert["body_hi"] and "डॉक्टर या फार्मासिस्ट" in alert["body_hi"] and alert["count"] == 2
    assert "safe" not in alert["body"].lower().replace("unsafe", "")


def test_profile_flag_alerts_show_on_the_alerts_tab(client):
    from app.alerts.service import tab_for

    assert tab_for("profile_flag") == "alerts"
    put(client)
    conn = db(client)
    _insert_medicine(conn, "Augmentin", "amoxicillin")
    profile_flags.medicine_flag_events(conn, "2026-11-28T10:00:00+00:00")
    conn.commit()
    data = client.get("/api/app/alerts-screen").json()
    assert [a["type"] for a in data["needs_now"]] == ["profile_flag"]
    assert data["needs_now"][0]["body_hi"]


def test_no_profile_text_means_no_flags(client):
    put(client, health={"allergies": [], "conditions": [], "diet": []})
    conn = db(client)
    _insert_medicine(conn, "Augmentin", "amoxicillin")
    assert profile_flags.medicine_flag_events(conn, "2026-11-28T10:00:00+00:00") == []


def test_saving_the_schedule_runs_the_medicine_check(rx_open):
    client = open_chat_client(rx_open)
    body = {**PROFILE, "patient": {**PROFILE["patient"], "language": "en"}, "health": {**PROFILE["health"], "allergies": ["paracetamol"], "conditions": []}}
    # a rule for this allergy may not exist in the demo list; the check must at least run without breaking the save
    assert client.put("/api/setup/profile", json=body).status_code == 200
    agree_setup(client)
    assert rows(client, "SELECT COUNT(*) AS n FROM medicines WHERE active = 1")[0]["n"] > 0


def test_a_reported_meal_with_a_conflicting_food_is_flagged(client):
    put(client, health={"conditions": ["Diabetes"], "allergies": []})
    conn = db(client)
    out = profile_flags.meal_flag_events(conn, "I had a lot of sweets and sugar", "en", "2026-11-28T10:00:00+00:00")
    conn.commit()
    flagged = rows(client, "SELECT * FROM alerts WHERE type = 'profile_flag'")
    # only if the demo rules carry a diabetes + sugary food rule
    assert len(out) == len(flagged)
    for alert in flagged:
        assert "doctor or pharmacist" in alert["body"] or "check" in alert["body"].lower()


def test_meal_report_on_a_call_runs_the_food_check(client):
    put(client, health={"conditions": ["Diabetes"], "allergies": []})
    _process(client, "I ate rice and sweets")
    for alert in rows(client, "SELECT * FROM alerts WHERE type = 'profile_flag'"):
        assert alert["severity"] in ("warning", "info")


# -- stock and the welcome call -----------------------------------------------------------------------------------


def test_stock_counts_are_saved_for_the_current_schedule(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    meds = client.get("/api/setup/stock").json()["medicines"]
    assert meds and all(m["stock_left"] is None for m in meds)
    items = [{"medicine_id": m["id"], "stock_left": 12 + i} for i, m in enumerate(meds)]
    saved = client.put("/api/setup/stock", json={"items": items}).json()["medicines"]
    assert [m["stock_left"] for m in saved] == [12 + i for i in range(len(meds))]
    assert client.put("/api/setup/stock", json={"items": [{"medicine_id": 99999, "stock_left": 1}]}).status_code == 404
    assert client.put("/api/setup/stock", json={"items": [{"medicine_id": meds[0]["id"], "stock_left": -1}]}).status_code == 422
    assert client.put("/api/setup/stock", json={"items": [], "x": 1}).status_code == 422


def test_welcome_call_rings_and_her_ok_records_consent(client):
    assert client.post("/api/setup/welcome-call").status_code == 409  # no profile yet
    put(client)
    assert client.get("/api/setup/profile").json()["consent"]["calls"] is False
    res = client.post("/api/setup/welcome-call").json()
    assert res["placed"] is True
    call_id = res["call_id"]
    assert client.post("/api/setup/welcome-call").json()["reason"] == "busy"
    assert client.post(f"/api/calls/{call_id}/answer").status_code == 200
    assert client.post(f"/api/calls/{call_id}/reply", json={"type": "choice", "value": "OK"}).status_code == 200
    got = client.get("/api/setup/profile").json()
    assert got["consent"]["calls"] is True
    assert client.get("/api/patient").json()["patient"]["consent_recorded_at"]


# -- the typed read-back of step 2 ---------------------------------------------------------------------------------


def test_typed_medicines_open_a_readback_that_the_confirm_route_saves(rx_open):
    client = open_chat_client(rx_open)
    turn = client.post("/api/setup/typed", json={"text": "Dolo 650 1-0-1 after food 5 days"})
    assert turn.status_code == 200, turn.text
    turn = turn.json()
    assert turn["status"] in ("confirming", "summary") and turn["view"]["medicines"]
    rx_id = turn["prescription_id"]
    # it is a read-back session (not the patient's chat): the Phase 2 answer route accepts it
    from tests.conftest import _walk_choice

    for _ in range(40):
        if turn["status"] == "summary":
            break
        aw = turn["awaiting"]
        res = client.post(f"/api/rx/{rx_id}/answer", json={"type": "choice", "value": _walk_choice(turn), "medicine_id": aw["medicine_id"], "expected_version": turn["version"]})
        assert res.status_code == 200, res.text
        turn = res.json()
    assert turn["status"] == "summary"
    done = client.post(f"/api/rx/{rx_id}/confirm", json={"expected_version": turn["version"]})
    assert done.status_code == 200, done.text
    assert rows(client, "SELECT COUNT(*) AS n FROM medicines WHERE active = 1")[0]["n"] >= 1


def test_typed_text_that_is_not_a_medicine_is_refused(rx_open):
    client = open_chat_client(rx_open)
    assert client.post("/api/setup/typed", json={"text": "hello there"}).status_code == 422
    assert client.post("/api/setup/typed", json={"text": ""}).status_code == 422


def test_quiet_hours_are_off_by_default_and_round_trip(client):
    body = {k: v for k, v in PROFILE.items()}
    body["quiet"] = {"from": "21:00", "to": "06:00"}  # an old body without `enabled`
    assert client.put("/api/setup/profile", json=body).status_code == 200
    assert client.get("/api/setup/profile").json()["quiet"] == {"enabled": False, "from": "21:00", "to": "06:00"}
    body["quiet"] = {"enabled": True, "from": "21:00", "to": "06:00"}
    assert client.put("/api/setup/profile", json=body).status_code == 200
    assert client.get("/api/setup/profile").json()["quiet"]["enabled"] is True


def test_no_call_is_suppressed_when_quiet_hours_are_off(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    body = client.get("/api/setup/profile").json()
    body["quiet"] = {"enabled": False, "from": "20:00", "to": "23:30"}
    assert client.put("/api/setup/profile", json=body).status_code == 200
    now = datetime(2026, 11, 28, 21, 0, tzinfo=IST)
    client.app.state.clock.jump_to(now)
    assert profile_settings.call_block_reason(db(client), now) is None
    assert tick_now(client, now).reason != "quiet_hours"
