"""The caregiver dashboard's routes: alerts and acknowledge (plan 03-03, DASH-03, D-09, D-P1, D-P6), Today's doses (DASH-01).

Consent rule per alert kind: 'warning' and 'stop_calls' are ALWAYS visible and acknowledgeable (patient safety overrides
the caregiver-view consent, D-P1, extended to stop requests by D-P6); every other kind (missed_doses, and an old
setup_refused row on a developer's volume) needs consent_caregiver_view. Acknowledging only stamps the alert: it never
closes a missed-dose incident (that is the next Taken's job, in dose_store).
"""

import sqlite3
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from app.calls import dose_store
from app.clock import format_ist
from app.db.connection import connect
from app.db.repo import get_patient
from app.refdata.loader import ReferenceData, get_reference_data

router = APIRouter()

ALWAYS_VISIBLE = ("warning", "stop_calls")
ALERT_LIMIT = 20
KIND_LABELS = {"missed_doses": "Missed doses", "warning": "Warning sign", "stop_calls": "Calls stopped"}
OTHER_KIND_LABEL = "Alert"
NO_PROFILE = "no patient profile"
CONSENT_OFF = "Caregiver view is off in the consent settings"


def _open(request: Request) -> sqlite3.Connection:
    return connect(request.app.state.settings.db_path)


def _label(value: str | None) -> str | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return format_ist(parsed)


def _visible(kind: str, consent: bool) -> bool:
    return bool(consent) or kind in ALWAYS_VISIBLE


def _alert_out(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "kind_label": KIND_LABELS.get(row["kind"], OTHER_KIND_LABEL),
        "message": row["message"],
        "created_label": _label(row["created_at"]),
        "acknowledged": row["acknowledged_at"] is not None,
        "acknowledged_label": _label(row["acknowledged_at"]),
    }


@router.get("/api/alerts")
def list_alerts(request: Request) -> dict[str, Any]:
    conn = _open(request)
    try:
        patient = get_patient(conn)
        if patient is None:
            raise HTTPException(status_code=404, detail=NO_PROFILE)
        consent = bool(patient["consent_caregiver_view"])
        if consent:
            rows = conn.execute(
                "SELECT id, kind, message, created_at, acknowledged_at FROM alerts ORDER BY id DESC LIMIT ?", (ALERT_LIMIT,)
            ).fetchall()
        else:
            marks = ",".join("?" for _ in ALWAYS_VISIBLE)
            rows = conn.execute(
                f"SELECT id, kind, message, created_at, acknowledged_at FROM alerts WHERE kind IN ({marks}) "
                "ORDER BY id DESC LIMIT ?",
                (*ALWAYS_VISIBLE, ALERT_LIMIT),
            ).fetchall()
        return {"alerts": [_alert_out(row) for row in rows], "hidden_by_consent": not consent}
    finally:
        conn.close()


@router.post("/api/alerts/{alert_id}/acknowledge")
async def acknowledge_alert(alert_id: int, request: Request) -> dict[str, Any]:
    state = request.app.state
    conn = _open(request)
    changed = False
    try:
        patient = get_patient(conn)
        row = conn.execute(
            "SELECT id, kind, message, created_at, acknowledged_at FROM alerts WHERE id = ?", (alert_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="no such alert")
        consent = bool(patient and patient["consent_caregiver_view"])
        if not _visible(row["kind"], consent):
            raise HTTPException(status_code=403, detail=CONSENT_OFF)
        now = state.clock.now().astimezone(timezone.utc).isoformat(timespec="microseconds")
        cur = conn.execute("UPDATE alerts SET acknowledged_at = ? WHERE id = ? AND acknowledged_at IS NULL", (now, alert_id))
        changed = cur.rowcount == 1
        conn.commit()
        row = conn.execute(
            "SELECT id, kind, message, created_at, acknowledged_at FROM alerts WHERE id = ?", (alert_id,)
        ).fetchone()
        out = _alert_out(row)
    finally:
        conn.close()
    if changed:
        state.bus.publish("alert.acknowledged", {"id": alert_id})
    return out


def _ref(request: Request) -> ReferenceData:
    state = request.app.state
    ref = getattr(state, "ref", None)
    return ref if ref is not None else get_reference_data(state.settings.nadi_data_dir)


@router.get("/api/doses/today")
async def doses_today(request: Request) -> dict[str, Any]:
    """Today's ring groups and what became of each, only with the caregiver-view consent (DASH-01, T-03-04)."""
    state = request.app.state
    conn = _open(request)
    try:
        patient = get_patient(conn)
        if patient is None:
            raise HTTPException(status_code=404, detail=NO_PROFILE)
        if not patient["consent_caregiver_view"]:
            raise HTTPException(status_code=403, detail=CONSENT_OFF)
        now = state.clock.now()
        events = dose_store.settle(conn, now, _ref(request))  # a slot whose time ran out is finished before it is read
        conn.commit()
        view = dose_store.today_view(conn, now)
    finally:
        conn.close()
    for event_type, data in events:
        state.bus.publish(event_type, data)
    return view
