"""The saved schedule as the caregiver's dashboard sees it: the next ring groups (DASH-02, SCHED-02, SCHED-03).

Read-only. The rings come from the pure engine (`upcoming`) over the active medicines rows plan
02-04 saved, with the app clock's now and the profile's meal times, so a time-travelled clock
moves the list. SOS and unsupported medicines are listed separately and never in a group.
Every medicine entry carries where its data came from (D-16, T-02-17): `provenance_kind` and
`provenance_label`, and the response lists each distinct label once in `provenance_notes` so the card can
say it a single time. Hand-written fixture medicines are never listed without the label.

Upcoming doses are the caregiver's own setup data, so unlike adherence they are not consent-gated
(research A12, T-02-16).
"""

from typing import Any

from fastapi import APIRouter, Query, Request

from app.api.rx import MEAL_KEYS
from app.clock import format_ist
from app.db.connection import connect
from app.db.repo import get_patient
from app.rx import store
from app.rx.machine import ADDED_LABEL
from app.rx.readback import short_date, when_label
from app.schedule.engine import RingGroup, upcoming

router = APIRouter()

NO_PROFILE = "Save a patient profile first"
NO_PRESCRIPTION = "No confirmed prescription yet"
NO_DOSES = "No doses are due in the next 3 days"
SOS_LINE = "When needed — no reminder"
NOT_SCHEDULED_LINE = "I can't schedule this — please ask your doctor or pharmacist"

_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_FOOD = {"AC": "before food", "PC": "after food"}


def _empty(reason: str) -> dict[str, Any]:
    return {"groups": [], "sos": [], "not_scheduled": [], "provenance_notes": [], "empty_reason": reason}


def _name(row: dict[str, Any]) -> str:
    """The medicine as confirmed: its matched brand, or the brand as written."""
    return row["matched_brand"] or row["brand"]


def _count_label(count: float, form: str | None) -> str:
    """"1 tablet", "½ tablet", "2 tablets", "1½ tablets"."""
    unit = form if form in ("tablet", "capsule") else "dose"
    whole, half = divmod(count, 1)
    number = (str(int(whole)) if whole else "") + ("½" if half else "") or "0"
    return f"{number} {unit}" if count <= 1 else f"{number} {unit}s"


def _entry(row: dict[str, Any], **extra: Any) -> dict[str, Any]:
    kind = row["provenance_kind"]
    # A medicine the caregiver typed in is not fixture data: it says so, as the summary card does (plan 02-06).
    label = ADDED_LABEL if row["origin"] == "caregiver" else store.provenance_label(kind)
    return {"name": _name(row), "provenance_kind": kind, "provenance_label": label, **extra}


def _group(group: RingGroup, rows_by_id: dict[str, dict[str, Any]]) -> dict[str, Any]:
    medicines = []
    for med_id, count in group.items:
        row = rows_by_id[med_id]
        medicines.append(
            _entry(row, count_label=_count_label(count, row["form"]), food_label=_FOOD.get(row["food"]))
        )
    return {
        "at_iso": group.at.isoformat(),
        "at_label": format_ist(group.at),
        "time_label": f"{group.at:%H:%M}",
        "day_label": f"{_WEEKDAYS[group.day.weekday()]} {short_date(group.day)}",
        "meal": group.meal,
        "phase": group.phase,
        "phase_label": when_label(group.meal, group.phase),
        "medicines": medicines,
    }


@router.get("/api/schedule/upcoming")
async def upcoming_doses(request: Request, limit: int = Query(8, ge=1, le=20)) -> dict[str, Any]:
    state = request.app.state
    conn = connect(state.settings.db_path)
    try:
        patient = get_patient(conn)
        if patient is None:
            return _empty(NO_PROFILE)
        rows = store.active_medicines(conn, 1)
    finally:
        conn.close()
    if not rows:
        return _empty(NO_PRESCRIPTION)

    meals = {key: patient[key] for key in MEAL_KEYS}
    rows_by_id = {str(row["id"]): row for row in rows}
    groups = upcoming(store.med_specs(rows), meals, state.clock.now(), limit=limit)

    sos = [_entry(row, line=SOS_LINE) for row in rows if row["is_sos"]]
    not_scheduled = [
        _entry(row, line=NOT_SCHEDULED_LINE) for row in rows if row["unsupported_reason"] is not None and not row["is_sos"]
    ]
    shown = [_group(group, rows_by_id) for group in groups]
    entries = [m for g in shown for m in g["medicines"]] + sos + not_scheduled
    notes = list(dict.fromkeys(e["provenance_label"] for e in entries if e["provenance_label"]))
    return {
        "groups": shown,
        "sos": sos,
        "not_scheduled": not_scheduled,
        "provenance_notes": notes,
        "empty_reason": None if groups else NO_DOSES,
    }
