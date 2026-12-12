"""Patient storage. Single row (id = 1), upserted in one transaction."""

import json
import sqlite3

_COLUMNS = (
    "name, phone, language, caregiver_name, caregiver_phone, "
    "breakfast, lunch, dinner, bedtime, "
    "consent_calls, consent_caregiver_view, consent_recorded_at, "
    "consent_text_version, created_at, updated_at"
)

_UPSERT_SQL = """
INSERT INTO patients (
    id, name, phone, language, caregiver_name, caregiver_phone,
    breakfast, lunch, dinner, bedtime,
    consent_calls, consent_caregiver_view, consent_recorded_at,
    consent_text_version, created_at, updated_at
) VALUES (
    1, :name, :phone, :language, :caregiver_name, :caregiver_phone,
    :breakfast, :lunch, :dinner, :bedtime,
    :consent_calls, :consent_caregiver_view, :consent_recorded_at,
    :consent_text_version, :now, :now
)
ON CONFLICT(id) DO UPDATE SET
    name = excluded.name,
    phone = excluded.phone,
    language = excluded.language,
    caregiver_name = excluded.caregiver_name,
    caregiver_phone = excluded.caregiver_phone,
    breakfast = excluded.breakfast,
    lunch = excluded.lunch,
    dinner = excluded.dinner,
    bedtime = excluded.bedtime,
    consent_calls = excluded.consent_calls,
    consent_caregiver_view = excluded.consent_caregiver_view,
    consent_recorded_at = excluded.consent_recorded_at,
    consent_text_version = excluded.consent_text_version,
    updated_at = excluded.updated_at
"""


def get_patient(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute(f"SELECT {_COLUMNS} FROM patients WHERE id = 1").fetchone()
    return dict(row) if row else None


def upsert_patient(conn: sqlite3.Connection, values: dict, now_iso: str) -> dict:
    """Insert or update the single patient row in one transaction.

    consent_recorded_at and consent_text_version move together, and only when a consent is
    (re)recorded: the first save with at least one consent given, or any later save where
    either consent differs from the stored value. A save that changes no consent keeps both
    stored values, so a revised consent wording is never stamped onto an old agreement. A first
    save where both consents are false records nothing (both stay NULL). BEGIN IMMEDIATE takes
    the write lock before the stored consents are read, so two concurrent saves cannot decide
    from stale data.
    """
    conn.isolation_level = None  # manual transaction control
    conn.execute("BEGIN IMMEDIATE")
    try:
        stored = conn.execute(
            "SELECT consent_calls, consent_caregiver_view, consent_recorded_at, consent_text_version "
            "FROM patients WHERE id = 1"
        ).fetchone()
        calls = int(bool(values["consent_calls"]))
        view = int(bool(values["consent_caregiver_view"]))
        if stored is None:
            restamp = bool(calls or view)
        else:
            restamp = stored["consent_calls"] != calls or stored["consent_caregiver_view"] != view
        if restamp:
            recorded_at, text_version = now_iso, values["consent_text_version"]
        elif stored is None:
            recorded_at, text_version = None, None
        else:
            recorded_at, text_version = stored["consent_recorded_at"], stored["consent_text_version"]
        conn.execute(
            _UPSERT_SQL,
            {
                "name": values["name"],
                "phone": values["phone"],
                "language": values["language"],
                "caregiver_name": values["caregiver_name"],
                "caregiver_phone": values["caregiver_phone"],
                "breakfast": values["breakfast"],
                "lunch": values["lunch"],
                "dinner": values["dinner"],
                "bedtime": values["bedtime"],
                "consent_calls": calls,
                "consent_caregiver_view": view,
                "consent_recorded_at": recorded_at,
                "consent_text_version": text_version,
                "now": now_iso,
            },
        )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return get_patient(conn)


# -- the stopped-calls flag and caregiver alerts (plan 02.1-03) ---------------------------------------------------
# None of these commits: the caller owns the transaction, so a refusal, its alert and the end of the call land together.

CALLS_STOPPED_KEY = "calls_stopped"


def stop_calls(conn: sqlite3.Connection, reason: str, prescription_id: str | None, now_iso: str) -> None:
    """Record that no call may be placed (the patient said no). One flag, read by the tick and by placement (T-02.1-06)."""
    value = json.dumps({"at": now_iso, "reason": reason, "prescription_id": prescription_id})
    conn.execute(
        "INSERT INTO app_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (CALLS_STOPPED_KEY, value),
    )


def calls_stopped(conn: sqlite3.Connection) -> dict | None:
    """The stop record {at, reason, prescription_id}, or None when calls are allowed."""
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (CALLS_STOPPED_KEY,)).fetchone()
    if row is None:
        return None
    try:
        record = json.loads(row["value"])
    except (TypeError, ValueError):
        record = None
    # An unreadable flag still means stopped: failing open here would ring a patient who said no.
    return record if isinstance(record, dict) else {"at": None, "reason": "unreadable", "prescription_id": None}


def clear_calls_stopped(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM app_state WHERE key = ?", (CALLS_STOPPED_KEY,))


_LEGACY_ALERTS = {
    "warning": ("urgent", "urgent", "Warning sign"),
    "stop_calls": ("urgent", "urgent", "Calls stopped"),
    "missed_doses": ("missed_dose", "warning", "Missed doses"),
}


def add_alert(conn: sqlite3.Connection, kind: str, message: str, now_iso: str) -> int:
    """Legacy entry point: routes through alerts.service.create_alert (the only inserter)."""
    from app.alerts.service import create_alert

    typ, severity, title = _LEGACY_ALERTS.get(kind, ("urgent", "warning", "Alert"))
    return create_alert(conn, type=typ, severity=severity, title=title, body=message, now_iso=now_iso,
                        subject=kind, kind=kind).id


def recent_alerts(conn: sqlite3.Connection, limit: int = 10) -> list[dict]:
    rows = conn.execute(
        "SELECT id, kind, message, created_at, acknowledged_at, type, severity, title, body, count, status FROM alerts ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    return [dict(row) for row in rows]
