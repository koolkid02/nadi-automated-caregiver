"""Backend gaps behind the four caregiver screens: caregiver phone and refill details, the took-it action, the pattern card's
honest effect, meal and generic names, and symptom labels on feelings."""

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.alerts import effects, orders
from app.alerts.service import create_alert
from app.calls import events
from app.clock import IST
from app.db.connection import connect, init_db
from app.demo_seed import seed_demo
from app.refdata.loader import get_reference_data
from tests.test_caregiver_app_api import NOW, db, iso, make_client, seed_meds

DATA = Path(__file__).resolve().parents[1] / "data"
REF = get_reference_data(DATA)


def times(c):
    conn = db(c)
    row = conn.execute("SELECT breakfast, bedtime FROM patients").fetchone()
    conn.close()
    return row["breakfast"], row["bedtime"]


def screen(c):
    return c.get("/api/app/alerts-screen").json()


# -- 1. alerts payload ---------------------------------------------------------------------------------------------------


def test_header_has_caregiver_phone_and_refill_details(settings):
    c = make_client(settings)
    ids = seed_meds(c)
    conn = db(c)
    conn.execute("UPDATE prescriptions SET doctor = 'Dr. Iyer', confirmed_at = ? WHERE id = 'rx1'", (iso(datetime(2026, 11, 2, 10, 0, tzinfo=IST)),))
    a = create_alert(conn, type="refill", title="Refill X", body="low", now_iso=iso(NOW), subject="X")
    orders.create_order_request(conn, {"id": 1}, ids[0], None, iso(NOW), alert_id=a.id, mode="approval")
    conn.commit()
    conn.close()
    out = screen(c)
    assert out["header"]["caregiver_phone"] == "+919123456780"
    card = out["needs_now"][0]
    assert card["details"] == {"pharmacy": "Partner pharmacy", "prescription": "Dr. Iyer, 2 Nov", "prescription_doctor": "Dr. Iyer",
                               "prescription_date": "2026-11-02", "estimated_cost": "[PRICE]"}


def test_refill_without_doctor_has_date_only_and_other_types_have_no_details(settings):
    c = make_client(settings)
    seed_meds(c)
    conn = db(c)
    create_alert(conn, type="refill", title="Refill X", body="low", now_iso=iso(NOW), subject="X")
    create_alert(conn, type="missed_meal", title="m", body="b", now_iso=iso(NOW), subject="lunch")
    conn.commit()
    conn.close()
    cards = {a["type"]: a for a in screen(c)["needs_now"]}
    assert cards["refill"]["details"]["prescription"] == "11 Dec"
    assert "details" not in cards["missed_meal"]


def test_approved_and_skipped_refills_stay_in_earlier_today_with_order_text(settings):
    c = make_client(settings)
    ids = seed_meds(c)
    conn = db(c)
    a = create_alert(conn, type="refill", title="Refill A", body="low", now_iso=iso(NOW), subject="A")
    b = create_alert(conn, type="refill", title="Refill B", body="low", now_iso=iso(NOW), subject="B")
    orders.create_order_request(conn, {"id": 1}, ids[0], None, iso(NOW), alert_id=a.id, mode="approval")
    orders.create_order_request(conn, {"id": 1}, ids[1], None, iso(NOW), alert_id=b.id, mode="approval")
    conn.commit()
    conn.close()
    assert c.post(f"/api/alerts/{a.id}/action", json={"action": "approve"}).status_code == 200
    assert c.post(f"/api/alerts/{b.id}/action", json={"action": "skip"}).status_code == 200
    out = screen(c)
    assert out["needs_now"] == []
    earlier = {x["title"]: x for x in out["earlier_today"]["alerts"]}
    assert earlier["Refill A"]["status"] == "approved" and earlier["Refill A"]["result_text"] == "Order placed · DEMO ORDER"
    assert earlier["Refill B"]["status"] == "skipped" and "result_text" not in earlier["Refill B"]
    assert earlier["Refill A"]["details"]["estimated_cost"] == "[PRICE]"


# -- 2. she took it ------------------------------------------------------------------------------------------------------


def _missed_alert(conn):
    return create_alert(conn, type="missed_dose", title="Morning not confirmed", body="b", now_iso=iso(NOW), subject="m").id


def test_took_records_the_missed_dose_as_taken_and_takes_stock_down(settings):
    c = make_client(settings)
    ids = seed_meds(c)
    conn = db(c)
    at = iso(datetime(2026, 12, 11, 8, 0, tzinfo=IST))
    conn.execute("INSERT INTO dose_events (medicine_id, scheduled_at, status) VALUES (?, ?, 'missed')", (ids[0], at))
    conn.execute("INSERT INTO dose_events (medicine_id, scheduled_at, status) VALUES (?, ?, 'missed')", (ids[1], at))
    conn.execute("INSERT INTO dose_events (medicine_id, scheduled_at, status) VALUES (?, ?, 'missed')", (ids[2], iso(datetime(2026, 12, 10, 8, 0, tzinfo=IST))))
    alert_id = _missed_alert(conn)
    conn.commit()
    conn.close()
    res = c.post(f"/api/alerts/{alert_id}/action", json={"action": "took"})
    assert res.status_code == 200 and res.json()["status"] == "handled" and res.json()["doses_recorded"] == 2
    conn = db(c)
    status = {r["medicine_id"]: r["status"] for r in conn.execute("SELECT medicine_id, status FROM dose_events")}
    assert status[ids[0]] == "taken" and status[ids[1]] == "taken" and status[ids[2]] == "missed"  # yesterday's stays missed
    stock = {r["id"]: r["stock_left"] for r in conn.execute("SELECT id, stock_left FROM medicines")}
    assert stock[ids[0]] == 6.0 and stock[ids[1]] == 37
    conn.close()
    again = c.post(f"/api/alerts/{alert_id}/action", json={"action": "took"})  # a repeat changes nothing
    assert again.status_code == 200 and "doses_recorded" not in again.json()
    conn = db(c)
    assert conn.execute("SELECT stock_left FROM medicines WHERE id = ?", (ids[0],)).fetchone()[0] == 6.0
    conn.close()


def test_took_with_a_real_slot_uses_the_stock_helper_and_marks_the_slot_taken(settings):
    c = make_client(settings)
    ids = seed_meds(c)
    conn = db(c)
    ring = iso(datetime(2026, 12, 11, 8, 30, tzinfo=IST))
    conn.execute("INSERT INTO dose_slots (patient_id, group_key, day, meal, phase, ring_at, items_json, status, created_at) "
                 "VALUES (1, 'k1', '2026-12-11', 'breakfast', 'after', ?, ?, 'missed', ?)",
                 (ring, json.dumps([{"medicine_id": ids[0], "name": "Amlodipine 5", "count": 2}]), ring))
    conn.execute("INSERT INTO dose_events (medicine_id, scheduled_at, status) VALUES (?, ?, 'missed')", (ids[0], ring))
    alert_id = _missed_alert(conn)
    conn.commit()
    conn.close()
    assert c.post(f"/api/alerts/{alert_id}/action", json={"action": "took"}).json()["doses_recorded"] == 1
    conn = db(c)
    assert conn.execute("SELECT status FROM dose_slots").fetchone()[0] == "taken"
    assert conn.execute("SELECT status FROM dose_events").fetchone()[0] == "taken"
    assert conn.execute("SELECT stock_left FROM medicines WHERE id = ?", (ids[0],)).fetchone()[0] == 5.0  # 7 - the slot's count of 2
    conn.close()


def test_took_is_only_for_missed_dose_alerts_and_handled_leaves_doses_alone(settings):
    c = make_client(settings)
    ids = seed_meds(c)
    conn = db(c)
    refill = create_alert(conn, type="refill", title="R", body="b", now_iso=iso(NOW), subject="r").id
    missed = _missed_alert(conn)
    conn.execute("INSERT INTO dose_events (medicine_id, scheduled_at, status) VALUES (?, ?, 'missed')", (ids[0], iso(datetime(2026, 12, 11, 8, 0, tzinfo=IST))))
    conn.commit()
    conn.close()
    assert c.post(f"/api/alerts/{refill}/action", json={"action": "took"}).status_code == 422
    assert c.post(f"/api/alerts/{missed}/action", json={"action": "handled"}).status_code == 200
    conn = db(c)
    assert conn.execute("SELECT status FROM dose_events").fetchone()[0] == "missed"  # plain handled records no dose
    conn.close()


# -- 3. pattern card -----------------------------------------------------------------------------------------------------


def _pattern(c, part):
    conn = db(c)
    alert = create_alert(conn, type="pattern", title="Pattern", body="b", now_iso=iso(NOW), subject=part)
    conn.commit()
    conn.close()
    return alert.id


def test_night_pattern_approve_moves_bedtime_thirty_minutes_earlier(settings):
    c = make_client(settings)
    alert_id = _pattern(c, "night")
    card = screen(c)["earlier_today"]["alerts"][0]
    assert card["pattern_change"] == {"mode": "shift", "part": "night", "from": "22:00", "to": "21:30"}
    res = c.post(f"/api/alerts/{alert_id}/action", json={"action": "approve"})
    assert res.json()["pattern_change"]["to"] == "21:30"
    assert times(c)[1] == "21:30"
    after = screen(c)["earlier_today"]["alerts"][0]  # a reload still says what happened
    assert after["status"] == "approved" and after["pattern_change"]["mode"] == "shift" and after["pattern_change"]["to"] == "21:30"


def test_night_pattern_skip_changes_nothing(settings):
    c = make_client(settings)
    alert_id = _pattern(c, "night")
    assert c.post(f"/api/alerts/{alert_id}/action", json={"action": "skip"}).status_code == 200
    assert times(c)[1] == "22:00"


def test_other_parts_are_noted_not_moved(settings):
    c = make_client(settings)
    alert_id = _pattern(c, "morning")
    assert screen(c)["earlier_today"]["alerts"][0]["pattern_change"]["mode"] == "noted"
    c.post(f"/api/alerts/{alert_id}/action", json={"action": "approve"})
    assert times(c) == ("08:00", "22:00")  # nothing moved
    conn = db(c)
    assert conn.execute("SELECT value FROM app_state WHERE key = 'pattern_pref:morning'").fetchone()[0] == "earlier_30"
    conn.close()
    assert screen(c)["earlier_today"]["alerts"][0]["pattern_change"]["mode"] == "noted"


def test_night_before_dinner_falls_back_to_noted():
    patient = {"bedtime": "20:45", "dinner": "20:30"}
    assert effects.proposal(patient, "night")["mode"] == "noted"
    assert effects.proposal({"bedtime": "21:00", "dinner": "20:30"}, "night") == {"mode": "shift", "part": "night", "from": "21:00", "to": "20:30"}


# -- 4. activity meal, medicines generic ---------------------------------------------------------------------------------


def test_checkins_carry_the_meal_and_medicines_the_generic_name(settings):
    c = make_client(settings)
    seed_meds(c)
    conn = db(c)
    conn.execute("INSERT INTO activity_events (patient_id, kind, value, said_quote, at) VALUES (1, 'meal', 'ate', 'idli', ?)", (iso(datetime(2026, 12, 11, 8, 40, tzinfo=IST)),))
    conn.execute("INSERT INTO activity_events (patient_id, kind, value, said_quote, at) VALUES (1, 'walk', 'walked', 'y', ?)", (iso(datetime(2026, 12, 11, 12, 0, tzinfo=IST)),))
    conn.execute("UPDATE medicines SET generic_ingredients = 'amlodipine' WHERE brand = 'Amlodipine 5'")
    conn.commit()
    conn.close()
    rows = {r["kind"]: r for r in c.get("/api/activity?date=2026-12-11").json()["checkins"]}
    assert rows["meal"]["meal"] == "breakfast" and rows["walk"]["meal"] is None
    by = {m["name"]: m for m in c.get("/api/medicines").json()["medicines"]}
    assert by["Amlodipine 5"]["generic_name"] == "amlodipine"
    assert by["Dolo 650"]["generic_name"]  # filled from the reference list when the row stores none
    assert by["Metformin"]["generic_name"] is None or isinstance(by["Metformin"]["generic_name"], str)


# -- 5. feeling labels ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text,label", [
    ("my knee hurts", "knee_pain"), ("ghutne mein dard", "knee_pain"), ("घुटने में दर्द", "knee_pain"),
    ("I am tired in the morning", "tired_morning"), ("subah thakaan lagti hai", "tired_morning"),
    ("I feel tired", "tired"), ("seene mein dard", "chest_pain"), ("I have chest pain", "chest_pain"),
    ("main theek hoon", None), ("hmm", None),
])
def test_feeling_label_en_and_hi(text, label):
    assert events.feeling_label(text, DATA) == label


def _mem():
    import tempfile
    path = Path(tempfile.mkdtemp()) / "t.db"
    init_db(path)
    conn = connect(path)
    conn.execute("PRAGMA foreign_keys = OFF")
    return conn


def test_process_transcript_stores_the_label_next_to_the_value():
    conn = _mem()
    events.process_transcript(conn, {"id": 1}, 5, "my knee hurts", "en", NOW, REF, DATA)
    row = conn.execute("SELECT kind, value, label FROM activity_events").fetchone()
    assert (row["kind"], row["value"], row["label"]) == ("feeling", "unwell", "knee_pain")
    assert conn.execute("SELECT COUNT(*) FROM call_events WHERE intent = 'feeling'").fetchone()[0] == 1
    conn.execute("DELETE FROM activity_events")
    events.process_transcript(conn, {"id": 1}, 5, "I feel tired", "en", NOW, REF, DATA)  # a generic bad feeling keeps one row, now labelled
    rows = conn.execute("SELECT value, label FROM activity_events").fetchall()
    assert [(r["value"], r["label"]) for r in rows] == [("unwell", "tired")]
    conn.execute("DELETE FROM activity_events")
    events.process_transcript(conn, {"id": 1}, 5, "main theek hoon", "hi", NOW, REF, DATA)
    assert conn.execute("SELECT value, label FROM activity_events").fetchone()["label"] is None


def test_chest_pain_is_a_labelled_feeling_and_still_alerts():
    conn = _mem()
    events.process_transcript(conn, {"id": 1}, 5, "seene mein dard", "hi", NOW, REF, DATA)
    assert conn.execute("SELECT label FROM activity_events WHERE kind = 'feeling'").fetchone()[0] == "chest_pain"
    assert conn.execute("SELECT COUNT(*) FROM alerts WHERE type = 'urgent'").fetchone()[0] == 1


def test_visit_summary_groups_feelings_by_label(settings):
    c = make_client(settings)
    seed_meds(c)
    conn = db(c)
    rows = [("knee_pain", "ghutne mein dard", 9), ("knee_pain", "knee hurts", 8), ("tired_morning", "subah thakaan", 7), (None, "feel off", 5)]
    for label, quote, day in rows:
        conn.execute("INSERT INTO activity_events (patient_id, kind, value, said_quote, at, label) VALUES (1, 'feeling', 'unwell', ?, ?, ?)",
                     (quote, iso(datetime(2026, 12, day, 9, 0, tzinfo=IST)), label))
    conn.commit()
    conn.close()
    felt = c.get("/api/visit-summary?since=2026-12-01").json()["sections"][0]["feelings"]
    assert [(f["label"], f["count"]) for f in felt] == [("knee_pain", 2), ("tired_morning", 1), (None, 1)]
    knee = felt[0]
    assert knee["last_quote"] == "ghutne mein dard" and knee["last_at"].startswith("2026-12-09")


# -- demo seed labels ----------------------------------------------------------------------------------------------------

LATE = datetime(2026, 12, 11, 19, 0, tzinfo=IST)


def _label_counts(conn):
    return {r[0]: r[1] for r in conn.execute("SELECT label, COUNT(*) FROM activity_events WHERE kind = 'feeling' GROUP BY label")}


def test_seed_labels_match_the_design_and_old_databases_are_topped_up(tmp_path):
    path = tmp_path / "s.sqlite3"
    init_db(path)
    conn = connect(path)
    seed_demo(conn, LATE)
    assert _label_counts(conn) == {"knee_pain": 4, "tired_morning": 3, "chest_pain": 1}
    assert conn.execute("SELECT COUNT(*) FROM activity_events WHERE kind = 'feeling' AND value IN ('knee pain', 'tired', 'chest pain')").fetchone()[0] == 8  # values kept
    total = conn.execute("SELECT COUNT(*) FROM activity_events").fetchone()[0]
    conn.execute("UPDATE activity_events SET label = NULL")  # a database seeded before labels existed
    conn.execute("DELETE FROM app_state WHERE key = 'demo_seed_labels'")
    conn.commit()
    assert seed_demo(conn, LATE) is False
    assert _label_counts(conn) == {"knee_pain": 4, "tired_morning": 3, "chest_pain": 1}
    assert conn.execute("SELECT COUNT(*) FROM activity_events").fetchone()[0] == total  # history not reseeded
    conn.execute("UPDATE activity_events SET label = NULL WHERE value = 'tired'")  # marker present: left as the family has it
    conn.commit()
    seed_demo(conn, LATE)
    assert _label_counts(conn).get(None) == 3
    conn.close()


def test_a_database_without_the_label_column_is_migrated(tmp_path):
    path = tmp_path / "old.sqlite3"
    raw = sqlite3.connect(path)
    raw.execute("CREATE TABLE activity_events (id INTEGER PRIMARY KEY AUTOINCREMENT, patient_id INTEGER NOT NULL, kind TEXT NOT NULL, value TEXT, said_quote TEXT, call_id INTEGER, at TEXT NOT NULL)")
    raw.commit()
    raw.close()
    init_db(path)
    conn = connect(path)
    assert "label" in {r["name"] for r in conn.execute("PRAGMA table_info(activity_events)")}
    conn.close()
