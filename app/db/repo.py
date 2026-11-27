"""Patient storage. Single row (id = 1), upserted in one transaction."""

import sqlite3

_COLUMNS = (
    "name, phone, language, caregiver_name, caregiver_phone, "
    "breakfast, lunch, dinner, bedtime, "
    "consent_calls, consent_caregiver_view, consent_recorded_at, "
    "consent_text_version, created_at, updated_at"
)


def get_patient(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute(f"SELECT {_COLUMNS} FROM patients WHERE id = 1").fetchone()
    return dict(row) if row else None


def upsert_patient(conn: sqlite3.Connection, values: dict, now_iso: str) -> dict:
    params = {
        "name": values["name"],
        "phone": values["phone"],
        "language": values["language"],
        "caregiver_name": values["caregiver_name"],
        "caregiver_phone": values["caregiver_phone"],
        "breakfast": values["breakfast"],
        "lunch": values["lunch"],
        "dinner": values["dinner"],
        "bedtime": values["bedtime"],
        "consent_calls": int(bool(values["consent_calls"])),
        "consent_caregiver_view": int(bool(values["consent_caregiver_view"])),
        "consent_recorded_at": now_iso,
        "consent_text_version": values["consent_text_version"],
        "now": now_iso,
    }
    with conn:
        conn.execute(
            """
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
            """,
            params,
        )
    return get_patient(conn)
