"""Read endpoints for the caregiver app screens (Alerts, Medicines, Activity, Visit summary).

Each returns exactly what its screen shows, from the database; no demo text lives here. English and Hindi only: the
patient's language is passed through, never translated here. Consent follows caregiver.py: urgent and always-visible alerts
show regardless; everything else about the patient needs consent_caregiver_view (403 otherwise). Nadi never diagnoses: the
only such word is in the visit summary's fixed disclaimer.
"""

import json
import sqlite3
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.alerts import effects, orders, rules
from app.api.caregiver import CONSENT_OFF, NO_PROFILE, _alert_out, _visible, COLS
from app.clock import IST
from app.db.connection import connect
from app import profile_settings
from app.db.repo import get_patient
from app.calls import events as call_events
from app.refdata.loader import ReferenceData, get_reference_data

router = APIRouter()

PATIENT_ID = 1  # one patient per install (patients.id is always 1)
NEEDS_TYPES = ("urgent", "missed_meal", "refill", "profile_flag", "family_message")
EARLIER_TYPES = ("missed_dose", "pattern")
PHARMACY_NAME = "Partner pharmacy"
PRICE_PLACEHOLDER = "[PRICE]"  # no price is ever invented
SEVERITY_RANK = {"urgent": 0, "warning": 1, "info": 2}
STOCK_BASIS_DAYS = 30  # stock_pct is stock_left against a 30-day supply
REFILL_SOON_DAYS = rules.LOW_STOCK_DAYS
MEALS = ("breakfast", "lunch", "dinner")
ALERT_NOTE = "meal_missed_only"  # the only activity that raises an alert; walks and water are just logged
ALERT_NOTE_TEXT = "You get an alert only when a meal is missed. Walks and water are just logged."
FEELING_DISCLAIMER = "Her words from check-in calls. Recorded by Nadi, not a diagnosis."
DEFAULT_SINCE_DAYS = 30
# activity (kind, value) -> phrase-file name, for the English gloss of a spoken line
_GLOSS_NAME = {
    ("meal", "ate"): "ate", ("meal", "skipped"): "skipped_meal", ("walk", "walked"): "walked",
    ("water", "drank"): "drank", ("feeling", "good"): "feeling_good", ("feeling", "unwell"): "feeling_bad",
}


# -- helpers ---------------------------------------------------------------------------------------------------


def _open(request: Request) -> sqlite3.Connection:
    return connect(request.app.state.settings.db_path)


def _ref(request: Request) -> ReferenceData:
    state = request.app.state
    ref = getattr(state, "ref", None)
    return ref if ref is not None else get_reference_data(state.settings.nadi_data_dir)


def _patient(conn: sqlite3.Connection, patient_id: int | None) -> dict[str, Any]:
    """The current patient (one per install). A patient_id that is not theirs is a 404."""
    patient = get_patient(conn)
    if patient is None or (patient_id is not None and patient_id != PATIENT_ID):
        raise HTTPException(status_code=404, detail=NO_PROFILE)
    return {**patient, "id": PATIENT_ID}


def _need_consent(patient: dict[str, Any]) -> None:
    if not patient["consent_caregiver_view"]:
        raise HTTPException(status_code=403, detail=CONSENT_OFF)


def _aware(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _ist(value: str) -> datetime:
    return _aware(value).astimezone(IST)


def _day_bounds(day: date) -> tuple[str, str]:
    start = datetime.combine(day, time.min, tzinfo=IST).astimezone(timezone.utc)
    return start.isoformat(), (start + timedelta(days=1)).isoformat()


def _parse_day(value: str | None, default: date) -> date:
    if not value:
        return default
    try:
        return datetime.fromisoformat(value).astimezone(IST).date() if "T" in value else date.fromisoformat(value)
    except ValueError:
        raise HTTPException(status_code=422, detail="date must be YYYY-MM-DD") from None


def _name(row: sqlite3.Row) -> str:
    return row["matched_brand"] or row["brand"]


def _slots(row: sqlite3.Row) -> list[list[Any]]:
    try:
        return json.loads(row["slots_json"] or "[]")
    except ValueError:
        return []


def _active_medicines(conn: sqlite3.Connection, patient_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM medicines WHERE patient_id = ? AND active = 1 ORDER BY position, id", (patient_id,)).fetchall()


def _today(request: Request) -> date:
    return request.app.state.clock.now().astimezone(IST).date()


def _doses_today(conn: sqlite3.Connection, patient_id: int, day: date) -> tuple[int, int]:
    """(taken, expected) for one IST day: expected is the schedule's slots per day, or more if more events exist."""
    start, end = _day_bounds(day)
    events = conn.execute(
        "SELECT d.status FROM dose_events d JOIN medicines m ON m.id = d.medicine_id "
        "WHERE m.patient_id = ? AND d.scheduled_at >= ? AND d.scheduled_at < ?", (patient_id, start, end)).fetchall()
    taken = sum(1 for e in events if e["status"] == "taken")
    scheduled = sum(len(_slots(m)) for m in _active_medicines(conn, patient_id) if not m["is_sos"])
    return taken, max(scheduled, len(events))


# -- Alerts screen ---------------------------------------------------------------------------------------------


def _taken_list(conn: sqlite3.Connection, patient_id: int, day: date) -> list[dict[str, Any]]:
    start, end = _day_bounds(day)
    rows = conn.execute(
        "SELECT d.id, d.scheduled_at, m.brand, m.matched_brand, m.strength FROM dose_events d JOIN medicines m ON m.id = d.medicine_id "
        "WHERE m.patient_id = ? AND d.status = 'taken' AND d.scheduled_at >= ? AND d.scheduled_at < ? ORDER BY d.scheduled_at",
        (patient_id, start, end)).fetchall()
    return [{"medicine": _name(r), "strength": r["strength"], "status": "taken", "at": r["scheduled_at"]} for r in rows]


def _rx_line(conn: sqlite3.Connection, patient_id: int) -> tuple[str | None, str | None]:
    """(doctor, confirmed date) of the latest confirmed prescription."""
    rx = conn.execute("SELECT doctor, confirmed_at FROM prescriptions WHERE patient_id = ? AND status = 'confirmed' "
                      "ORDER BY confirmed_at DESC, created_at DESC LIMIT 1", (patient_id,)).fetchone()
    return (rx["doctor"], rx["confirmed_at"]) if rx else (None, None)


def _refill_details(conn: sqlite3.Connection, patient_id: int) -> dict[str, Any]:
    """The rows under a refill card: partner pharmacy, which prescription it follows, the price placeholder."""
    doctor, when = _rx_line(conn, patient_id)
    doctor = (doctor or "").strip() or None
    day = _ist(when).date() if when else None
    text = ", ".join(part for part in (doctor, f"{day.day} {day.strftime('%b')}" if day else None) if part) or None
    return {"pharmacy": PHARMACY_NAME, "prescription": text, "prescription_doctor": doctor,
            "prescription_date": day.isoformat() if day else None, "estimated_cost": PRICE_PLACEHOLDER}


def _alert_card(conn: sqlite3.Connection, patient: dict[str, Any], row: sqlite3.Row) -> dict[str, Any]:
    """_alert_out plus what its card needs: refill details and order result, the pattern change it would make or made."""
    out = _alert_out(row)
    if row["type"] in ("refill", "refill_request"):
        out["details"] = _refill_details(conn, patient["id"])
        if conn.execute("SELECT 1 FROM orders WHERE alert_id = ? AND status = 'placed'", (row["id"],)).fetchone():
            out["result_text"] = orders.PLACED_TEXT
    elif row["type"] == "pattern":
        out["pattern_change"] = effects.stored_change(conn, row["id"]) if row["status"] == "approved" else effects.proposal(patient, effects.part_of(row))
    return out


@router.get("/api/app/alerts-screen")
def alerts_screen(request: Request, patient_id: int | None = None) -> dict[str, Any]:
    conn = _open(request)
    try:
        patient = _patient(conn, patient_id)
        consent = bool(patient["consent_caregiver_view"])
        day = _today(request)
        start, end = _day_bounds(day)
        rows = [r for r in conn.execute(f"SELECT {COLS} FROM alerts WHERE patient_id = ? ORDER BY id DESC", (patient["id"],)) if _visible(r, consent)]
        needs = [r for r in rows if r["status"] == "open" and r["type"] in NEEDS_TYPES]
        needs.sort(key=lambda r: (SEVERITY_RANK.get(r["severity"], 3), -_aware(r["created_at"]).timestamp()))
        def _today_stamp(r: sqlite3.Row) -> bool:
            return _ist(r["acknowledged_at"] or r["created_at"]).date() == day

        earlier = [r for r in rows if (r["type"] in EARLIER_TYPES and (r["status"] == "open" or _today_stamp(r)))
                   or (r["type"] == "refill" and r["status"] in ("approved", "skipped") and _today_stamp(r))]
        taken, total = _doses_today(conn, patient["id"], day) if consent else (None, None)
        medicine_count = len(_active_medicines(conn, patient["id"])) if consent else None
        return {
            "header": {
                "patient_name": patient["name"], "medicine_count": medicine_count, "language": patient["language"],
                "date": day.isoformat(), "doses_taken": taken, "doses_total": total, "needs_count": len(needs),
                "caregiver_phone": (patient.get("caregiver_phone") or "").strip() or None,
            },
            "needs_now": [_alert_card(conn, patient, r) for r in needs],
            "earlier_today": {
                "alerts": [_alert_card(conn, patient, r) for r in earlier],
                "taken": _taken_list(conn, patient["id"], day) if consent else [],
            },
            "hidden_by_consent": not consent,
        }
    finally:
        conn.close()


# -- Medicines screen ------------------------------------------------------------------------------------------


def _purpose(row: sqlite3.Row, lang: str, ref: ReferenceData) -> str | None:
    drug = ref.drugs_by_brand.get(_name(row).lower())
    if drug is None or drug.sensitivity != "none" or not drug.patient_purpose:
        return None
    return drug.patient_purpose if lang == "en" else ref.purposes.get(drug.patient_purpose)


def _generic(row: sqlite3.Row, ref: ReferenceData) -> str | None:
    """The generic name: what the prescription row stores, else the reference list's entry for the brand."""
    stored = (row["generic_ingredients"] or "").strip()
    if stored:
        return stored
    drug = ref.drugs_by_brand.get(_name(row).lower())
    return (drug.generic_ingredients or "").strip() or None if drug else None


def _medicine_out(row: sqlite3.Row, lang: str, ref: ReferenceData) -> dict[str, Any]:
    stock = row["stock_left"]
    per_day = orders.daily_qty(row)
    left = rules.days_left(row)
    out_of_stock = stock is not None and stock <= 0
    badge = "out_of_stock" if out_of_stock else "refill_soon" if left is not None and left <= REFILL_SOON_DAYS else "none"
    pct = None if stock is None or per_day <= 0 else max(0, min(100, round(100 * stock / (per_day * STOCK_BASIS_DAYS))))
    return {
        "id": row["id"], "name": _name(row), "strength": row["strength"], "generic_name": _generic(row, ref),
        "purpose": _purpose(row, lang, ref),
        "timing": [{"meal": meal, "count": count} for meal, count in _slots(row)], "food_rule": row["food"],
        "is_sos": bool(row["is_sos"]), "stock_left": stock,
        "days_left": None if left is None else round(left, 1), "stock_pct": pct, "badge": badge,
    }


@router.get("/api/medicines")
def medicines_screen(request: Request, patient_id: int | None = None) -> dict[str, Any]:
    ref = _ref(request)
    conn = _open(request)
    try:
        patient = _patient(conn, patient_id)
        _need_consent(patient)
        meds = _active_medicines(conn, patient["id"])
        alert = conn.execute(
            f"SELECT {COLS} FROM alerts WHERE patient_id = ? AND type = 'refill_request' AND status = 'open' ORDER BY id DESC LIMIT 1",
            (patient["id"],)).fetchone()
        rx = conn.execute(
            "SELECT id, confirmed_at, doctor FROM prescriptions WHERE patient_id = ? AND status = 'confirmed' ORDER BY confirmed_at DESC, created_at DESC LIMIT 1",
            (patient["id"],)).fetchone()
        prescription = None
        if rx is not None:
            of_rx = [m for m in meds if m["prescription_id"] == rx["id"]]
            prescription = {
                "id": rx["id"], "doctor": rx["doctor"], "date": rx["confirmed_at"],
                "confirmed_by_voice": bool(of_rx) and all(m["confirmed_by_voice"] for m in of_rx),
            }
        refill = None
        if alert is not None:
            refill = {"id": alert["id"], "quote": alert["quote"], "quote_lang": alert["quote_lang"], "quote_en": alert["quote_en"],
                      "reason": alert["body"], "count": alert["count"], "created_at": alert["created_at"]}
        return {"patient_name": patient["name"], "language": patient["language"], "prescription": prescription,
                "refill_request": refill, "medicines": [_medicine_out(m, patient["language"], ref) for m in meds]}
    finally:
        conn.close()


# -- Activity screen -------------------------------------------------------------------------------------------


def _next_checkin(patient: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    local = now.astimezone(IST)
    candidates = [(meal, patient[meal]) for meal in (*MEALS, "bedtime")]
    for meal, clock in candidates:
        hour, minute = (int(p) for p in clock.split(":"))
        if (hour, minute) > (local.hour, local.minute):
            return {"meal": meal, "time": clock, "day": "today"}
    meal, clock = candidates[0]
    return {"meal": meal, "time": clock, "day": "tomorrow"}


def _nadi_line(conn: sqlite3.Connection, call_id: int | None, quote: str | None) -> str | None:
    """The Nadi turn just before the patient's turn that carries this quote (else the call's last Nadi line)."""
    if call_id is None:
        return None
    turn = conn.execute("SELECT seq FROM call_turns WHERE call_id = ? AND speaker = 'patient' AND text = ? ORDER BY seq LIMIT 1", (call_id, quote)).fetchone()
    if turn is not None:
        prev = conn.execute("SELECT text FROM call_turns WHERE call_id = ? AND speaker = 'nadi' AND seq < ? AND text IS NOT NULL ORDER BY seq DESC LIMIT 1", (call_id, turn["seq"])).fetchone()
        if prev is not None:
            return prev["text"]
    last = conn.execute("SELECT text FROM call_turns WHERE call_id = ? AND speaker = 'nadi' AND text IS NOT NULL ORDER BY seq DESC LIMIT 1", (call_id,)).fetchone()
    return last["text"] if last else None


def _gloss(kind: str, value: str | None, lang: str, quote: str | None, data_dir: Any) -> str | None:
    if lang == "en":
        return quote
    name = _GLOSS_NAME.get((kind, value or ""))
    return (call_events.phrases(data_dir).get(name, {}).get("gloss") if name else None) or None


@router.get("/api/activity")
def activity_screen(request: Request, patient_id: int | None = None, date: str | None = None) -> dict[str, Any]:  # noqa: A002
    state = request.app.state
    conn = _open(request)
    try:
        patient = _patient(conn, patient_id)
        _need_consent(patient)
        day = _parse_day(date, _today(request))
        start, end = _day_bounds(day)
        lang = patient["language"]
        rows = conn.execute("SELECT * FROM activity_events WHERE patient_id = ? AND at >= ? AND at < ? ORDER BY at", (patient["id"], start, end)).fetchall()
        alerts_today = {r["dedup_key"].split("|")[2] for r in conn.execute(
            "SELECT dedup_key FROM alerts WHERE patient_id = ? AND type = 'missed_meal' AND dedup_key LIKE ?", (patient["id"], f"%|{day.isoformat()}"))}
        tiles: list[dict[str, Any]] = []
        for meal in MEALS:
            found = [r for r in rows if r["kind"] == "meal" and rules.meal_for(r["at"]) == meal]
            last = found[-1] if found else None
            tile_state = "pending" if last is None else "eaten" if last["value"] == "ate" else "missed"
            tiles.append({"key": meal, "state": tile_state, "value": last["value"] if last else None,
                          "time": _ist(last["at"]).strftime("%H:%M") if last else patient[meal],
                          "alerted": meal in alerts_today})
        for key, done in (("walk", "walked"), ("water", "drank")):
            found = [r for r in rows if r["kind"] == key and r["value"] == done]  # a "not today" note is logged, not a walk
            last = found[-1] if found else None
            tiles.append({"key": key, "state": done if last else "none", "value": last["value"] if last else None,
                          "time": _ist(last["at"]).strftime("%H:%M") if last else None, "alerted": False})
        taken, total = _doses_today(conn, patient["id"], day)
        tiles.append({"key": "medicines", "state": "taken" if total and taken >= total else "partial" if taken else "none",
                      "value": {"taken": taken, "total": total}, "time": None, "alerted": False})
        data_dir = state.settings.nadi_data_dir
        checkins = []
        for r in sorted(rows, key=lambda r: r["at"], reverse=True):
            subject = rules.meal_for(r["at"]) if r["kind"] == "meal" else None
            checkins.append({
                "id": r["id"], "kind": r["kind"], "value": r["value"], "meal": subject, "label": r["label"], "at": r["at"], "time": _ist(r["at"]).strftime("%H:%M"),
                "nadi_line": _nadi_line(conn, r["call_id"], r["said_quote"]), "patient_line": r["said_quote"],
                "patient_line_lang": lang, "patient_line_en": r["quote_en"] or _gloss(r["kind"], r["value"], lang, r["said_quote"], data_dir),
                "alert_sent": bool(subject and r["value"] == "skipped" and subject in alerts_today),
            })
        return {"patient_name": patient["name"], "patient_nickname": profile_settings.nickname(conn, patient), "language": lang, "date": day.isoformat(), "tiles": tiles,
                "next_checkin": _next_checkin(patient, state.clock.now()), "checkins": checkins,
                "alert_note": {"policy": ALERT_NOTE, "text": ALERT_NOTE_TEXT}}
    finally:
        conn.close()


# -- Visit summary ---------------------------------------------------------------------------------------------

MAX_QUESTION = 300


class QuestionIn(BaseModel):
    text: str


def _questions(conn: sqlite3.Connection, patient_id: int) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT id, text, created_at FROM family_questions WHERE patient_id = ? ORDER BY id", (patient_id,)).fetchall()
    return [{"id": r["id"], "text": r["text"], "created_at": r["created_at"]} for r in rows]


@router.post("/api/visit-summary/questions")
def add_question(body: QuestionIn, request: Request, patient_id: int | None = None) -> dict[str, Any]:
    text = body.text.strip()
    if not text or len(text) > MAX_QUESTION:
        raise HTTPException(status_code=422, detail=f"question must be 1 to {MAX_QUESTION} characters")
    conn = _open(request)
    try:
        patient = _patient(conn, patient_id)
        _need_consent(patient)
        created = request.app.state.clock.now().astimezone(timezone.utc).isoformat()
        cur = conn.execute("INSERT INTO family_questions (patient_id, text, created_at) VALUES (?, ?, ?)", (patient["id"], text, created))
        conn.commit()
        return {"id": cur.lastrowid, "text": text, "created_at": created}
    finally:
        conn.close()


@router.delete("/api/visit-summary/questions/{question_id}")
def delete_question(question_id: int, request: Request, patient_id: int | None = None) -> dict[str, Any]:
    conn = _open(request)
    try:
        patient = _patient(conn, patient_id)
        _need_consent(patient)
        cur = conn.execute("DELETE FROM family_questions WHERE id = ? AND patient_id = ?", (question_id, patient["id"]))
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="no such question")
        return {"deleted": question_id}
    finally:
        conn.close()


@router.get("/api/visit-summary")
def visit_summary(request: Request, patient_id: int | None = None, since: str | None = None) -> dict[str, Any]:
    conn = _open(request)
    try:
        patient = _patient(conn, patient_id)
        _need_consent(patient)
        today = _today(request)
        since_day = _parse_day(since, today - timedelta(days=DEFAULT_SINCE_DAYS - 1))  # today counts: 30 days inclusive
        start = _day_bounds(since_day)[0]
        pid = patient["id"]

        feelings = []
        for r in conn.execute("SELECT COALESCE(label, value) AS grp, COUNT(*) AS n, MAX(at) AS last_at FROM activity_events "
                              "WHERE patient_id = ? AND kind = 'feeling' AND at >= ? GROUP BY grp ORDER BY n DESC, grp", (pid, start)):
            last = conn.execute("SELECT said_quote, label, value FROM activity_events WHERE patient_id = ? AND kind = 'feeling' AND "
                                "COALESCE(label, value) IS ? AND at = ? LIMIT 1", (pid, r["grp"], r["last_at"])).fetchone()
            feelings.append({"label": last["label"] if last else None, "kind": r["grp"], "count": r["n"], "last_at": r["last_at"],
                             "last_quote": last["said_quote"] if last else None})
        urgent = [{"id": a["id"], "at": a["created_at"], "quote": a["quote"], "quote_lang": a["quote_lang"], "quote_en": a["quote_en"], "count": a["count"]}
                  for a in conn.execute("SELECT * FROM alerts WHERE patient_id = ? AND type = 'urgent' AND created_at >= ? ORDER BY created_at DESC", (pid, start))]

        medicines = []
        for m in _active_medicines(conn, pid):
            counts = {row["status"]: row["n"] for row in conn.execute("SELECT status, COUNT(*) AS n FROM dose_events WHERE medicine_id = ? AND scheduled_at >= ? GROUP BY status", (m["id"], start))}
            medicines.append({"medicine_id": m["id"], "name": _name(m), "strength": m["strength"], "taken": counts.get("taken", 0),
                              "expected": sum(counts.values()), "missed": counts.get("missed", 0)})

        meals = conn.execute("SELECT at FROM activity_events WHERE patient_id = ? AND kind = 'meal' AND value = 'skipped' AND at >= ?", (pid, start)).fetchall()
        missed_by_meal: dict[str, int] = {}
        for r in meals:
            missed_by_meal[rules.meal_for(r["at"])] = missed_by_meal.get(rules.meal_for(r["at"]), 0) + 1
        walk_days = {_ist(r["at"]).date() for r in conn.execute("SELECT at FROM activity_events WHERE patient_id = ? AND kind = 'walk' AND value = 'walked' AND at >= ?", (pid, start))}
        span = (today - since_day).days + 1

        prescriptions = []
        for rx in conn.execute("SELECT id, status, confirmed_at, created_at, photo_name, photo_deleted_at, doctor FROM prescriptions WHERE patient_id = ? AND status IN ('confirmed', 'superseded') ORDER BY COALESCE(confirmed_at, created_at) DESC", (pid,)):
            count = conn.execute("SELECT COUNT(*) FROM medicines WHERE prescription_id = ?", (rx["id"],)).fetchone()[0]
            prescriptions.append({"id": rx["id"], "doctor": rx["doctor"], "date": rx["confirmed_at"] or rx["created_at"], "medicine_count": count,
                                  "status": rx["status"], "photo_on_file": bool(rx["photo_name"] and not rx["photo_deleted_at"])})

        flags = [{"title": a["title"], "body": a["body"], "title_hi": a["title_hi"], "body_hi": a["body_hi"], "severity": a["severity"], "at": a["created_at"]}
                 for a in conn.execute("SELECT * FROM alerts WHERE patient_id = ? AND type = 'profile_flag' AND created_at >= ? ORDER BY created_at DESC", (pid, start))]
        return {
            "patient_name": patient["name"], "language": patient["language"], "since": since_day.isoformat(), "until": today.isoformat(),
            "profile_flags": flags,  # demo allergy / condition checks; "none" never means a medicine or food is safe
            "doctor": prescriptions[0]["doctor"] if prescriptions else None,
            "sections": [
                {"key": "felt", "disclaimer": FEELING_DISCLAIMER, "feelings": feelings, "urgent": urgent},
                {"key": "medicines_taken", "medicines": medicines},
                {"key": "meals_activity", "missed_meals": {"total": len(meals), "by_meal": missed_by_meal},
                 "walks": {"days": len(walk_days), "of_days": span}},
                {"key": "family_questions", "questions": _questions(conn, pid)},
                {"key": "prescriptions", "prescriptions": prescriptions},
                {"key": "doctor_reports", "coming_later": True},
            ],
        }
    finally:
        conn.close()
