"""The caregiver setup profile and the family rules, and the checks that make the rules real.

Storage: patients (name, phone, language, meal times, consent) + patient_profile + patient_contacts + patient_settings.
Reading is cheap and never raises: before a profile is saved there is no settings row and every rule is at its default
(everything on, no quiet hours; they are an opt-in switch), so an install that never used the setup behaves exactly as before.

Enforced rules (see the callers):
  reminders          orchestrator.tick: off -> no dose or test call is placed.
  quiet hours        orchestrator.tick: no call is placed inside the quiet window (urgent alerts are not calls and bypass it).
  missed_dose_retry  dose_store.settle: off -> the one re-call is not made; the slot is finished as missed / no_response.
  meals              calls.events: off -> no meal activity row, no missed-meal alert, no meal-profile flag.
  walk_water         calls.events: off -> walk / water are not recorded.
  feeling            calls.events: off -> a feeling is not recorded (an urgent symptom is governed by urgent_words).
  urgent_words       warning-word 108 line + urgent alert (calls, chat, ask) and the urgent-symptom alert: off -> none.
  order_mode         ask -> orders wait for the caregiver (approval); budget -> placed at once as a DEMO order.
Stored only: call_windows, budget amount (demo orders carry no price to compare), pharmacy (only the DEMO partner exists).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, time
from pathlib import Path
from typing import Any

from app.alerts import escalation
from app.clock import IST
from app.db.connection import connect

RULE_DEFAULTS: dict[str, Any] = {
    "reminders": True,
    "meals": True,
    "walk_water": True,
    "feeling": True,
    "missed_dose_retry": True,
    "urgent_words": True,
    "order_mode": "ask",
    "budget": None,
    "pharmacy": "",
}
_BOOLS = ("reminders", "meals", "walk_water", "feeling", "missed_dose_retry", "urgent_words")
DEFAULT_QUIET = ("22:00", "07:00")
_ORDER_MODE = {"ask": "approval", "budget": "auto"}  # profile rule -> app_state order_mode (alerts.orders)


def _row(conn: sqlite3.Connection, sql: str) -> sqlite3.Row | None:
    try:
        return conn.execute(sql).fetchone()
    except sqlite3.OperationalError:  # a database from before these tables: behave as unconfigured
        return None


def get_rules(conn: sqlite3.Connection) -> dict[str, Any]:
    """The family rules, with the defaults when no setup has been saved."""
    row = _row(conn, "SELECT * FROM patient_settings WHERE patient_id = 1")
    if row is None:
        return dict(RULE_DEFAULTS)
    out: dict[str, Any] = {k: bool(row[k]) for k in _BOOLS}
    out.update(order_mode=row["order_mode"], budget=row["budget"], pharmacy=row["pharmacy"])
    return out


def rule_on(conn: sqlite3.Connection, name: str) -> bool:
    return bool(get_rules(conn).get(name, True))


def urgent_words_on(db_path: Path | str) -> bool:
    """For call sites with no open connection (chat, ask, call replies)."""
    conn = connect(db_path)
    try:
        return rule_on(conn, "urgent_words")
    finally:
        conn.close()


def _t(value: str) -> time:
    return time(int(value[:2]), int(value[3:5]))


def quiet_window(conn: sqlite3.Connection) -> tuple[str, str] | None:
    """(from, to) as HH:MM only when the family switched quiet hours on, else None (the default: no time-of-day rule)."""
    row = _row(conn, "SELECT quiet_from, quiet_to, quiet_enabled FROM patient_profile WHERE patient_id = 1")
    return (row["quiet_from"], row["quiet_to"]) if row and row["quiet_enabled"] else None


def call_block_reason(conn: sqlite3.Connection, now: datetime) -> str | None:
    """Why no call may be placed right now under the family rules: 'reminders_off', 'quiet_hours', or None."""
    if not rule_on(conn, "reminders"):
        return "reminders_off"
    window = quiet_window(conn)
    if window and window[0] != window[1] and escalation.in_quiet_hours(now.astimezone(IST).time(), _t(window[0]), _t(window[1])):
        return "quiet_hours"
    return None


def health_profile(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """{allergies, conditions, diet} as profile_rules.check_* expect them."""
    row = _row(conn, "SELECT allergies_json, conditions_json, diet_json FROM patient_profile WHERE patient_id = 1")
    if row is None:
        return {"allergies": [], "conditions": [], "diet": []}
    return {k: _loads(row[f"{k}_json"]) for k in ("allergies", "conditions", "diet")}


def nickname(conn: sqlite3.Connection, patient: dict[str, Any] | None = None) -> str:
    """The nickname the family uses ("Amma"), else the patient's name, else ''."""
    row = _row(conn, "SELECT nickname FROM patient_profile WHERE patient_id = 1")
    if row is not None and (row["nickname"] or "").strip():
        return row["nickname"].strip()
    if patient is None:
        found = _row(conn, "SELECT name FROM patients WHERE id = 1")
        return found["name"] if found else ""
    return patient.get("name") or ""


def _loads(text: str | None) -> list[str]:
    try:
        value = json.loads(text or "[]")
    except ValueError:
        return []
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def read_profile(conn: sqlite3.Connection) -> dict[str, Any] | None:
    """The whole profile in the API shape, or None when no patient exists yet."""
    patient = conn.execute("SELECT * FROM patients WHERE id = 1").fetchone()
    if patient is None:
        return None
    prof = _row(conn, "SELECT * FROM patient_profile WHERE patient_id = 1")
    rules = get_rules(conn)
    contacts = [
        {"name": r["name"], "phone": r["phone"]}
        for r in conn.execute("SELECT name, phone FROM patient_contacts WHERE patient_id = 1 ORDER BY position")
    ]
    if not contacts and (patient["caregiver_phone"] or "").strip():
        contacts = [{"name": patient["caregiver_name"], "phone": patient["caregiver_phone"]}]
    quiet = (prof["quiet_from"], prof["quiet_to"]) if prof else DEFAULT_QUIET
    quiet_on = bool(prof["quiet_enabled"]) if prof else False
    return {
        "patient": {
            "name": patient["name"],
            "nickname": prof["nickname"] if prof else "",
            "phone": patient["phone"],
            "phone_type": prof["phone_type"] if prof else "basic",
            "language": patient["language"],
        },
        "call_windows": json.loads(prof["call_windows_json"]) if prof else [],
        "quiet": {"enabled": quiet_on, "from": quiet[0], "to": quiet[1]},
        "contacts": contacts,
        "health": {
            "allergies": _loads(prof["allergies_json"]) if prof else [],
            "conditions": _loads(prof["conditions_json"]) if prof else [],
            "diet": _loads(prof["diet_json"]) if prof else [],
            "doctor": {"name": prof["doctor_name"] if prof else "", "phone": prof["doctor_phone"] if prof else ""},
        },
        "meals": {k: patient[k] for k in ("breakfast", "lunch", "dinner", "bedtime")},
        "rules": rules,
        "consent": {
            "calls": bool(patient["consent_calls"]),
            "caregiver_view": bool(patient["consent_caregiver_view"]),
            "recorded_at": patient["consent_recorded_at"],
        },
        "saved": prof is not None,
    }


def write_profile(conn: sqlite3.Connection, data: dict[str, Any], now_iso: str, consent_text_version: str) -> None:
    """Store a validated profile (the API model's dump). Commits. The patients row (and its consent) goes through
    repo.upsert_patient, so consent stamping is the one existing rule: a first save stamps only a given consent."""
    from app.db import repo

    p, contacts, rules = data["patient"], data["contacts"], data["rules"]
    existing = repo.get_patient(conn)
    consent = data.get("consent") or {}
    calls = consent.get("calls", bool(existing["consent_calls"]) if existing else False)
    view = consent.get("caregiver_view", bool(existing["consent_caregiver_view"]) if existing else True)
    first = contacts[0] if contacts else {"name": "Caregiver", "phone": ""}
    repo.upsert_patient(
        conn,
        {
            "name": p["name"], "phone": p["phone"], "language": p["language"],
            "caregiver_name": first["name"], "caregiver_phone": first["phone"],
            **data["meals"],
            "consent_calls": calls, "consent_caregiver_view": view, "consent_text_version": consent_text_version,
        },
        now_iso,
    )
    h = data["health"]
    conn.execute("BEGIN IMMEDIATE")  # upsert_patient left the connection in manual mode and closed its own transaction
    try:
        _write_rest(conn, data, p, contacts, rules, h, now_iso)
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _write_rest(conn, data, p, contacts, rules, h, now_iso) -> None:
    from app.alerts import orders

    conn.execute(
        "INSERT INTO patient_profile (patient_id, nickname, phone_type, call_windows_json, quiet_from, quiet_to, "
        "quiet_enabled, allergies_json, conditions_json, diet_json, doctor_name, doctor_phone, updated_at) VALUES (1,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(patient_id) DO UPDATE SET nickname=excluded.nickname, phone_type=excluded.phone_type, "
        "call_windows_json=excluded.call_windows_json, quiet_from=excluded.quiet_from, quiet_to=excluded.quiet_to, quiet_enabled=excluded.quiet_enabled, "
        "allergies_json=excluded.allergies_json, conditions_json=excluded.conditions_json, diet_json=excluded.diet_json, "
        "doctor_name=excluded.doctor_name, doctor_phone=excluded.doctor_phone, updated_at=excluded.updated_at",
        (p["nickname"], p["phone_type"], json.dumps(data["call_windows"]), data["quiet"]["from"], data["quiet"]["to"],
         int(bool(data["quiet"].get("enabled"))),
         json.dumps(h["allergies"]), json.dumps(h["conditions"]), json.dumps(h["diet"]),
         h["doctor"]["name"], h["doctor"]["phone"], now_iso),
    )
    conn.execute("DELETE FROM patient_contacts WHERE patient_id = 1")
    for i, c in enumerate(contacts):
        conn.execute("INSERT INTO patient_contacts (patient_id, position, name, phone) VALUES (1,?,?,?)", (i, c["name"], c["phone"]))
    conn.execute(
        "INSERT INTO patient_settings (patient_id, reminders, meals, walk_water, feeling, missed_dose_retry, urgent_words, "
        "order_mode, budget, pharmacy, updated_at) VALUES (1,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(patient_id) DO UPDATE SET reminders=excluded.reminders, meals=excluded.meals, walk_water=excluded.walk_water, "
        "feeling=excluded.feeling, missed_dose_retry=excluded.missed_dose_retry, urgent_words=excluded.urgent_words, "
        "order_mode=excluded.order_mode, budget=excluded.budget, pharmacy=excluded.pharmacy, updated_at=excluded.updated_at",
        (*(int(rules[k]) for k in _BOOLS), rules["order_mode"], rules["budget"], rules["pharmacy"], now_iso),
    )
    orders.set_mode(conn, _ORDER_MODE[rules["order_mode"]])


def warnings_for(profile: dict[str, Any]) -> list[str]:
    """Settings that quietly stop something the family probably expects (shown by the setup page, never blocking)."""
    out: list[str] = []
    if not profile["rules"]["reminders"]:
        out.append("reminders_off")
    q = profile["quiet"]
    if q.get("enabled") and q["from"] != q["to"]:
        for meal, at in profile["meals"].items():
            if escalation.in_quiet_hours(_t(at), _t(q["from"]), _t(q["to"])):
                out.append(f"{meal}_in_quiet_hours")
    return out
