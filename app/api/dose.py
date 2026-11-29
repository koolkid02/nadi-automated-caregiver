"""The patient's taps on a dose call (plan 03-01, D-01, D-02).

POST /api/calls/{call_id}/dose-reply mirrors setup-reply: the body is closed, the option must be one the call offers, the
reply quotes the version it answers, and the call is claimed first so only one request can end it. Taken is recorded only
here, from the Taken option on an active dose call: not from Not yet, a decline, a timeout, a stale version or a second tap.
"""

import sqlite3

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.calls import _call_row, _expire, _open, _ref, _voiced
from app.calls import dose, dose_store
from app.calls.orchestrator import end_call
from app.calls.turns import TurnOut

router = APIRouter()

MAX_OPTION_CHARS = 20


class DoseReplyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    option_id: str = Field(max_length=MAX_OPTION_CHARS)
    expected_version: int


@router.post("/api/calls/{call_id}/dose-reply")
async def dose_reply(call_id: int, body: DoseReplyIn, request: Request) -> TurnOut:
    state = request.app.state
    ref = _ref(request)
    conn = _open(request)
    try:
        _expire(request, conn)
        row = _call_row(conn, call_id)  # 404 for an unknown call
        if row["kind"] != dose.DOSE_KIND or row["state"] != "active":
            raise HTTPException(status_code=409, detail="This is not an active dose call")
        lang = row["language"]
        offered = {option.id: option.label for option in dose.options(lang)}
        if body.option_id not in offered:
            raise HTTPException(status_code=422, detail="reply must be one of: " + ", ".join(offered))
        version = dose_store.patient_turns(conn, call_id)
        if body.expected_version != version:
            raise HTTPException(status_code=409, detail="This call has moved on")

        now = state.clock.now()
        now_iso = now.isoformat(timespec="microseconds")
        # Claim the active -> ended transition first: only the request that wins it writes turns and records the answer.
        if not end_call(conn, call_id, body.option_id, now, ("active",)):
            conn.rollback()
            raise HTTPException(status_code=409, detail="This call is not active")
        closing = dose.closing(body.option_id, row["attempt_no"], lang, ref)
        seq = conn.execute("SELECT COALESCE(MAX(seq), 0) AS n FROM call_turns WHERE call_id = ?", (call_id,)).fetchone()["n"]
        try:
            conn.execute(
                "INSERT INTO call_turns (call_id, seq, speaker, intent, intent_source, text, created_at) "
                "VALUES (?, ?, 'patient', ?, 'tap', ?, ?)",
                (call_id, seq + 1, body.option_id, offered[body.option_id], now_iso),
            )
            conn.execute(
                "INSERT INTO call_turns (call_id, seq, speaker, phrase_id, text, created_at) VALUES (?, ?, 'nadi', ?, ?, ?)",
                (call_id, seq + 2, closing[0].phrase_id, closing[0].text, now_iso),
            )
        except sqlite3.IntegrityError:  # a double tap raced us to this turn position (ux_turn_seq)
            conn.rollback()
            raise HTTPException(status_code=409, detail="This call has moved on") from None
        events = dose_store.settle(conn, now, ref)  # the slot moves on in the same transaction as the end of the call
        conn.commit()
    finally:
        conn.close()
    state.bus.publish("call.ended", {"call_id": call_id, "outcome": body.option_id})
    for event_type, data in events:
        state.bus.publish(event_type, data)
    turn = TurnOut(
        call_id=call_id,
        state="ended",
        say=closing,
        expects="none",
        quick_replies=[],
        ended=True,
        options=[],
        version=version + 1,
    )
    return await _voiced(request, turn)
