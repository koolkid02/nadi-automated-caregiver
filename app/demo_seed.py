"""Demo seed for the caregiver screens (demo mode only: no Sarvam key, NADI_SEED_DEMO not "0").

Fills the one demo patient with what the Main, Medicines, Activity and VisitPrep designs show: four medicines, 30 days
of dose history, activity and call events, and the open alerts. English and Hindi only (romanized Hindi, quote_lang hi).

* It reuses the single patient row through repo.upsert_patient. No second patient system.
* It runs once. A marker in app_state ("demo_seed") is written with the rows; a later start does nothing.
* It never touches a real patient: if a patient row exists without the marker, it does nothing.
* Alerts are written only through app.alerts.service.create_alert (the one alert writer).
* Prices stay placeholders: no amount is ever written, only "[PRICE]" in text and the DEMO partner on orders.
"""

import json
import logging
import sqlite3
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from app.alerts import orders
from app.alerts.service import create_alert
from app.clock import IST
from app.db import repo
from app.patients import CONSENT_TEXT_VERSION

log = logging.getLogger("nadi")

MARKER_KEY = "demo_seed"
MARKER_VALUE = "v1"
DEMO_RX_ID = "demo-seed-rx"
DEMO_DOCTOR = "Dr. Iyer"
QUESTIONS_KEY = "demo_seed_questions"
LABELS_KEY = "demo_seed_labels"
# the seeded feelings' value -> symptom label (activity_events.label), also used to top up an older demo database
FEELING_LABELS = {"knee pain": "knee_pain", "tired": "tired_morning", "chest pain": "chest_pain"}
DEMO_QUESTIONS = (
    "She often skips lunch. Is the afternoon Metformin timing still right?",
    "Can the night tablet move earlier? She misses it often.",
)
DEMO_SOURCE = "demo-seed"
PATIENT_ID = 1

PATIENT = {
    "name": "Kamala Rao",
    "phone": "+919999900001",
    "language": "hi",
    "caregiver_name": "Ravi Rao",
    "caregiver_phone": "+919999900002",
    "breakfast": "08:00",
    "lunch": "13:30",
    "dinner": "20:30",
    "bedtime": "21:00",
}

# (brand, strength, generic, form, pattern, slots, food, stock_left, daily_qty, scheduled HH:MM IST)
MEDICINES: tuple[dict[str, Any], ...] = (
    {"brand": "Amlodipine", "strength": "5 mg", "generic": "amlodipine", "pattern": "1-0-0",
     "slots": [["breakfast", 1]], "food": "PC", "stock": 6, "daily": 1, "at": "08:00"},
    {"brand": "Metformin", "strength": "500 mg", "generic": "metformin", "pattern": "1-1-0",
     "slots": [["breakfast", 1], ["lunch", 1]], "food": "PC", "stock": 38, "daily": 2, "at": "08:00"},
    {"brand": "Pantoprazole", "strength": "40 mg", "generic": "pantoprazole", "pattern": "1-0-0",
     "slots": [["breakfast", 1]], "food": "AC", "stock": 0, "daily": 1, "at": "07:30"},
    {"brand": "Amitriptyline", "strength": "10 mg", "generic": "amitriptyline", "pattern": "0-0-0-1",
     "slots": [["bedtime", 1]], "food": "PC", "stock": 12, "daily": 1, "at": "21:00"},
)
MED = {"amlo": 0, "metf": 1, "panto": 2, "amitr": 3}

# Past 30 full days: index i is "i + 1 days ago" (i = 0 is yesterday). Missed sets are fixed so counts are exact.
PAST_DAYS = 30
MISSED: dict[str, set[int]] = {
    "amlo": {15, 13, 22},                 # 27 of 30 taken
    "panto": {9, 7, 11, 16, 21, 26},     # 24 of 30 taken
    "amitr": {1, 3, 5, 8, 12, 17, 20, 25},  # 22 of 30; 3 of the last 7 nights (i 0..6)
    "metf_am": {3, 9, 14, 19, 27},       # morning Metformin: 5 missed
    "metf_pm": {6, 18, 24},              # afternoon Metformin: 3 missed; 52 of 60 taken in total
}
WALK_DAYS = {0, 2, 3, 5, 6, 8, 9, 10, 12, 13, 15, 16, 18, 19, 21, 23, 26, 28}  # 18 of 30
LUNCH_SKIPPED_DAYS = {8, 22}  # with today's skipped lunch: 3 in 30 days
WATER_DAYS = {1, 4, 7, 14, 22}
KNEE_DAYS = (1, 5, 12, 20)  # i=1 is "2 days ago" = 9 Dec, the last knee pain
TIRED_DAYS = (3, 9, 17)     # i=3 is 7 Dec, the last tired day

def _utc(day: date, hhmm: str) -> str:
    hour, minute = (int(part) for part in hhmm.split(":"))
    return datetime.combine(day, time(hour, minute), tzinfo=IST).astimezone(timezone.utc).isoformat()


def _demo_present(conn: sqlite3.Connection) -> bool:
    if conn.execute("SELECT 1 FROM app_state WHERE key = ?", (MARKER_KEY,)).fetchone():
        return True
    return conn.execute("SELECT 1 FROM patients WHERE id = ?", (PATIENT_ID,)).fetchone() is not None


def seed_demo(conn: sqlite3.Connection, now: datetime | None = None) -> bool:
    """Fill the demo patient once. True when this call seeded it; False when it did nothing (already seeded, or a real
    patient exists). Safe to call on every start."""
    now = (now or datetime.now(IST)).astimezone(IST)
    if _demo_present(conn):
        _top_up(conn, now)
        return False
    now_iso = now.astimezone(timezone.utc).isoformat()
    values = {**PATIENT, "consent_calls": True, "consent_caregiver_view": True, "consent_text_version": CONSENT_TEXT_VERSION}
    patient = repo.upsert_patient(conn, values, now_iso)
    try:
        conn.execute("BEGIN IMMEDIATE")
        _write_demo(conn, now, now_iso, patient)
        conn.execute("INSERT INTO app_state (key, value) VALUES (?, ?)", (MARKER_KEY, MARKER_VALUE))
        # The family calls her Amma (the Activity tab's speaker label). Equal quiet times = no quiet hours in the demo.
        conn.execute(
            "INSERT OR IGNORE INTO patient_profile (patient_id, nickname, quiet_from, quiet_to, updated_at) VALUES (1, 'Amma', '00:00', '00:00', ?)",
            (now_iso,),
        )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        conn.execute("DELETE FROM patients WHERE id = ?", (PATIENT_ID,))  # only ever the row this call created
        conn.commit()
        raise
    log.info("demo seed written")
    return True


def _write_demo(conn: sqlite3.Connection, now: datetime, now_iso: str, patient: dict[str, Any]) -> None:
    conn.execute(
        "INSERT INTO prescriptions (id, patient_id, source, sample_id, provenance_kind, status, session_json, version, "
        "photo_name, created_at, updated_at, confirmed_at, doctor) VALUES (?, ?, 'typed', NULL, 'hand_written', 'confirmed', NULL, 0, "
        "NULL, ?, ?, ?, ?)",
        (DEMO_RX_ID, PATIENT_ID, now_iso, now_iso, now_iso, DEMO_DOCTOR),
    )
    med_ids = [_insert_medicine(conn, position, spec, now_iso) for position, spec in enumerate(MEDICINES)]
    _write_dose_events(conn, now, med_ids)
    _write_activity(conn, now)
    _write_alerts(conn, now_iso, patient, med_ids[MED["panto"]])
    _write_questions(conn, now_iso)


def _write_questions(conn: sqlite3.Connection, now_iso: str) -> None:
    conn.executemany("INSERT INTO family_questions (patient_id, text, created_at) VALUES (?, ?, ?)", [(PATIENT_ID, q, now_iso) for q in DEMO_QUESTIONS])
    conn.execute("INSERT OR IGNORE INTO app_state (key, value) VALUES (?, 'v1')", (QUESTIONS_KEY,))


def _top_up(conn: sqlite3.Connection, now: datetime) -> None:
    """An already-seeded database gets the doctor, the two demo questions and the feeling labels once, without reseeding any history."""
    if conn.execute("SELECT 1 FROM prescriptions WHERE id = ?", (DEMO_RX_ID,)).fetchone() is None:
        return  # a real patient, not the demo
    conn.execute("UPDATE prescriptions SET doctor = ? WHERE id = ? AND doctor IS NULL", (DEMO_DOCTOR, DEMO_RX_ID))
    for quote, english in QUOTE_EN.items():  # translations stored with the seeded quotes
        conn.execute("UPDATE activity_events SET quote_en = ? WHERE said_quote = ? AND quote_en IS NULL", (english, quote))
    if conn.execute("SELECT 1 FROM app_state WHERE key = ?", (QUESTIONS_KEY,)).fetchone() is None:
        _write_questions(conn, now.astimezone(timezone.utc).isoformat())
    if conn.execute("SELECT 1 FROM app_state WHERE key = ?", (LABELS_KEY,)).fetchone() is None:
        for value, name in FEELING_LABELS.items():  # label the seeded feelings only; real ones keep what was recorded
            conn.execute("UPDATE activity_events SET label = ? WHERE kind = 'feeling' AND value = ? AND label IS NULL", (name, value))
        conn.execute("INSERT OR IGNORE INTO app_state (key, value) VALUES (?, 'v1')", (LABELS_KEY,))
    conn.commit()


def _insert_medicine(conn: sqlite3.Connection, position: int, spec: dict[str, Any], now_iso: str) -> int:
    cur = conn.execute(
        "INSERT INTO medicines (prescription_id, patient_id, position, brand, matched_brand, generic_ingredients, strength, "
        "form, dose_count, pattern_code, slots_json, food, is_sos, unsupported_reason, duration_days, ongoing, origin, "
        "provenance_kind, original_json, active, created_at, stock_left, daily_qty, source_rx_id, confirmed_by_voice) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 'tablet', 1, ?, ?, ?, 0, NULL, NULL, 1, 'extracted', 'hand_written', NULL, 1, ?, ?, ?, ?, 0)",
        (DEMO_RX_ID, PATIENT_ID, position, spec["brand"], spec["brand"], spec["generic"], spec["strength"], spec["pattern"],
         json.dumps(spec["slots"]), spec["food"], now_iso, spec["stock"], spec["daily"], DEMO_SOURCE),
    )
    return int(cur.lastrowid)


def _write_dose_events(conn: sqlite3.Connection, now: datetime, med_ids: list[int]) -> None:
    today = now.date()
    rows: list[tuple[int, str, str]] = []  # (medicine_id, scheduled_at, status)

    def add(med_key: str, days_ago_index: int, hhmm: str, status: str, med: int | None = None) -> None:
        day = today - timedelta(days=days_ago_index + 1)
        rows.append((med_ids[MED[med_key]] if med is None else med, _utc(day, hhmm), status))

    for i in range(PAST_DAYS):
        add("amlo", i, "08:00", "missed" if i in MISSED["amlo"] else "taken")
        add("panto", i, "07:30", "missed" if i in MISSED["panto"] else "taken")
        add("amitr", i, "21:00", "missed" if i in MISSED["amitr"] else "taken")
        add("metf", i, "08:00", "missed" if i in MISSED["metf_am"] else "taken")
        add("metf", i, "13:30", "missed" if i in MISSED["metf_pm"] else "taken")

    # Today: only the doses whose time has already passed, as the design shows them (Amlodipine 8:05, Pantoprazole 7:30,
    # Metformin morning not confirmed, Metformin afternoon 1:40 PM taken).
    now_utc = now.astimezone(timezone.utc).isoformat()
    for med_key, hhmm, status in (
        ("panto", "07:30", "taken"),
        ("amlo", "08:00", "taken"),
        ("metf", "08:00", "missed"),
        ("metf", "13:30", "taken"),
    ):
        if _utc(today, hhmm) <= now_utc:
            rows.append((med_ids[MED[med_key]], _utc(today, hhmm), status))

    conn.executemany(
        "INSERT INTO dose_events (medicine_id, scheduled_at, status, call_id) VALUES (?, ?, ?, NULL)", rows
    )


def _activity_rows(now: datetime) -> list[tuple[str, str, str | None, str]]:
    """(kind, value, said_quote, at) for every activity event, past days first, then today's events that have passed."""
    today = now.date()
    out: list[tuple[str, str, str | None, str]] = []
    for i in range(PAST_DAYS):
        day = today - timedelta(days=i + 1)
        if i in WALK_DAYS:
            out.append(("walk", "walked", "haan, mandir tak gayi thi", _utc(day, "18:10")))
        if i in LUNCH_SKIPPED_DAYS:
            out.append(("meal", "skipped", "aaj khana nahi khaya, bhookh nahi hai", _utc(day, "13:30")))
        if i in WATER_DAYS:
            out.append(("water", "drank", "do gilas paani piya", _utc(day, "11:00")))
        if i in KNEE_DAYS:
            out.append(("feeling", "knee pain", "ghutne mein dard", _utc(day, "09:00")))
        if i in TIRED_DAYS:
            out.append(("feeling", "tired", "subah thakaan lagti hai", _utc(day, "09:00")))
    todays = (
        ("meal", "ate", "nashta kar liya", "08:40"),
        ("meal", "skipped", "aaj khana nahi khaya, bhookh nahi hai", "13:30"),
        ("feeling", "chest pain", "seene mein dard", "10:30"),
        ("water", "drank", "do gilas paani piya", "11:00"),
        ("walk", "walked", "haan, mandir tak gayi thi", "18:10"),
    )
    now_utc = now.astimezone(timezone.utc).isoformat()
    for kind, value, quote, hhmm in todays:
        at = _utc(today, hhmm)
        if at <= now_utc:
            out.append((kind, value, quote, at))
    return out


# call_events intent for each activity, the same mapping app/calls/events.py uses
_INTENT = {("meal", "ate"): "ate", ("meal", "skipped"): "skipped_meal", ("walk", "walked"): "walked",
           ("water", "drank"): "other", ("feeling", "knee pain"): "feeling", ("feeling", "tired"): "feeling",
           ("feeling", "chest pain"): "urgent_symptom"}


QUOTE_EN: dict[str, str] = {'haan, mandir tak gayi thi': 'Yes, I walked as far as the temple.', 'aaj khana nahi khaya, bhookh nahi hai': 'I did not eat today, I am not hungry.', 'do gilas paani piya': 'I drank two glasses of water.', 'ghutne mein dard': 'My knee hurts.', 'subah thakaan lagti hai': 'I feel tired in the morning.', 'nashta kar liya': 'I have had my breakfast.', 'seene mein dard': 'I have pain in my chest.'}


def _write_activity(conn: sqlite3.Connection, now: datetime) -> None:
    rows = _activity_rows(now)
    conn.executemany(
        "INSERT INTO activity_events (patient_id, kind, value, said_quote, call_id, at, label, quote_en) VALUES (?, ?, ?, ?, NULL, ?, ?, ?)",
        [(PATIENT_ID, kind, value, quote, at, FEELING_LABELS.get(value) if kind == "feeling" else None, QUOTE_EN.get(quote or ""))
         for kind, value, quote, at in rows],
    )
    conn.execute("INSERT OR IGNORE INTO app_state (key, value) VALUES (?, 'v1')", (LABELS_KEY,))
    conn.executemany(
        "INSERT INTO call_events (patient_id, call_id, intent, quote, at) VALUES (?, NULL, ?, ?, ?)",
        [(PATIENT_ID, _INTENT[(kind, value)], quote, at) for kind, value, quote, at in rows if (kind, value) in _INTENT],
    )


def _write_alerts(conn: sqlite3.Connection, now_iso: str, patient: dict[str, Any], panto_id: int) -> None:
    """The open cards from the designs, in Hindi and English. Every row goes through create_alert."""
    create_alert(
        conn, type="urgent", severity="urgent", title="Amma mentioned chest pain", now_iso=now_iso,
        body="On the 10:30 call she said \"seene mein dard\" (chest pain). Nadi asked her to see a doctor right away. "
             "Family was alerted.",
        subject="chest-pain", quote="seene mein dard", quote_lang="hi", quote_en="I have pain in my chest.",
        patient_id=PATIENT_ID,
    )
    create_alert(
        conn, type="missed_meal", severity="warning", title="Amma skipped lunch", now_iso=now_iso,
        body="She said \"aaj khana nahi khaya, bhookh nahi hai\" (not hungry). Her afternoon Metformin is best taken after food.",
        subject="lunch", quote="aaj khana nahi khaya, bhookh nahi hai", quote_lang="hi",
        quote_en="I have not eaten today, I am not hungry.", patient_id=PATIENT_ID,
    )
    create_alert(
        conn, type="refill", severity="warning", title="Amlodipine 5 mg is running low", now_iso=now_iso,
        body="6 tablets left, about 6 days. Reorder 2 strips, same as last time? Estimated cost [PRICE].",
        subject="Amlodipine", patient_id=PATIENT_ID,
    )
    create_alert(
        conn, type="missed_dose", severity="warning", title="Morning Metformin not confirmed", now_iso=now_iso,
        body="Nadi called at 8:00 and 8:15. No answer either time.", subject="metformin-morning", patient_id=PATIENT_ID,
    )
    create_alert(
        conn, type="pattern", severity="warning", title="Night doses are often missed", now_iso=now_iso,
        body="3 of the last 7 nights. Move the reminder from 9:00 PM to 8:30 PM, right after dinner?",
        subject="night", patient_id=PATIENT_ID,
    )
    refill = create_alert(
        conn, type="refill_request", severity="warning", title="Pantoprazole 40 mg is out of stock", now_iso=now_iso,
        body="Pantoprazole 40 mg ran out (0 left). A pending order is waiting for your approval. "
             "Estimated cost [PRICE] (DEMO).",
        subject="refill_request", quote="dawai khatam ho gayi, mangwani hai", quote_lang="hi",
        quote_en="The medicine is finished, it needs to be ordered.", patient_id=PATIENT_ID,
    )
    orders.create_order_request(conn, patient, panto_id, None, now_iso, alert_id=refill.id, mode="approval")
