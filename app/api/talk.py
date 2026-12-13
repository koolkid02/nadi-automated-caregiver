"""The open conversations of the SIMULATED phone: the patient calls Nadi (inbound), and the welcome call's check-in.

POST /api/phone/call-nadi          the patient presses "Call Nadi": a call row (kind inbound) that is connected at once; the page
                                   waits a short beat before it calls this (Nadi "picks up") and then listens first.
POST /api/calls/{id}/talk          one turn: {text} typed or tapped words, {option} a tap (doctor|hospital|no), {silence: true}.
POST /api/calls/{id}/talk-voice    one turn as audio (held in memory only, never stored).
All of it is simulated: no real call is placed, no real doctor or hospital is contacted. Engine: app/calls/talk.py.
"""

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.datastructures import UploadFile

from app import debug_trace, trace_readings
from app.api.calls import _call_row, _expire, _open, _ref, _voiced
from app.api.probe import EXT_BY_MIME, MAX_AUDIO_BYTES, MAX_BODY_BYTES
from app.calls import talk
from app.calls.orchestrator import TEST_KIND
from app.calls.turns import TurnOut
from app.db.repo import get_patient
from app.providers.base import ProviderUnavailable
from app.providers.sarvam.client import SarvamError
from app.voice import LANG_CODES

log = logging.getLogger("nadi")
router = APIRouter()


class TalkIn(BaseModel):
    text: str | None = Field(default=None, max_length=500)
    option: str | None = Field(default=None, max_length=20)
    silence: bool = False


def _iso(now) -> str:
    return now.isoformat(timespec="microseconds")


@router.post("/api/phone/call-nadi")
async def call_nadi(request: Request) -> dict[str, Any]:
    """The patient calls Nadi (simulated). A call is refused with a fixed line when another call is open or calls are off."""
    state = request.app.state
    ref = _ref(request)
    conn = _open(request)
    try:
        patient = get_patient(conn)
        if patient is None:
            raise HTTPException(status_code=409, detail="Save the patient profile first.")
        _expire(request, conn)
        lang = patient["language"]
        refused = talk.inbound_gate(conn, patient, lang, ref)
        if refused is not None:
            return {"placed": False, "reason": "busy" if refused.phrase_id == "in_busy" else "off", "call_id": None, "language": lang,
                    "say": [(await _voiced(request, _wrap(0, [refused]))).say[0].model_dump()]}
        now = _iso(state.clock.now())
        cur = conn.execute(
            "INSERT INTO calls (patient_id, direction, kind, slot_label, slot_at, language, state, created_at, answered_at) "
            "VALUES (1, 'inbound', ?, 'inbound', ?, ?, 'active', ?, ?)",
            (talk.INBOUND_KIND, now, lang, now, now),
        )
        call_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    state.bus.publish("call.started", {"call_id": call_id, "kind": talk.INBOUND_KIND})
    return {"placed": True, "reason": None, "call_id": call_id, "language": lang, "listen_first_ms": talk.LISTEN_FIRST_MS,
            "kind": talk.INBOUND_KIND, "slot_label": "inbound", "say": []}


def _wrap(call_id: int, says, *, ended: bool = False, options=None, heard: str | None = None) -> TurnOut:
    return TurnOut(call_id=call_id, state="ended" if ended else "active", say=list(says), expects="none" if ended else "reply",
                   quick_replies=[], ended=ended, options=list(options or []))


def _talkable(conn, row) -> None:
    """Inbound calls, and a welcome call once her OK has been recorded, are open conversations; nothing else is."""
    if row["state"] != "active":
        raise HTTPException(status_code=409, detail="call is not active")
    if row["kind"] == talk.INBOUND_KIND:
        return
    if row["kind"] == TEST_KIND and row["slot_label"] == "welcome" and conn.execute(
        "SELECT 1 FROM call_turns WHERE call_id = ? AND speaker = 'patient' LIMIT 1", (row["id"],)
    ).fetchone():
        return
    raise HTTPException(status_code=409, detail="this call is answered on its own screen")


async def _run(request: Request, call_id: int, text: str | None, option: str | None, source: str, heard: str | None) -> dict[str, Any]:
    state = request.app.state
    ref = _ref(request)
    conn = _open(request)
    try:
        _expire(request, conn)
        row = _call_row(conn, call_id)
        _talkable(conn, row)
        patient = get_patient(conn)
        now = state.clock.now()
        data_dir = state.settings.nadi_data_dir
        if debug_trace.enabled():  # dev trace: the state before the turn and what the readers make of the words
            debug_trace.note(
                call_id=call_id, call_kind=debug_trace.kind_label(row), lang=row["language"],
                step=talk._stage(talk._history(conn, call_id)), heard=text, tap=option, source=source,
            )
            debug_trace.reading(**trace_readings.of(text, ref, data_dir))
        if row["kind"] == talk.INBOUND_KIND:
            out = talk.inbound_step(conn, row, patient, text, option, source, now, ref, data_dir)
        else:
            out = talk.welcome_step(conn, row, patient, text, source, now, ref, data_dir)
        talk.write_out(conn, call_id, now, out, source if (text or option) else "none")
        debug_trace.note(decision=out.intent, ended=out.ended or None, outcome=out.outcome)
        debug_trace.said(out.say)
        conn.commit()
    finally:
        conn.close()
    if out.ended:
        state.bus.publish("call.ended", {"call_id": call_id, "outcome": out.outcome})
    for event_type, data in out.events:
        state.bus.publish(event_type, data)
    turn = await _voiced(request, _wrap(call_id, out.say, ended=out.ended, options=out.options))
    body = turn.model_dump()
    body["heard"] = heard
    return body


@router.post("/api/calls/{call_id}/talk")
async def talk_turn(call_id: int, body: TalkIn, request: Request) -> dict[str, Any]:
    text = (body.text or "").strip() or None
    if body.option is not None and body.option not in ("doctor", "hospital", "no"):
        raise HTTPException(status_code=422, detail="unknown option")
    if body.silence or (text is None and body.option is None):
        return await _run(request, call_id, None, None, "none", None)
    return await _run(request, call_id, text, body.option, "tap" if body.option else "text", text if not body.option else None)


@router.post("/api/calls/{call_id}/talk-voice")
async def talk_voice(call_id: int, request: Request) -> dict[str, Any]:
    """A spoken turn. The audio lives in memory only; the transcript is returned once as `heard` and never stored."""
    state = request.app.state
    declared = request.headers.get("content-length")
    if declared is None:
        raise HTTPException(status_code=411, detail="Content-Length is required.")
    try:
        if int(declared) > MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail="Audio is larger than 2 MB.")
    except ValueError:
        raise HTTPException(status_code=400, detail="Bad Content-Length.") from None
    conn = _open(request)
    try:
        _expire(request, conn)
        row = _call_row(conn, call_id)
        _talkable(conn, row)
        language = row["language"]
    finally:
        conn.close()
    form = await request.form(max_files=1, max_fields=10)
    try:
        upload = form.get("audio")
        if not isinstance(upload, UploadFile):
            raise HTTPException(status_code=422, detail="Send the recording as multipart field 'audio'.")
        audio = await upload.read(MAX_AUDIO_BYTES + 1)
        if len(audio) > MAX_AUDIO_BYTES:
            raise HTTPException(status_code=413, detail="Audio is larger than 2 MB.")
        mime = (upload.content_type or "").split(";", 1)[0].strip().lower()
        ext = EXT_BY_MIME.get(mime)
        if ext is None:
            raise HTTPException(status_code=415, detail=f"Unsupported audio type {mime or '(none)'}.")
    finally:
        await form.close()
    heard: str | None = None
    try:
        transcript = await state.providers.stt.transcribe(audio, file_name=f"rec.{ext}", content_type=mime, language_code=LANG_CODES[language])
        heard = (transcript.text if transcript else "").strip() or None
        debug_trace.trace("talk_voice", call_id=call_id, lang=language, transcript=heard or "")  # dev trace only (NADI_DEBUG_TRACE)
    except (SarvamError, ProviderUnavailable) as exc:
        log.warning("talk voice not transcribed status=%s", getattr(exc, "status", type(exc).__name__))
    finally:
        del audio
    return await _run(request, call_id, heard, None, "voice" if heard else "none", heard)
