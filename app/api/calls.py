"""Phone and call endpoints: SSE doorbell, call state, answer / reply / decline, call log."""

import asyncio
import json
import sqlite3
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.calls.orchestrator import end_call, expire_ringing
from app.calls.turns import TEST_CALL_QUICK_REPLIES, Received, TurnOut, closing_turn, opening_turn
from app.clock import format_ist
from app.db.connection import connect
from app.db.repo import get_patient
from app.refdata.loader import ReferenceData, get_reference_data

router = APIRouter()

KEEPALIVE_SECONDS = 15


def _ref(request: Request) -> ReferenceData:
    state = request.app.state
    ref = getattr(state, "ref", None)
    return ref if ref is not None else get_reference_data(state.settings.nadi_data_dir)


def _open(request: Request) -> sqlite3.Connection:
    return connect(request.app.state.settings.db_path)


def _sse_frame(event: dict) -> str:
    return f"id: {event['id']}\nevent: {event['type']}\ndata: {json.dumps(event['data'])}\n\n"


@router.get("/api/events")
async def events(request: Request) -> StreamingResponse:
    bus = request.app.state.bus

    async def stream():
        queue = bus.subscribe()
        try:
            yield ": connected\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=KEEPALIVE_SECONDS)
                except asyncio.TimeoutError:
                    if await request.is_disconnected():
                        break
                    yield ": keepalive\n\n"
                    continue
                yield _sse_frame(event)
        finally:
            bus.unsubscribe(queue)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _call_row(conn: sqlite3.Connection, call_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM calls WHERE id = ?", (call_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="call not found")
    return row


def _expire(request: Request, conn: sqlite3.Connection) -> None:
    # The scheduler does this every 5 s; doing it here too means a stale ring is never
    # answerable and never shown, even between ticks.
    state = request.app.state
    expire_ringing(conn, state.bus, state.clock.now())


@router.get("/api/phone/state")
async def phone_state(request: Request) -> dict:
    conn = _open(request)
    try:
        _expire(request, conn)
        row = conn.execute(
            "SELECT * FROM calls WHERE state IN ('ringing', 'active') ORDER BY id DESC LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return {"call": None}
    call = {
        "id": row["id"],
        "state": row["state"],
        "kind": row["kind"],
        "language": row["language"],
        "slot_label": row["slot_label"],
    }
    if row["state"] == "active":
        call["turn"] = opening_turn(row["id"], _ref(request), row["language"]).model_dump()
    return {"call": call}


@router.post("/api/calls/{call_id}/answer")
async def answer_call(call_id: int, request: Request) -> TurnOut:
    state = request.app.state
    conn = _open(request)
    try:
        _expire(request, conn)
        row = _call_row(conn, call_id)
        now_iso = state.clock.now().isoformat(timespec="microseconds")
        cur = conn.execute(
            "UPDATE calls SET state = 'active', answered_at = ? WHERE id = ? AND state = 'ringing'",
            (now_iso, call_id),
        )
        if cur.rowcount != 1:
            conn.rollback()
            raise HTTPException(status_code=409, detail="call is no longer ringing")
        turn = opening_turn(call_id, _ref(request), row["language"])
        conn.execute(
            "INSERT INTO call_turns (call_id, seq, speaker, phrase_id, text, created_at) "
            "VALUES (?, 1, 'nadi', ?, ?, ?)",
            (call_id, turn.say[0].phrase_id, turn.say[0].text, now_iso),
        )
        conn.commit()
    finally:
        conn.close()
    return turn


class ReplyIn(BaseModel):
    type: str
    value: str


@router.post("/api/calls/{call_id}/reply")
async def reply_to_call(call_id: int, body: ReplyIn, request: Request) -> TurnOut:
    state = request.app.state
    if body.type != "choice" or body.value not in TEST_CALL_QUICK_REPLIES:
        raise HTTPException(status_code=422, detail="reply must be one of: " + ", ".join(TEST_CALL_QUICK_REPLIES))
    conn = _open(request)
    try:
        _expire(request, conn)
        row = _call_row(conn, call_id)
        if row["state"] != "active":
            raise HTTPException(status_code=409, detail="call is not active")
        now = state.clock.now()
        now_iso = now.isoformat(timespec="microseconds")
        received = Received(kind="tap", text=body.value, note="Reply received")
        turn = closing_turn(call_id, _ref(request), row["language"], received)
        conn.execute(
            "INSERT INTO call_turns (call_id, seq, speaker, intent, intent_source, text, created_at) "
            "VALUES (?, 2, 'patient', 'ack', 'tap', ?, ?)",
            (call_id, body.value, now_iso),
        )
        conn.execute(
            "INSERT INTO call_turns (call_id, seq, speaker, phrase_id, text, created_at) "
            "VALUES (?, 3, 'nadi', ?, ?, ?)",
            (call_id, turn.say[0].phrase_id, turn.say[0].text, now_iso),
        )
        end_call(conn, call_id, "replied", now, ("active",))
        conn.commit()
    finally:
        conn.close()
    state.bus.publish("call.ended", {"call_id": call_id, "outcome": "replied"})
    return turn


@router.post("/api/calls/{call_id}/decline")
async def decline_call(call_id: int, request: Request) -> dict:
    state = request.app.state
    conn = _open(request)
    try:
        _expire(request, conn)
        _call_row(conn, call_id)
        changed = end_call(conn, call_id, "declined", state.clock.now(), ("ringing",))
        if not changed:
            conn.rollback()
            raise HTTPException(status_code=409, detail="call is no longer ringing")
        conn.commit()
    finally:
        conn.close()
    state.bus.publish("call.ended", {"call_id": call_id, "outcome": "declined"})
    return {"call_id": call_id, "outcome": "declined"}


RECENT_LIMIT = 10


@router.get("/api/calls/recent")
def recent_calls(request: Request) -> dict:
    """Newest calls for the caregiver dashboard, only with the caregiver-view consent (PROF-03)."""
    conn = _open(request)
    try:
        patient = get_patient(conn)
        if patient is None:
            raise HTTPException(status_code=404, detail="no patient profile")
        if not patient["consent_caregiver_view"]:
            raise HTTPException(status_code=403, detail="Caregiver view is off in the consent settings")
        rows = conn.execute(
            "SELECT id, kind, slot_label, created_at, outcome FROM calls ORDER BY id DESC LIMIT ?",
            (RECENT_LIMIT,),
        ).fetchall()
        calls = []
        for row in rows:
            reply = conn.execute(
                "SELECT text FROM call_turns WHERE call_id = ? AND speaker = 'patient' ORDER BY seq LIMIT 1",
                (row["id"],),
            ).fetchone()
            calls.append(
                {
                    "id": row["id"],
                    "kind": row["kind"],
                    "slot_label": row["slot_label"],
                    "started_label": format_ist(datetime.fromisoformat(row["created_at"])),
                    "outcome": row["outcome"],
                    "reply": reply["text"] if reply else None,
                }
            )
    finally:
        conn.close()
    return {"calls": calls}
