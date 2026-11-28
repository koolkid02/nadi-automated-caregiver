"""Patient storage. Single row (id = 1), upserted in one transaction."""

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
