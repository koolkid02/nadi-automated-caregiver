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
from app.alerts import effects as alert_effects, orders
from app.alerts.service import ACTIONS, set_status, tab_for
from app.clock import IST, format_ist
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


COLS = "id, kind, message, created_at, acknowledged_at, type, severity, title, body, quote, quote_lang, quote_en, count, status, dedup_key, title_hi, body_hi"


def _visible(row: sqlite3.Row | dict, consent: bool) -> bool:
    return bool(consent) or row["kind"] in ALWAYS_VISIBLE or row["severity"] == "urgent"


def _alert_out(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "kind_label": KIND_LABELS.get(row["kind"], OTHER_KIND_LABEL),
        "message": row["message"],
        "created_label": _label(row["created_at"]),
        "acknowledged": row["status"] != "open",
        "acknowledged_label": _label(row["acknowledged_at"]),
        "type": row["type"],
        "severity": row["severity"],
        "title": row["title"],
        "body": row["body"],
        "title_hi": row["title_hi"],
        "body_hi": row["body_hi"],
        "quote": row["quote"],
        "quote_lang": row["quote_lang"],
        "quote_en": row["quote_en"],
        "count": row["count"],
        "status": row["status"],
        "created_at": row["created_at"],
        "tab": tab_for(row["type"]),
    }


@router.get("/api/alerts")
def list_alerts(request: Request, patient_id: int | None = None) -> dict[str, Any]:
    """Open alerts plus the ones handled today (IST)."""
    conn = _open(request)
    try:
        patient = get_patient(conn)
        if patient is None or (patient_id is not None and patient_id != 1):
            raise HTTPException(status_code=404, detail=NO_PROFILE)
        consent = bool(patient["consent_caregiver_view"])
        today = request.app.state.clock.now().astimezone(IST).date().isoformat()
        rows = conn.execute(f"SELECT {COLS} FROM alerts ORDER BY id DESC").fetchall()
        shown = []
        for row in rows:
            if not _visible(row, consent):
                continue
            if row["status"] != "open":
                stamp = row["acknowledged_at"] or row["created_at"]
                if _label_day(stamp) != today:
                    continue
            shown.append(row)
            if len(shown) >= ALERT_LIMIT:
                break
        return {"alerts": [_alert_out(row) for row in shown], "hidden_by_consent": not consent}
    finally:
        conn.close()


def _label_day(value: str) -> str:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(IST).date().isoformat()


def _apply_action(request: Request, alert_id: int, action: str) -> dict[str, Any]:
    state = request.app.state
    conn = _open(request)
    changed = False
    try:
        patient = get_patient(conn)
        row = conn.execute(f"SELECT {COLS} FROM alerts WHERE id = ?", (alert_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="no such alert")
        consent = bool(patient and patient["consent_caregiver_view"])
        if not _visible(row, consent):
            raise HTTPException(status_code=403, detail=CONSENT_OFF)
        if action == "took" and row["type"] != "missed_dose":
            raise HTTPException(status_code=422, detail="took applies to missed-dose alerts only")
        now = state.clock.now().astimezone(timezone.utc).isoformat(timespec="microseconds")
        changed = set_status(conn, alert_id, action, now)
        order = orders.apply_alert_action(conn, alert_id, action) if changed else None
        recorded = dose_store.caregiver_took_dose(conn, row["created_at"]) if changed and action == "took" else None
        effect = alert_effects.apply_pattern_action(conn, row, action, now) if changed and row["type"] == "pattern" else None
        conn.commit()
        out = _alert_out(conn.execute(f"SELECT {COLS} FROM alerts WHERE id = ?", (alert_id,)).fetchone())
        if order and order["orders"]:
            out["orders"] = order["orders"]
            out["result_text"] = order["text"]
        if recorded is not None:
            out["doses_recorded"] = recorded
        if effect is not None:
            out["pattern_change"] = effect
    finally:
        conn.close()
    if changed:
        state.bus.publish("alert.acknowledged", {"id": alert_id})
        if recorded:
            state.bus.publish("dose.changed", {"status": "taken"})
    return out


@router.post("/api/alerts/{alert_id}/action")
async def alert_action(alert_id: int, request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError:
        body = None
    action = body.get("action") if isinstance(body, dict) else None
    if action not in ACTIONS:
        raise HTTPException(status_code=422, detail="action must be handled, approve, skip or took")
    return _apply_action(request, alert_id, action)


@router.post("/api/alerts/{alert_id}/acknowledge")
async def acknowledge_alert(alert_id: int, request: Request) -> dict[str, Any]:
    """Old dashboard alias for action=handled."""
    return _apply_action(request, alert_id, "handled")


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
