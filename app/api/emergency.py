"""The emergency redirect over HTTP (SIMULATED telephony: no real call, no real audio bridge).

Caregiver phone (/caregiver-phone): GET /api/caregiver-phone/state, POST /api/caregiver-phone/calls/{id}/answer|decline|hangup.
Acknowledge ("I'm with her"): POST /api/emergency/{id}/acknowledge. Patient phone strip: GET /api/emergency/state.
Demo: POST /api/demo/simulate-emergency runs the same code path as an urgent word on a call, without anyone speaking.
Calling 108 is a plain tel: link in the page, not an API.
"""

import sqlite3
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from app import profile_settings
from app.api.calls import _open, _ref
from app.calls import safety
from app.db.repo import get_patient
from app.emergency import machine, phrases
from app.emergency.model import RING_SECONDS, active, caregiver_name, first_name, live_call, parse
from app.refdata.loader import phrase

router = APIRouter()

RECENT_ACK = timedelta(minutes=2)
DEMO_QUOTE = {"en": "I have a little chest pain", "hi": "मुझे सीने में थोड़ा दर्द है"}


def _publish(request: Request, events: list[tuple[str, dict[str, Any]]]) -> None:
    for kind, data in events:
        request.app.state.bus.publish(kind, data)


def _words(lang: str) -> dict[str, str]:
    merged = dict(phrases.table("en"))
    merged.update(phrases.table(lang))
    return merged


def _alert_quote(conn: sqlite3.Connection, alert_id: int | None) -> dict[str, str | None]:
    row = conn.execute("SELECT quote, quote_lang, quote_en FROM alerts WHERE id = ?", (alert_id,)).fetchone() if alert_id else None
    return {"quote": row["quote"] if row else None, "quote_lang": row["quote_lang"] if row else None, "quote_en": row["quote_en"] if row else None}


def _tick_clock(request: Request, conn: sqlite3.Connection) -> list:
    """Bring ring timeouts and acknowledgements up to date before a read, so a stale ring is never shown."""
    from app.emergency import run_tick

    events = run_tick(conn, request.app.state.clock.now())
    conn.commit()
    return events


@router.get("/api/caregiver-phone/state")
def caregiver_phone_state(request: Request) -> dict[str, Any]:
    """What the caregiver's simulated phone shows: idle, a full-screen ring, or the Connected screen."""
    now = request.app.state.clock.now()
    conn = _open(request)
    try:
        events = _tick_clock(request, conn)
        patient = get_patient(conn)
        lang = patient["language"] if patient else "en"
        out: dict[str, Any] = {"lang": lang, "words": _words(lang), "now_iso": now.isoformat(), "emergency": None, "call": None}
        em = active(conn) if patient and patient["consent_caregiver_view"] else None
        if em is not None:
            nick = profile_settings.nickname(conn, patient)
            out["emergency"] = {"id": em["id"], "status": em["status"], "round": em["round"], "patient_nickname": nick, **_alert_quote(conn, em["alert_id"])}
            call = live_call(conn, em["id"])
            if call is not None:
                left = max(0, RING_SECONDS - int((now - parse(call["created_at"])).total_seconds())) if call["state"] == "ringing" else 0
                out["call"] = {"id": call["id"], "state": call["state"], "contact_name": call["contact_name"], "role": call["role"], "ring_seconds_left": left, "answered_at": call["answered_at"]}
    finally:
        conn.close()
    _publish(request, events)
    return out


def _act(request: Request, call_id: int, fn_name: str, gone: str) -> dict[str, Any]:
    conn = _open(request)
    try:
        events = getattr(machine, fn_name)(conn, call_id, request.app.state.clock.now())
        if events is None:
            conn.rollback()
            raise HTTPException(status_code=409, detail=gone)
        conn.commit()
    finally:
        conn.close()
    _publish(request, events)
    return {"call_id": call_id, "ok": True}


@router.post("/api/caregiver-phone/calls/{call_id}/answer")
def answer(call_id: int, request: Request) -> dict[str, Any]:
    return _act(request, call_id, "answer", "That call is no longer ringing")


@router.post("/api/caregiver-phone/calls/{call_id}/decline")
def decline(call_id: int, request: Request) -> dict[str, Any]:
    return _act(request, call_id, "decline", "That call is no longer ringing")


@router.post("/api/caregiver-phone/calls/{call_id}/hangup")
def hangup(call_id: int, request: Request) -> dict[str, Any]:
    return _act(request, call_id, "hangup", "That call is not connected")


@router.post("/api/emergency/{emergency_id}/acknowledge")
def acknowledge(emergency_id: int, request: Request) -> dict[str, Any]:
    """The caregiver says "I'm with her": the ladder and the check-back calls stop, the urgent alert is marked handled."""
    conn = _open(request)
    try:
        events = machine.acknowledge(conn, emergency_id, request.app.state.clock.now(), by="caregiver")
        if events is None:
            conn.rollback()
            raise HTTPException(status_code=409, detail="This emergency is not running")
        conn.commit()
    finally:
        conn.close()
    _publish(request, events)
    return {"id": emergency_id, "status": "acknowledged"}


@router.get("/api/emergency/state")
def emergency_state(request: Request) -> dict[str, Any]:
    """The status line on the patient's phone while an emergency runs ("Nadi is contacting Priya (simulated)")."""
    now = request.app.state.clock.now()
    conn = _open(request)
    try:
        events = _tick_clock(request, conn)
        patient = get_patient(conn)
        lang = patient["language"] if patient else "en"
        name = first_name(caregiver_name(conn))
        em = active(conn)
        recent = None
        if em is None:
            recent = conn.execute("SELECT * FROM emergency_events WHERE status = 'acknowledged' ORDER BY id DESC LIMIT 1").fetchone()
            if recent is not None and now - parse(recent["acknowledged_at"]) > RECENT_ACK:
                recent = None
        shown = em or recent
        status = None
        line = None
        if shown is not None:
            call = live_call(conn, shown["id"]) if em is not None else None
            status = "connected" if call is not None and call["state"] == "answered" else shown["status"]
            key = {"alerting": "strip_contacting", "connected": "strip_contacting", "unreached": "strip_unreached", "acknowledged": "strip_reached"}[
                shown["status"] if status != "connected" else "alerting"
            ]
            line = phrases.line(lang, "strip_connected" if status == "connected" else key, caregiver=name)
        out = {"lang": lang, "active": None if shown is None else {"id": shown["id"], "status": status, "line": line, "caregiver": name}}
    finally:
        conn.close()
    _publish(request, events)
    return out


@router.post("/api/demo/simulate-emergency")
def simulate_emergency(request: Request) -> dict[str, Any]:
    """DEMO: the same path as an urgent word on a call (the warning alert, then the redirect), without anyone speaking."""
    state = request.app.state
    ref = _ref(request)
    now = state.clock.now()
    conn = _open(request)
    try:
        patient = get_patient(conn)
        if patient is None:
            raise HTTPException(status_code=409, detail="Save the patient profile first.")
        lang = patient["language"]
        line = machine.warning_line(conn, patient, lang)
        alerted = safety.raise_warning(conn, ref, patient, now.isoformat(timespec="microseconds"))
        events = machine.start(
            conn, patient, now, call_id=None, source="demo", alert_events=alerted, quote=DEMO_QUOTE.get(lang, DEMO_QUOTE["en"]), quote_lang=lang
        )
        conn.commit()
    finally:
        conn.close()
    _publish(request, [*alerted, *events])
    text = line.text if line is not None else phrase(ref, lang, "call_warning")
    return {"started": bool(events), "say": text, "demo": True}
