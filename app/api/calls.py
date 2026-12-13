"""Phone and call endpoints: SSE doorbell, call state, answer / reply / decline, call log."""

import asyncio
import json
import logging
import sqlite3
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.datastructures import UploadFile

from app.api.chat import setup_turn
from app.api.probe import EXT_BY_MIME, MAX_AUDIO_BYTES, MAX_BODY_BYTES
from app import debug_trace, emergency, memory, trace_readings
from app.calls import checkins, dose_store, talk
from app.calls.dose import DOSE_KIND, find_warning, wants_stop
from app.calls.orchestrator import TEST_KIND, end_call, expire_ringing
from app.calls.safety import raise_warning, raise_warning_once, stop_all
from app.calls.setup import SETUP_KIND
from app.calls.turns import TEST_CALL_QUICK_REPLIES, Received, Say, TurnOut, closing_turn, opening_turn
from app.clock import format_ist
from app.db.connection import connect
from app.db.repo import get_patient
from app.providers.base import ProviderUnavailable
from app.providers.sarvam.client import SarvamError
from app.refdata.loader import ReferenceData, get_reference_data, phrase
from app.voice import LANG_CODES

log = logging.getLogger("nadi")

router = APIRouter()

KEEPALIVE_SECONDS = 15
NOT_A_TEST_CALL = "This call is answered on its own screen"


def _ref(request: Request) -> ReferenceData:
    state = request.app.state
    ref = getattr(state, "ref", None)
    return ref if ref is not None else get_reference_data(state.settings.nadi_data_dir)


def _open(request: Request) -> sqlite3.Connection:
    return connect(request.app.state.settings.db_path)


async def _voiced(request: Request, turn: TurnOut) -> TurnOut:
    """Fill every Say.audio_url from the TTS provider: committed or cached Bulbul audio, else None."""
    tts = request.app.state.providers.tts
    for say in turn.say:
        say.audio_url = await tts.audio_url(say.text, say.lang)
    return turn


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


def _require_test_call(conn: sqlite3.Connection, call_id: int) -> None:
    """/reply and /reply-voice belong to the Phase 1 test call only. A setup call is answered by setup-reply / setup-voice
    and a dose call by dose-reply / dose-voice: these routes must never end or write to them (review WR-04).
    The kind is read on its own, so the check does not depend on which columns the caller's row carries."""
    kind = conn.execute("SELECT kind FROM calls WHERE id = ?", (call_id,)).fetchone()
    if kind is None or kind["kind"] not in (TEST_KIND, emergency.EMERGENCY_KIND):  # Nadi's emergency calls end like the test call
        raise HTTPException(status_code=409, detail=NOT_A_TEST_CALL)


def _resume_turn(conn: sqlite3.Connection, row: sqlite3.Row, ref: ReferenceData) -> TurnOut | None:
    """An open conversation (inbound call, or the welcome check-in after her OK) re-says its last question on a reload."""
    talking = row["kind"] == talk.INBOUND_KIND or (
        row["kind"] == TEST_KIND and row["slot_label"] == "welcome"
        and conn.execute("SELECT 1 FROM call_turns WHERE call_id = ? AND speaker = 'patient' LIMIT 1", (row["id"],)).fetchone()
    )
    if not talking:
        return None
    say, options = talk.current_turn(conn, row, ref)
    return TurnOut(call_id=row["id"], state="active", say=say, expects="reply", quick_replies=[], ended=False, options=options)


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
        # A setup call answers with the step it is on (Phase 2.1), a dose call with its medicine question (Phase 3);
        # the test call keeps its opening turn.
        active_turn = None
        if row and row["state"] == "active" and row["kind"] == DOSE_KIND:
            active_turn = dose_store.current_turn(conn, row, _ref(request))
        elif row and row["state"] == "active" and row["kind"] == emergency.EMERGENCY_KIND:
            active_turn = emergency.call_turn(conn, row)
        elif row and row["state"] == "active" and _resume_turn(conn, row, _ref(request)) is not None:
            active_turn = _resume_turn(conn, row, _ref(request))
        elif row and row["state"] == "active" and row["kind"] == SETUP_KIND:
            try:
                active_turn = setup_turn(request, conn, row)
            except HTTPException:  # its prescription moved on (Start over): the call is over
                request_state = request.app.state
                end_call(conn, row["id"], "abandoned", request_state.clock.now(), ("active",))
                conn.commit()
                request_state.bus.publish("call.ended", {"call_id": row["id"], "outcome": "abandoned"})
                row = None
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
        step = active_turn or opening_turn(row["id"], _ref(request), row["language"])
        call["turn"] = (await _voiced(request, step)).model_dump()
    return {"call": call}


@router.post("/api/calls/{call_id}/answer")
async def answer_call(call_id: int, request: Request) -> TurnOut:
    state = request.app.state
    conn = _open(request)
    try:
        _expire(request, conn)
        row = _call_row(conn, call_id)
        # Built before the call is claimed, so a setup call whose prescription moved on is never left active.
        if row["kind"] == SETUP_KIND:
            turn = setup_turn(request, conn, row)
        elif row["kind"] == DOSE_KIND:
            if row["attempt_no"] == 1:  # a recent symptom may open the call with one follow-up (app/memory.py); the re-call never does
                memory.plan_followup(conn, row, get_patient(conn), state.clock.now(), _ref(request), state.settings.nadi_data_dir)
            turn = dose_store.current_turn(conn, row, _ref(request))
        elif row["kind"] == emergency.EMERGENCY_KIND:
            turn = emergency.call_turn(conn, row)
        else:
            turn = opening_turn(call_id, _ref(request), row["language"])
        now_iso = state.clock.now().isoformat(timespec="microseconds")
        cur = conn.execute(
            "UPDATE calls SET state = 'active', answered_at = ? WHERE id = ? AND state = 'ringing'",
            (now_iso, call_id),
        )
        if cur.rowcount != 1:
            conn.rollback()
            raise HTTPException(status_code=409, detail="call is no longer ringing")
        for position, line in enumerate(turn.say, start=1):  # every spoken line is its own row
            conn.execute(
                "INSERT INTO call_turns (call_id, seq, speaker, phrase_id, text, created_at) VALUES (?, ?, 'nadi', ?, ?, ?)",
                (call_id, position, line.phrase_id, line.text, now_iso),
            )
        conn.commit()
    finally:
        conn.close()
    return await _voiced(request, turn)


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
        _require_test_call(conn, call_id)
        if row["state"] != "active":
            raise HTTPException(status_code=409, detail="call is not active")
        now = state.clock.now()
        now_iso = now.isoformat(timespec="microseconds")
        kind_now = conn.execute("SELECT kind, slot_label FROM calls WHERE id = ?", (call_id,)).fetchone()
        if kind_now is not None and kind_now["kind"] == TEST_KIND and kind_now["slot_label"] == "welcome" and checkins.ENABLED:
            started = _welcome_continue(conn, row, now, now_iso, _ref(request), state.settings.nadi_data_dir)
            if started is not None:  # her OK is recorded and the check-in begins; the call stays open
                conn.commit()
                for event_type, data in started[1]:
                    state.bus.publish(event_type, data)
                return await _voiced(request, started[0])
        # Claim the active -> ended transition first: only the request that wins it may
        # write the closing turns and publish call.ended (a double submit gets 409).
        if not end_call(conn, call_id, "replied", now, ("active",)):
            conn.rollback()
            raise HTTPException(status_code=409, detail="call is not active")
        received = Received(kind="tap", text=body.value, note="Reply received")
        turn = closing_turn(call_id, _ref(request), row["language"], received)
        debug_trace.note(call_id=call_id, call_kind=debug_trace.kind_label(row), step="opening", tap=body.value, decision="ack", source="tap")
        debug_trace.said(turn.say)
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
        if row["slot_label"] == "welcome":
            # Her tap on OK on the welcome call is her agreement to the daily calls (the stamp repo.upsert_patient writes).
            from app.patients import CONSENT_TEXT_VERSION

            conn.execute(
                "UPDATE patients SET consent_calls = 1, consent_recorded_at = ?, consent_text_version = ?, updated_at = ? "
                "WHERE id = 1 AND consent_calls = 0",
                (now_iso, CONSENT_TEXT_VERSION, now_iso),
            )
        conn.commit()
    finally:
        conn.close()
    state.bus.publish("call.ended", {"call_id": call_id, "outcome": "replied"})
    return await _voiced(request, turn)


def _welcome_continue(conn, row, now, now_iso, ref, data_dir):
    """Her OK on the welcome call: record the consent, log the tap, and ask the first check-in question. None when the
    check-in already started (a second OK is then the old closing path's 409)."""
    if conn.execute("SELECT 1 FROM call_turns WHERE call_id = ? AND speaker = 'patient' LIMIT 1", (row["id"],)).fetchone():
        return None
    from app.patients import CONSENT_TEXT_VERSION

    conn.execute(
        "UPDATE patients SET consent_calls = 1, consent_recorded_at = ?, consent_text_version = ?, updated_at = ? "
        "WHERE id = 1 AND consent_calls = 0",
        (now_iso, CONSENT_TEXT_VERSION, now_iso),
    )
    talk.log_turn(conn, row["id"], now_iso, "patient", intent="ack", source="tap", text="OK")
    patient = get_patient(conn)
    out = talk.welcome_step(conn, row, patient, None, "tap", now, ref, data_dir)
    for line in out.say:
        talk.log_turn(conn, row["id"], now_iso, "nadi", phrase_id=line.phrase_id, text=line.text)
    turn = TurnOut(call_id=row["id"], state="ended" if out.ended else "active", say=out.say, expects="none" if out.ended else "reply",
                   quick_replies=[], ended=out.ended, received=Received(kind="tap", text="OK", note="Reply received"))
    return turn, out.events


@router.post("/api/calls/{call_id}/reply-voice")
async def reply_voice(call_id: int, request: Request) -> TurnOut:
    """The patient held the mic. The audio lives in memory only and is never stored.

    The transcript, when there is one, is shown but not stored (call_turns.text stays
    NULL), and a voice reply is never recorded as a specific answer such as OK.
    """
    state = request.app.state
    declared = request.headers.get("content-length")
    if declared is None:
        raise HTTPException(status_code=411, detail="Content-Length is required.")
    try:
        declared_bytes = int(declared)
    except ValueError:
        raise HTTPException(status_code=400, detail="Bad Content-Length.") from None
    if declared_bytes > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Audio is larger than 2 MB.")

    # Check the call before parsing the body so a ringing or ended call never reads audio.
    conn = _open(request)
    try:
        _expire(request, conn)
        row = _call_row(conn, call_id)
        _require_test_call(conn, call_id)  # before the body is read
        if row["state"] != "active":
            raise HTTPException(status_code=409, detail="call is not active")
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

    transcript_text: str | None = None
    try:
        transcript = await state.providers.stt.transcribe(
            audio, file_name=f"rec.{ext}", content_type=mime, language_code=LANG_CODES[language]
        )
        text = (transcript.text if transcript else "").strip()
        transcript_text = text or None  # an empty transcript is never shown as a reply
        debug_trace.trace("call_voice", call_id=call_id, lang=language, transcript=text)  # dev trace only (NADI_DEBUG_TRACE)
    except (SarvamError, ProviderUnavailable) as exc:
        log.warning("voice reply not transcribed status=%s", getattr(exc, "status", type(exc).__name__))
    finally:
        del audio  # in memory only; nothing was ever written

    conn = _open(request)
    try:
        _expire(request, conn)
        row = _call_row(conn, call_id)
        _require_test_call(conn, call_id)
        if row["state"] != "active":
            raise HTTPException(status_code=409, detail="call is not active")
        now = state.clock.now()
        now_iso = now.isoformat(timespec="microseconds")
        ref = _ref(request)
        # One outcome is decided before anything is written (D-04, D-05, SAFE-01, CALL-11): a stop ends the call as
        # 'stopped', a warning sign gets the 108 line first and its own alert, and a reply with both has one 'stopped'
        # outcome with both alerts. Neither the transcript nor the symptom words are stored.
        warned = transcript_text is not None and find_warning(transcript_text, ref) is not None
        stop = transcript_text is not None and wants_stop(transcript_text, ref)
        outcome = "stopped" if stop else "replied"
        # Claim the active -> ended transition first: only the request that wins it may
        # write the closing turns and publish call.ended (a double submit gets 409).
        if not end_call(conn, call_id, outcome, now, ("active",)):
            conn.rollback()
            raise HTTPException(status_code=409, detail="call is not active")
        received = Received(kind="voice", text=transcript_text, note="Voice reply received")
        turn = closing_turn(call_id, ref, language, received)
        events: list[tuple[str, dict]] = []
        patient = get_patient(conn)
        if (warned or stop) and patient is not None:
            redirect = emergency.warning_line(conn, patient, language) if warned else None  # the calm caregiver line, or None
            lead = [redirect or _line(ref, language, "call_warning")] if warned else []
            closing = [_line(ref, language, "setup_refused")] if stop else turn.say
            turn = turn.model_copy(update={"say": [*lead, *closing]})
            if warned:
                if row["kind"] == emergency.EMERGENCY_KIND:  # on Nadi's own check-back call a repeat is not a second card
                    events += raise_warning_once(conn, ref, patient, now)
                else:
                    events += raise_warning(conn, ref, patient, now_iso)
                events += emergency.start(conn, patient, now, call_id=call_id, source="test_call", alert_events=events, quote=transcript_text, quote_lang=language)
            if stop:
                events += stop_all(conn, ref, patient, now_iso)
        intent = "stop" if stop else "warning" if warned else "voice"
        debug_trace.note(call_id=call_id, call_kind=debug_trace.kind_label(row), lang=language,
                         step="opening", heard=transcript_text if transcript_text else "(silence)", decision=intent, source="stt")
        debug_trace.reading(warning=warned, stop=stop, **trace_readings.of(transcript_text, ref))
        debug_trace.said(turn.say)
        conn.execute(
            "INSERT INTO call_turns (call_id, seq, speaker, intent, intent_source, text, created_at) "
            "VALUES (?, 2, 'patient', ?, ?, NULL, ?)",
            (call_id, intent, "stt" if transcript_text else "none", now_iso),
        )
        conn.execute(
            "INSERT INTO call_turns (call_id, seq, speaker, phrase_id, text, created_at) "
            "VALUES (?, 3, 'nadi', ?, ?, ?)",
            (call_id, turn.say[0].phrase_id, " ".join(s.text for s in turn.say), now_iso),
        )
        conn.commit()
    finally:
        conn.close()
    state.bus.publish("call.ended", {"call_id": call_id, "outcome": outcome})
    for event_type, data in events:
        state.bus.publish(event_type, data)
    return await _voiced(request, turn)


def _line(ref: ReferenceData, lang: str, phrase_id: str) -> Say:
    return Say(text=phrase(ref, lang, phrase_id), lang=lang, phrase_id=phrase_id)


@router.post("/api/calls/{call_id}/decline")
async def decline_call(call_id: int, request: Request) -> dict:
    state = request.app.state
    conn = _open(request)
    try:
        _expire(request, conn)
        _call_row(conn, call_id)
        now = state.clock.now()
        changed = end_call(conn, call_id, "declined", now, ("ringing",))
        if not changed:
            conn.rollback()
            raise HTTPException(status_code=409, detail="call is no longer ringing")
        # A declined dose call counts like Not yet: its slot moves on in the same transaction (the tick would do it
        # within 5 s, but the dashboard and the Next slot button should not have to wait for it).
        events = dose_store.settle(conn, now, _ref(request))
        conn.commit()
    finally:
        conn.close()
    state.bus.publish("call.ended", {"call_id": call_id, "outcome": "declined"})
    for event_type, data in events:
        state.bus.publish(event_type, data)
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
