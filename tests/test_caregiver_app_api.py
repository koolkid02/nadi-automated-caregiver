"""Caregiver app read endpoints: shape with seeded rows, badge thresholds, urgent-first order, visit summary section order."""

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.alerts.service import create_alert
from app.clock import IST
from app.db.connection import connect
from app.main import create_app
from tests.conftest import RX_PROFILE, RX_NOW

NOW = datetime(2026, 12, 11, 15, 0, tzinfo=IST)


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def make_client(settings, consent=True, lang="en"):
    app = create_app(settings)
    c = TestClient(app)
    c.__enter__()
    saved = c.put("/api/patient", json={**RX_PROFILE, "language": lang, "consent_calls": True, "consent_caregiver_view": consent})
    assert saved.status_code == 200, saved.text
    app.state.clock.jump_to(NOW)
    return c


def db(c):
    return connect(c.app.state.settings.db_path)


def seed_meds(c):
    conn = db(c)
    conn.execute("INSERT INTO prescriptions (id, patient_id, source, provenance_kind, status, created_at, updated_at, confirmed_at) "
                 "VALUES ('rx1', 1, 'typed', 'live', 'confirmed', ?, ?, ?)", (iso(NOW), iso(NOW), iso(NOW)))
    rows = [("Amlodipine 5", "5 mg", '[["breakfast", 1]]', 1, 7.0), ("Metformin", "500 mg", '[["breakfast", 1], ["lunch", 1]]', 1, 38),
            ("Pantoprazole", "40 mg", '[["breakfast", 1]]', 1, 0), ("Amitriptyline", "10 mg", '[["dinner", 1]]', 0, 12),
            ("Dolo 650", "650 mg", '[["breakfast", 1]]', 1, 8.0)]
    ids = []
    for pos, (brand, strength, slots, voice, stock) in enumerate(rows):
        cur = conn.execute(
            "INSERT INTO medicines (prescription_id, patient_id, position, brand, strength, slots_json, food, origin, provenance_kind, active, "
            "created_at, stock_left, confirmed_by_voice) VALUES ('rx1', 1, ?, ?, ?, ?, 'PC', 'extracted', 'live', 1, ?, ?, ?)",
            (pos, brand, strength, slots, iso(NOW), stock, voice))
        ids.append(cur.lastrowid)
    conn.commit()
    conn.close()
    return ids


def test_medicines_shape_and_badges(settings):
    c = make_client(settings)
    seed_meds(c)
    conn = db(c)
    create_alert(conn, type="refill_request", title="Refill requested", body="Running low: Pantoprazole.", now_iso=iso(NOW),
                 subject="refill_request", quote="tablets over", quote_lang="en", quote_en="tablets over")
    conn.commit()
    conn.close()
    out = c.get("/api/medicines?patient_id=1").json()
    by = {m["name"]: m for m in out["medicines"]}
    assert by["Amlodipine 5"]["days_left"] == 7.0 and by["Amlodipine 5"]["badge"] == "refill_soon"  # exactly 7 days
    assert by["Dolo 650"]["days_left"] == 8.0 and by["Dolo 650"]["badge"] == "none"  # 8 days: no badge
    assert by["Pantoprazole"]["badge"] == "out_of_stock" and by["Pantoprazole"]["stock_pct"] == 0
    assert by["Metformin"]["days_left"] == 19.0 and by["Metformin"]["badge"] == "none"
    assert by["Metformin"]["timing"] == [{"meal": "breakfast", "count": 1}, {"meal": "lunch", "count": 1}]
    assert by["Metformin"]["food_rule"] == "PC"
    assert by["Dolo 650"]["purpose"] == "fever or pain"
    for key in ("id", "name", "strength", "purpose", "timing", "food_rule", "stock_left", "days_left", "stock_pct", "badge"):
        assert key in by["Metformin"]
    assert out["refill_request"]["quote"] == "tablets over" and out["refill_request"]["reason"].startswith("Running low")
    assert out["prescription"]["id"] == "rx1" and out["prescription"]["confirmed_by_voice"] is False  # Amitriptyline not by voice


def test_medicines_hindi_purpose(settings):
    c = make_client(settings, lang="hi")
    seed_meds(c)
    purpose = {m["name"]: m["purpose"] for m in c.get("/api/medicines").json()["medicines"]}["Dolo 650"]
    assert purpose and purpose != "fever or pain"


def test_consent_and_unknown_patient(settings):
    c = make_client(settings, consent=False)
    for url in ("/api/medicines", "/api/activity", "/api/visit-summary"):
        assert c.get(url).status_code == 403
    assert c.get("/api/medicines?patient_id=9").status_code == 404
    assert c.get("/api/app/alerts-screen").json()["hidden_by_consent"] is True


def test_alerts_screen_urgent_first_and_header(settings):
    c = make_client(settings)
    ids = seed_meds(c)
    conn = db(c)
    t0 = NOW - timedelta(hours=3)
    create_alert(conn, type="refill", severity="warning", title="Refill", body="low", now_iso=iso(t0), subject="a")
    create_alert(conn, type="missed_meal", severity="warning", title="Missed meal", body="skipped", now_iso=iso(t0 + timedelta(hours=1)), subject="lunch")
    create_alert(conn, type="urgent", severity="urgent", title="Urgent", body="chest", now_iso=iso(t0 - timedelta(hours=1)), subject="u", quote="x", quote_lang="en", quote_en="x")
    create_alert(conn, type="missed_dose", severity="warning", title="Missed dose", body="m", now_iso=iso(t0), subject="d")
    create_alert(conn, type="pattern", severity="info", title="Pattern", body="p", now_iso=iso(t0), subject="night")
    create_alert(conn, type="refill_request", title="Refill requested", body="b", now_iso=iso(t0), subject="rr")
    for mid in ids[:2]:
        conn.execute("INSERT INTO dose_events (medicine_id, scheduled_at, status) VALUES (?, ?, 'taken')", (mid, iso(NOW - timedelta(hours=5))))
    conn.commit()
    conn.close()
    out = c.get("/api/app/alerts-screen").json()
    assert [a["type"] for a in out["needs_now"]] == ["urgent", "missed_meal", "refill"]  # urgent first, no refill_request
    assert out["header"]["needs_count"] == 3
    assert out["header"]["patient_name"] == RX_PROFILE["name"] and out["header"]["medicine_count"] == 5
    assert out["header"]["doses_taken"] == 2 and out["header"]["doses_total"] == 6 and out["header"]["language"] == "en"
    assert out["header"]["date"] == "2026-12-11"
    assert {a["type"] for a in out["earlier_today"]["alerts"]} == {"missed_dose", "pattern"}
    assert len(out["earlier_today"]["taken"]) == 2
    for key in ("type", "severity", "title", "body", "quote", "quote_lang", "quote_en", "count", "status", "tab", "created_at"):
        assert key in out["needs_now"][0]
    plain = c.get("/api/alerts?patient_id=1").json()["alerts"]
    assert plain and "tab" in plain[0]


def test_activity_tiles_and_checkins(settings):
    c = make_client(settings, lang="hi")
    ids = seed_meds(c)
    conn = db(c)
    conn.execute("INSERT INTO activity_events (patient_id, kind, value, said_quote, at) VALUES (1, 'meal', 'ate', 'idli khaya', ?)", (iso(datetime(2026, 12, 11, 8, 40, tzinfo=IST)),))
    conn.execute("INSERT INTO activity_events (patient_id, kind, value, said_quote, at) VALUES (1, 'meal', 'skipped', 'bhookh nahi', ?)", (iso(datetime(2026, 12, 11, 13, 30, tzinfo=IST)),))
    conn.execute("INSERT INTO activity_events (patient_id, kind, value, said_quote, at) VALUES (1, 'walk', 'walked', 'tehla', ?)", (iso(datetime(2026, 12, 11, 12, 0, tzinfo=IST)),))
    create_alert(conn, type="missed_meal", title="Missed meal", body="b", now_iso=iso(datetime(2026, 12, 11, 13, 30, tzinfo=IST)), subject="lunch")
    conn.execute("INSERT INTO dose_events (medicine_id, scheduled_at, status) VALUES (?, ?, 'taken')", (ids[0], iso(datetime(2026, 12, 11, 8, 0, tzinfo=IST))))
    conn.commit()
    conn.close()
    out = c.get("/api/activity?patient_id=1&date=2026-12-11").json()
    assert [t["key"] for t in out["tiles"]] == ["breakfast", "lunch", "dinner", "walk", "water", "medicines"]
    t = {x["key"]: x for x in out["tiles"]}
    assert t["breakfast"]["state"] == "eaten" and t["breakfast"]["time"] == "08:40"
    assert t["lunch"]["state"] == "missed" and t["lunch"]["alerted"] is True
    assert t["dinner"]["state"] == "pending" and t["water"]["state"] == "none" and t["walk"]["state"] == "walked"
    assert t["medicines"]["value"] == {"taken": 1, "total": 6}
    assert out["next_checkin"]["meal"] in ("breakfast", "lunch", "dinner", "bedtime")
    assert len(out["checkins"]) == 3 and out["checkins"][0]["at"] >= out["checkins"][-1]["at"]
    skipped = [x for x in out["checkins"] if x["value"] == "skipped"][0]
    assert skipped["alert_sent"] is True and skipped["patient_line"] == "bhookh nahi" and skipped["patient_line_en"]
    assert out["alert_note"]["policy"] == "meal_missed_only"
    assert c.get("/api/activity?date=bad").status_code == 422


def test_visit_summary_section_order_and_content(settings):
    c = make_client(settings)
    ids = seed_meds(c)
    conn = db(c)
    for day in (9, 7, 5):
        conn.execute("INSERT INTO activity_events (patient_id, kind, value, said_quote, at) VALUES (1, 'feeling', 'unwell', 'knee hurts', ?)", (iso(datetime(2026, 12, day, 9, 0, tzinfo=IST)),))
    conn.execute("INSERT INTO activity_events (patient_id, kind, value, said_quote, at) VALUES (1, 'meal', 'skipped', 'no', ?)", (iso(datetime(2026, 12, 8, 13, 30, tzinfo=IST)),))
    conn.execute("INSERT INTO activity_events (patient_id, kind, value, said_quote, at) VALUES (1, 'walk', 'walked', 'y', ?)", (iso(datetime(2026, 12, 8, 18, 0, tzinfo=IST)),))
    for day, st in ((8, "taken"), (9, "taken"), (10, "missed")):
        conn.execute("INSERT INTO dose_events (medicine_id, scheduled_at, status) VALUES (?, ?, ?)", (ids[0], iso(datetime(2026, 12, day, 8, 0, tzinfo=IST)), st))
    conn.execute("INSERT INTO dose_events (medicine_id, scheduled_at, status) VALUES (?, ?, 'taken')", (ids[0], iso(datetime(2026, 1, 1, 8, 0, tzinfo=IST))))  # outside window
    conn.commit()
    conn.close()
    out = c.get("/api/visit-summary?patient_id=1&since=2026-12-01").json()
    sections = out["sections"]
    assert [s["key"] for s in sections] == ["felt", "medicines_taken", "meals_activity", "family_questions", "prescriptions", "doctor_reports"]
    felt = sections[0]
    assert felt["feelings"][0]["kind"] == "unwell" and felt["feelings"][0]["count"] == 3
    assert "not a diagnosis" in felt["disclaimer"]
    med = {m["name"]: m for m in sections[1]["medicines"]}["Amlodipine 5"]
    assert (med["taken"], med["expected"]) == (2, 3)
    assert sections[2]["missed_meals"]["total"] == 1 and sections[2]["walks"]["days"] == 1
    assert sections[3]["questions"] == []
    rx = sections[4]["prescriptions"][0]
    assert rx["medicine_count"] == 5 and rx["status"] == "confirmed"
    assert sections[5]["coming_later"] is True


def test_no_diagnosis_words_outside_disclaimer(settings):
    c = make_client(settings)
    seed_meds(c)
    for url in ("/api/medicines", "/api/activity", "/api/app/alerts-screen"):
        text = c.get(url).text.lower()
        assert "diagnos" not in text and "you have" not in text
    summary = c.get("/api/visit-summary").text.lower().replace("not a diagnosis", "")
    assert "diagnos" not in summary and "you have" not in summary


def test_doctor_on_medicines_and_visit_summary(settings):
    c = make_client(settings)
    seed_meds(c)
    conn = db(c)
    conn.execute("UPDATE prescriptions SET doctor = 'Dr. Iyer' WHERE id = 'rx1'")
    conn.commit()
    assert c.get("/api/medicines").json()["prescription"]["doctor"] == "Dr. Iyer"
    out = c.get("/api/visit-summary").json()
    assert out["doctor"] == "Dr. Iyer"
    rx = next(s for s in out["sections"] if s["key"] == "prescriptions")["prescriptions"]
    assert rx[0]["doctor"] == "Dr. Iyer"


def test_family_questions_add_list_delete(settings):
    c = make_client(settings)

    def questions():
        return next(s for s in c.get("/api/visit-summary").json()["sections"] if s["key"] == "family_questions")["questions"]

    assert questions() == []
    added = c.post("/api/visit-summary/questions", json={"text": "  Can she take it with tea?  "})
    assert added.status_code == 200 and added.json()["text"] == "Can she take it with tea?"
    assert [q["text"] for q in questions()] == ["Can she take it with tea?"]
    for bad in ("", "   ", "x" * 301):
        assert c.post("/api/visit-summary/questions", json={"text": bad}).status_code == 422
    assert c.post("/api/visit-summary/questions", json={"text": "x" * 300}).status_code == 200
    qid = added.json()["id"]
    assert c.delete(f"/api/visit-summary/questions/{qid}").status_code == 200
    assert c.delete(f"/api/visit-summary/questions/{qid}").status_code == 404
    assert len(questions()) == 1


def test_family_questions_need_consent(settings):
    c = make_client(settings, consent=False)
    assert c.post("/api/visit-summary/questions", json={"text": "hello"}).status_code == 403
    assert c.delete("/api/visit-summary/questions/1").status_code == 403
    assert c.post("/api/visit-summary/questions?patient_id=9", json={"text": "hello"}).status_code == 404


def test_visit_summary_default_window_is_30_days_inclusive(settings):
    c = make_client(settings)
    out = c.get("/api/visit-summary?patient_id=1").json()
    since, until = datetime.fromisoformat(out["since"]).date(), datetime.fromisoformat(out["until"]).date()
    assert (until - since).days + 1 == 30
    assert out["sections"][2]["walks"]["of_days"] == 30


def test_activity_checkin_uses_the_stored_translation(settings):
    c = make_client(settings, lang="hi")
    conn = db(c)
    conn.execute("INSERT INTO activity_events (patient_id, kind, value, said_quote, quote_en, at) VALUES (1, 'water', 'drank', 'do gilas paani piya', 'I drank two glasses of water.', ?)", (iso(datetime(2026, 12, 11, 11, 0, tzinfo=IST)),))
    conn.commit()
    conn.close()
    out = c.get("/api/activity?date=2026-12-11").json()
    water = [x for x in out["checkins"] if x["kind"] == "water"][0]
    assert water["patient_line_en"] == "I drank two glasses of water."
