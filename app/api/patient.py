import sqlite3
from collections.abc import Iterator

from fastapi import APIRouter, Depends, Request

from app.db.connection import connect
from app.db.repo import get_patient, upsert_patient
from app.patients import CONSENT_TEXT_VERSION, CONSENT_TEXTS, PatientIn, PatientOut

router = APIRouter()


def get_conn(request: Request) -> Iterator[sqlite3.Connection]:
    conn = connect(request.app.state.settings.db_path)
    try:
        yield conn
    finally:
        conn.close()


def _to_out(row: dict) -> PatientOut:
    return PatientOut(
        name=row["name"],
        phone=row["phone"],
        language=row["language"],
        caregiver_name=row["caregiver_name"],
        caregiver_phone=row["caregiver_phone"],
        meal_times={
            "breakfast": row["breakfast"],
            "lunch": row["lunch"],
            "dinner": row["dinner"],
            "bedtime": row["bedtime"],
        },
        consent_calls=bool(row["consent_calls"]),
        consent_caregiver_view=bool(row["consent_caregiver_view"]),
        consent_recorded_at=row["consent_recorded_at"],
        consent_text_version=row["consent_text_version"],
        updated_at=row["updated_at"],
    )


@router.get("/api/patient")
def read_patient(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    row = get_patient(conn)
    return {
        "patient": _to_out(row).model_dump() if row else None,
        "consent_texts": {**CONSENT_TEXTS, "version": CONSENT_TEXT_VERSION},
    }


@router.put("/api/patient")
def save_patient(
    body: PatientIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict:
    values = {
        "name": body.name,
        "phone": body.phone,
        "language": body.language,
        "caregiver_name": body.caregiver_name,
        "caregiver_phone": body.caregiver_phone,
        "breakfast": body.meal_times.breakfast,
        "lunch": body.meal_times.lunch,
        "dinner": body.meal_times.dinner,
        "bedtime": body.meal_times.bedtime,
        "consent_calls": body.consent_calls,
        "consent_caregiver_view": body.consent_caregiver_view,
        "consent_text_version": CONSENT_TEXT_VERSION,
    }
    row = upsert_patient(conn, values, request.app.state.clock.now_iso())
    return {"patient": _to_out(row).model_dump()}
