"""Demo controls: the app clock and time travel (INFRA-05, D-09 to D-12)."""

from datetime import timedelta

from fastapi import APIRouter, Request

from app.calls import dose_store
from app.calls.orchestrator import next_event_after, tick
from app.clock import format_ist, format_offset
from app.db.connection import connect
from app.db.repo import clear_calls_stopped

router = APIRouter()

NO_CALLS_HINT = "Save a patient profile with call consent to get calls."
CALLS_STOPPED_HINT = "Calls are stopped: the patient asked Nadi to stop calling."


def clock_payload(clock) -> dict:
    now = clock.now()
    return {
        "now_iso": now.isoformat(),
        "now_label": format_ist(now),
        "offset_seconds": clock.offset_seconds,
        "offset_label": format_offset(clock.offset_seconds),
    }


@router.get("/api/clock")
def read_clock(request: Request) -> dict:
    return clock_payload(request.app.state.clock)


@router.post("/api/demo/time-travel")
async def time_travel(request: Request) -> dict:
    """Jump to one second past the next event, then run the real tick right away (D-10)."""
    state = request.app.state
    db_path = state.settings.db_path

    conn = connect(db_path)
    try:
        slot = next_event_after(conn, state.clock.now())
    finally:
        conn.close()

    state.clock.jump_to(slot.at + timedelta(seconds=1))
    result = await tick(
        db_path=db_path,
        bus=state.bus,
        now=state.clock.now(),
        providers=getattr(state, "providers", None),
        ref=getattr(state, "ref", None),
    )

    payload = clock_payload(state.clock)
    state.bus.publish("clock.changed", payload)
    hint = None
    if result.reason in ("no_profile", "no_consent"):
        hint = NO_CALLS_HINT
    elif result.reason == "calls_stopped":
        hint = CALLS_STOPPED_HINT
    return {
        "clock": payload,
        "jumped_to": {"label": slot.label.capitalize(), "at_label": format_ist(slot.at)},
        "rang": result.rang,
        "call_id": result.call_id,
        "hint": hint,
    }


@router.post("/api/demo/reset")
async def reset_demo(request: Request) -> dict:
    """Clock back to real time; call records, dose slots, alerts and the stopped-calls flag cleared. The profile and the saved
    medicines are kept (D-07, D-11), so the demo can be rerun from the first dose."""
    state = request.app.state
    state.clock.reset()
    conn = connect(state.settings.db_path)
    try:
        conn.execute("DELETE FROM call_turns")
        conn.execute("DELETE FROM calls")
        conn.execute("DELETE FROM alerts")
        dose_store.clear(conn)
        clear_calls_stopped(conn)  # the demo can be rerun after a stop the patient asked for; the profile and saved schedules are kept
        conn.commit()
    finally:
        conn.close()
    payload = clock_payload(state.clock)
    state.bus.publish("clock.changed", payload)
    state.bus.publish("calls.reset", {})
    return payload
