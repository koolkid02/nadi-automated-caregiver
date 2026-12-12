"""The simulated phone page (/phone): its home data, the hang-up, and the demo controls that make a call ring on request.

Nothing here places a real call. Ring now moves the demo clock to the next scheduled dose call (the same jump as the
time-travel button) and runs the real tick, so the call that rings is the real one; with no schedule it places the existing
test call. When calls may not ring, ring_plan() says exactly why (the family rules and the consent are honoured, never
bypassed): the page shows that reason instead of a button that does nothing.
"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from app import profile_settings
from app.api.calls import _call_row, _expire, _open
from app.api.demo import clock_payload
from app.calls import dose_store
from app.calls.orchestrator import TEST_KIND, end_call, tick
from app.clock import format_ist
from app.db.repo import calls_stopped, get_patient

router = APIRouter()

SKIP_MINUTES = 15
NOTIFICATION_LIMIT = 4
RECENT_CALLS = 12

# reason -> the sentence the demo panel shows. Plain words for the person running the demo.
REASONS = {
    "no_profile": "No patient yet. Save the patient profile in Setup first.",
    "no_consent": "Calls are off: the welcome call has not recorded consent yet. Start the welcome call.",
    "calls_stopped": "Calls are stopped: the patient asked Nadi to stop calling. Reset the demo to ring again.",
    "reminders_off": "Calls are off: reminders are switched off in the setup profile.",
    "quiet_hours": "Calls are paused: the setup profile has quiet hours on and it is inside them. Skip ahead past them.",
    "busy": "A call is already ringing or in progress.",
}


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _names(items_json: str | None) -> list[str]:
    if not items_json:
        return []
    try:
        return [str(item["name"]) for item in json.loads(items_json) if item.get("name")]
    except (ValueError, TypeError, KeyError):
        return []


def ring_plan(conn: sqlite3.Connection, now: datetime) -> dict[str, Any]:
    """What Ring now would do: {mode: dose|test|welcome|blocked, reason, message, next_label, next_at_label}."""
    plan: dict[str, Any] = {"mode": "blocked", "reason": None, "message": "", "next_label": None, "next_at_label": None}

    def blocked(reason: str) -> dict[str, Any]:
        return {**plan, "mode": "welcome" if reason == "no_consent" else "blocked", "reason": reason, "message": REASONS[reason]}

    patient = get_patient(conn)
    if patient is None:
        return blocked("no_profile")
    if conn.execute("SELECT 1 FROM calls WHERE state IN ('ringing', 'active') LIMIT 1").fetchone():
        return blocked("busy")
    if calls_stopped(conn) is not None:
        return blocked("calls_stopped")
    if not patient["consent_calls"]:
        return blocked("no_consent")
    reason = profile_settings.call_block_reason(conn, now)
    if reason is not None:
        return blocked(reason)
    event = dose_store.next_event(conn, now)
    if event is not None:
        label = event.label[:1].upper() + event.label[1:]
        return {**plan, "mode": "dose", "next_label": label, "next_at_label": format_ist(event.at), "message": f"Next call: {label} at {format_ist(event.at)}."}
    return {**plan, "mode": "test", "message": "No medicines are scheduled yet. Ring a test call instead."}


@router.get("/api/phone/home")
def phone_home(request: Request) -> dict:
    """The lock screen: the app clock, the patient's language, the notification stack and what Ring now would do."""
    state = request.app.state
    now = state.clock.now()
    conn = _open(request)
    try:
        _expire(request, conn)
        patient = get_patient(conn)
        rows = conn.execute(
            "SELECT calls.id, calls.kind, calls.slot_label, calls.outcome, calls.created_at, calls.language, dose_slots.items_json "
            "FROM calls LEFT JOIN dose_slots ON dose_slots.id = calls.group_id "
            "WHERE calls.state = 'active' OR (calls.state = 'ended' AND calls.outcome IS NOT NULL) ORDER BY calls.id DESC LIMIT ?",
            (RECENT_CALLS,),
        ).fetchall()
        plan = ring_plan(conn, now)
    finally:
        conn.close()
    notifications: list[dict[str, Any]] = []
    answered_later = False  # a newer answered call clears the older missed ones
    for row in rows:
        missed = row["outcome"] == "no_answer"
        if missed and answered_later:
            continue
        if not missed and row["outcome"] != "declined":
            answered_later = True  # answered (even if still going on)
        if row["outcome"] in ("declined", None):
            continue
        notifications.append(
            {
                "call_id": row["id"],
                "kind": row["kind"],
                "slot_label": row["slot_label"],
                "outcome": row["outcome"],
                "missed": missed,
                "at_iso": row["created_at"],
                "medicines": _names(row["items_json"]),
            }
        )
        if len(notifications) == NOTIFICATION_LIMIT:
            break
    return {
        "patient": {"name": patient["name"], "language": patient["language"]} if patient else None,
        "clock": clock_payload(state.clock),
        "notifications": notifications,
        "ring": plan,
    }


@router.get("/api/phone/call-info/{call_id}")
def call_info(call_id: int, request: Request) -> dict:
    """What an incoming call is about: its kind, label, language and, for a dose call, the medicine names."""
    conn = _open(request)
    try:
        _call_row(conn, call_id)
        row = conn.execute(
            "SELECT calls.id, calls.kind, calls.slot_label, calls.language, calls.outcome, calls.state, calls.created_at, "
            "calls.answered_at, calls.ended_at, dose_slots.items_json FROM calls "
            "LEFT JOIN dose_slots ON dose_slots.id = calls.group_id WHERE calls.id = ?",
            (call_id,),
        ).fetchone()
    finally:
        conn.close()
    return {
        "id": row["id"],
        "kind": row["kind"],
        "slot_label": row["slot_label"],
        "language": row["language"],
        "state": row["state"],
        "outcome": row["outcome"],
        "medicines": _names(row["items_json"]),
    }


@router.post("/api/calls/{call_id}/hangup")
async def hang_up(call_id: int, request: Request) -> dict:
    """End Call on the phone: an active call ends as 'abandoned' and its dose slot settles like Not yet. Never marks a dose taken."""
    state = request.app.state
    conn = _open(request)
    try:
        _expire(request, conn)
        _call_row(conn, call_id)
        now = state.clock.now()
        if not end_call(conn, call_id, "abandoned", now, ("active",)):
            conn.rollback()
            raise HTTPException(status_code=409, detail="call is not active")
        from app.api.calls import _ref

        events = dose_store.settle(conn, now, _ref(request))
        conn.commit()
    finally:
        conn.close()
    state.bus.publish("call.ended", {"call_id": call_id, "outcome": "abandoned"})
    for event_type, data in events:
        state.bus.publish(event_type, data)
    return {"call_id": call_id, "outcome": "abandoned"}


async def _ring_test_call(request: Request) -> dict:
    state = request.app.state
    conn = _open(request)
    try:
        patient = get_patient(conn)
        now = state.clock.now()
        language = patient["language"]
        cur = conn.execute(
            "INSERT INTO calls (patient_id, kind, slot_label, slot_at, language, state, created_at) VALUES (1, ?, 'test', ?, ?, 'ringing', ?)",
            (TEST_KIND, _iso(now), language, _iso(now)),
        )
        call_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    await state.providers.telephony.place_call(call_id=call_id, kind=TEST_KIND, language=language, slot_label="test")
    return {"rang": True, "call_id": call_id, "mode": "test"}


@router.post("/api/demo/ring-now")
async def ring_now(request: Request) -> dict:
    """Ring the phone now: the next scheduled call (clock jump + the real tick), else a test call, else the reason it cannot."""
    state = request.app.state
    conn = _open(request)
    try:
        plan = ring_plan(conn, state.clock.now())
    finally:
        conn.close()
    if plan["mode"] == "welcome":
        from app.api.setup_profile import welcome_call

        placed = await welcome_call(request)
        return {"rang": placed["placed"], "call_id": placed["call_id"], "mode": "welcome", "message": plan["message"] if not placed["placed"] else "The welcome call is ringing."}
    if plan["mode"] == "blocked":
        return {"rang": False, "call_id": None, "mode": "blocked", "reason": plan["reason"], "message": plan["message"]}
    if plan["mode"] == "test":
        return {**await _ring_test_call(request), "message": "A test call is ringing."}

    conn = _open(request)
    try:
        event = dose_store.next_event(conn, state.clock.now())
    finally:
        conn.close()
    if event is None:
        return {**await _ring_test_call(request), "message": "A test call is ringing."}
    state.clock.jump_to(event.at + timedelta(seconds=1))
    result = await tick(
        db_path=state.settings.db_path,
        bus=state.bus,
        now=state.clock.now(),
        providers=getattr(state, "providers", None),
        ref=getattr(state, "ref", None),
    )
    state.bus.publish("clock.changed", clock_payload(state.clock))
    message = "The call is ringing." if result.rang else f"The clock moved to {format_ist(event.at)} but nothing rang ({result.reason})."
    return {"rang": result.rang, "call_id": result.call_id, "mode": "dose", "message": message, "clock": clock_payload(state.clock)}


NEXT_CALL_LEAD = timedelta(seconds=3)


@router.post("/api/demo/next-call")
async def next_call(request: Request) -> dict:
    """Demo: move the demo clock to a few seconds before the next scheduled dose slot and let the scheduler ring it.
    Nothing is rung here; the heartbeat does that within its 5 s tick. SIMULATED: no real call is placed."""
    state = request.app.state
    conn = _open(request)
    try:
        event = dose_store.next_event(conn, state.clock.now())
    finally:
        conn.close()
    if event is None:
        return {"jumped": False, "slot": None, "message": "There are no more scheduled dose calls to jump to."}
    state.clock.jump_to(event.at - NEXT_CALL_LEAD)
    payload = clock_payload(state.clock)
    state.bus.publish("clock.changed", payload)
    label = event.label[:1].upper() + event.label[1:]
    return {"jumped": True, "slot": label, "at_label": format_ist(event.at), "clock": payload,
            "message": f"Jumped to {label} at {format_ist(event.at)}. The call rings in a few seconds."}


@router.post("/api/demo/skip")
async def skip_ahead(request: Request) -> dict:
    """Move the demo clock 15 minutes on and run the real tick (a due call rings, a stale ring ends as missed)."""
    state = request.app.state
    state.clock.jump_to(state.clock.now() + timedelta(minutes=SKIP_MINUTES))
    result = await tick(
        db_path=state.settings.db_path,
        bus=state.bus,
        now=state.clock.now(),
        providers=getattr(state, "providers", None),
        ref=getattr(state, "ref", None),
    )
    payload = clock_payload(state.clock)
    state.bus.publish("clock.changed", payload)
    return {"clock": payload, "rang": result.rang, "call_id": result.call_id, "reason": None if result.rang else result.reason}
