"""The patient's replies on a dose call: taps (plan 03-01) and the held mic (plan 03-02, D-01, D-02, CALL-10).

POST /api/calls/{call_id}/dose-reply mirrors setup-reply: the body is closed, the option must be one the call offers, the
reply quotes the version it answers, and the call is claimed first so only one request can end it. POST
/api/calls/{call_id}/dose-voice is the same for a recording: the transcript is read by app/calls/dose.py dose_meaning (a
whitelist, never a model) and is returned once as `heard`, never stored. Taken is recorded only from the Taken tap or a
plain spoken taken on an active dose call: not from Not yet, silence, an unclear or hedged reply, a decline, a timeout,
a stale version or a second reply.
"""

import json
import logging
import sqlite3
from collections.abc import Callable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.datastructures import UploadFile

from app.api.calls import _call_row, _expire, _open, _ref, _voiced
from app.api.probe import EXT_BY_MIME, MAX_AUDIO_BYTES, MAX_BODY_BYTES
from app.api.rx import MAX_ANSWER_CHARS
from app.calls import dose, dose_store, safety
from app.calls.orchestrator import end_call
from app.calls.turns import Say, TurnOut
from app.db.repo import get_patient
from app.providers.base import ProviderUnavailable
from app.providers.sarvam.client import SarvamError
from app.refdata.loader import ReferenceData, phrase
from app.voice import LANG_CODES

log = logging.getLogger("nadi")

router = APIRouter()

MAX_OPTION_CHARS = 20
MAX_KEYTERMS = 50
MAX_KEYTERM_CHARS = 64
MOVED_ON = "This call has moved on"

Events = list[tuple[str, dict[str, Any]]]


class DoseReplyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    option_id: str = Field(max_length=MAX_OPTION_CHARS)
    expected_version: int


def _active_dose_call(request: Request, conn: sqlite3.Connection, call_id: int) -> sqlite3.Row:
    """The call row, 404 for an unknown call and 409 unless it is an active dose call (any other kind or state)."""
    _expire(request, conn)
    row = _call_row(conn, call_id)
    if row["kind"] != dose.DOSE_KIND or row["state"] != "active":
        raise HTTPException(status_code=409, detail="This is not an active dose call")
    return row


def _write_turns(
    conn: sqlite3.Connection,
    call_id: int,
    patient: tuple[str, str, str | None],
    says: list[Say],
    now_iso: str,
) -> None:
    """The patient's row (intent, source, text) and one Nadi row per line, at the next positions of the call.

    A voice reply passes text None: the transcript is never stored (T-03-10). A concurrent reply to the same turn
    lands on the same position and the unique index refuses it (ux_turn_seq): that is a stale reply, a 409.
    """
    seq = conn.execute("SELECT COALESCE(MAX(seq), 0) AS n FROM call_turns WHERE call_id = ?", (call_id,)).fetchone()["n"]
    try:
        conn.execute(
            "INSERT INTO call_turns (call_id, seq, speaker, intent, intent_source, text, created_at) "
            "VALUES (?, ?, 'patient', ?, ?, ?, ?)",
            (call_id, seq + 1, patient[0], patient[1], patient[2], now_iso),
        )
        for offset, say in enumerate(says, start=2):
            conn.execute(
                "INSERT INTO call_turns (call_id, seq, speaker, phrase_id, text, created_at) VALUES (?, ?, 'nadi', ?, ?, ?)",
                (call_id, seq + offset, say.phrase_id, say.text, now_iso),
            )
    except sqlite3.IntegrityError:
        conn.rollback()
        raise HTTPException(status_code=409, detail=MOVED_ON) from None


def _conclude(
    conn: sqlite3.Connection,
    call_id: int,
    outcome: str,
    patient: tuple[str, str, str | None],
    says: list[Say],
    now: datetime,
    ref: ReferenceData,
    before_settle: Callable[[str], Events] | None = None,
) -> Events:
    """End the call with `outcome` and settle its slot in ONE transaction; the caller publishes after this commits.

    The active -> ended claim comes first so only the request that wins it writes anything. `before_settle` writes the
    safety rows (caregiver alerts, the stop flag) in the same transaction, ahead of settle, which reads the flag.
    """
    now_iso = now.isoformat(timespec="microseconds")
    if not end_call(conn, call_id, outcome, now, ("active",)):
        conn.rollback()
        raise HTTPException(status_code=409, detail="This call is not active")
    _write_turns(conn, call_id, patient, says, now_iso)
    events = before_settle(now_iso) if before_settle else []
    events = [*events, *dose_store.settle(conn, now, ref)]
    conn.commit()
    return events


def _ended_turn(call_id: int, says: list[Say], version: int) -> TurnOut:
    return TurnOut(
        call_id=call_id, state="ended", say=says, expects="none", quick_replies=[], ended=True, options=[], version=version
    )


@router.post("/api/calls/{call_id}/dose-reply")
async def dose_reply(call_id: int, body: DoseReplyIn, request: Request) -> TurnOut:
    state = request.app.state
    ref = _ref(request)
    conn = _open(request)
    try:
        row = _active_dose_call(request, conn, call_id)
        lang = row["language"]
        offered = {option.id: option.label for option in dose.options(lang)}
        if body.option_id not in offered:
            raise HTTPException(status_code=422, detail="reply must be one of: " + ", ".join(offered))
        version = dose_store.patient_turns(conn, call_id)
        if body.expected_version != version:
            raise HTTPException(status_code=409, detail=MOVED_ON)
        closing = dose.closing(body.option_id, row["attempt_no"], lang, ref)
        events = _conclude(
            conn,
            call_id,
            body.option_id,
            (body.option_id, "tap", offered[body.option_id]),
            closing,
            state.clock.now(),
            ref,
        )
    finally:
        conn.close()
    state.bus.publish("call.ended", {"call_id": call_id, "outcome": body.option_id})
    for event_type, data in events:
        state.bus.publish(event_type, data)
    return await _voiced(request, _ended_turn(call_id, closing, version + 1))


# -- the held mic (plan 03-02) ----------------------------------------------------------------------------------


def _declared_length(request: Request) -> int:
    declared = request.headers.get("content-length")
    if declared is None:
        raise HTTPException(status_code=411, detail="Content-Length is required.")
    try:
        return int(declared)
    except ValueError:
        raise HTTPException(status_code=400, detail="Bad Content-Length.") from None


def _keyterms(conn: sqlite3.Connection, slot_id: int) -> list[str]:
    """The slot's medicine names, distinct, for Saaras keyterms (D-P7): at most 50, each cut to 64 characters."""
    slot = conn.execute("SELECT items_json FROM dose_slots WHERE id = ?", (slot_id,)).fetchone()
    names: list[str] = []
    for entry in json.loads(slot["items_json"]):
        name = str(entry["name"])[:MAX_KEYTERM_CHARS]
        if name and name not in names:
            names.append(name)
    return names[:MAX_KEYTERMS]


def _unclear_run(conn: sqlite3.Connection, call_id: int) -> int:
    """The trailing run of this call's patient rows whose intent is 'unclear' (newest first)."""
    run = 0
    for row in conn.execute(
        "SELECT intent FROM call_turns WHERE call_id = ? AND speaker = 'patient' ORDER BY seq DESC", (call_id,)
    ):
        if row["intent"] != "unclear":
            break
        run += 1
    return run


async def _voice_note(request: Request, call_id: int, phrase_id: str) -> dict[str, Any]:
    """The medicine question as it stands with one voice line in front (no key, or nothing could be heard); nothing is saved."""
    ref = _ref(request)
    conn = _open(request)
    try:
        row = _call_row(conn, call_id)
        turn = dose_store.current_turn(conn, row, ref)
    finally:
        conn.close()
    lang = row["language"]
    line = Say(text=phrase(ref, lang, phrase_id), lang=lang, phrase_id=phrase_id)
    turn = await _voiced(request, turn.model_copy(update={"say": [line]}))
    return {**turn.model_dump(), "heard": None, "voice": "demo" if phrase_id == "voice_demo" else "failed"}


@router.post("/api/calls/{call_id}/dose-voice", response_model=None)
async def dose_voice(call_id: int, request: Request) -> dict[str, Any]:
    """The patient held the mic on a dose call. The audio lives in memory only; the transcript is returned once as
    `heard` and is never written anywhere (T-03-10). With no key Nadi says plainly that voice is not available and
    nothing changes; the taps always work. The guards and their order are those of setup-voice (T-03-12)."""
    state = request.app.state
    ref = _ref(request)
    if _declared_length(request) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Audio is larger than 2 MB.")

    # The call is checked before the body is parsed, so a ringing or ended call never reads audio.
    conn = _open(request)
    try:
        row = _active_dose_call(request, conn, call_id)
        lang = row["language"]
        keyterms = _keyterms(conn, row["group_id"])
        conn.commit()  # an expired ring is saved
    finally:
        conn.close()

    form = await request.form(max_files=1, max_fields=10)
    try:
        upload = form.get("audio")
        if not isinstance(upload, UploadFile):
            raise HTTPException(status_code=422, detail="Send the recording as multipart field 'audio'.")
        try:
            expected_version = int(str(form.get("expected_version", "")))
        except ValueError:
            raise HTTPException(status_code=422, detail="expected_version is required") from None
        audio = await upload.read(MAX_AUDIO_BYTES + 1)
        if len(audio) > MAX_AUDIO_BYTES:
            raise HTTPException(status_code=413, detail="Audio is larger than 2 MB.")
        mime = (upload.content_type or "").split(";", 1)[0].strip().lower()
        ext = EXT_BY_MIME.get(mime)
        if ext is None:
            raise HTTPException(status_code=415, detail=f"Unsupported audio type {mime or '(none)'}.")
    finally:
        await form.close()

    conn = _open(request)
    try:
        stale = dose_store.patient_turns(conn, call_id) != expected_version
    finally:
        conn.close()
    if stale:  # a stale turn is refused before the audio is sent anywhere
        del audio
        raise HTTPException(status_code=409, detail=MOVED_ON)

    heard: str | None = None
    unavailable = False
    try:
        transcript = await state.providers.stt.transcribe(
            audio,
            file_name=f"rec.{ext}",
            content_type=mime,
            language_code=LANG_CODES[lang],
            keyterms=keyterms or None,
        )
        if transcript is None:
            unavailable = True  # no speech-to-text without a key: say so, never invent a transcript
        else:
            heard = transcript.text.strip() or None  # an empty transcript counts as nothing heard
    except (SarvamError, ProviderUnavailable) as exc:
        log.warning("dose voice not transcribed status=%s", getattr(exc, "status", type(exc).__name__))
    finally:
        del audio  # in memory only; nothing was ever written

    if unavailable or heard is None or len(heard) > MAX_ANSWER_CHARS:
        return await _voice_note(request, call_id, "voice_demo" if unavailable else "voice_failed")

    # Safety first (D-04, D-05): a warning word, then a stop phrase, then the meaning of the reply. The single outcome is
    # decided before anything is written. A stop wins for the call (it must end every call) and the warning is never
    # dropped: its 108 line is said first and its alert is written in the same transaction.
    warning = dose.find_warning(heard, ref) is not None
    stop = dose.wants_stop(heard, ref)
    meaning = "stopped" if stop else "warning" if warning else dose.dose_meaning(heard, ref)
    conn = _open(request)
    try:
        _active_dose_call(request, conn, call_id)  # the call may have ended while it was transcribed
        version = dose_store.patient_turns(conn, call_id)
        if version != expected_version:
            raise HTTPException(status_code=409, detail=MOVED_ON)
        now = state.clock.now()
        events: Events = []
        if meaning == "unclear":
            says = dose.ask_again(_unclear_run(conn, call_id) + 1, lang, ref)
            _write_turns(conn, call_id, ("unclear", "stt", None), says, now.isoformat(timespec="microseconds"))
            conn.commit()
            turn = TurnOut(
                call_id=call_id,
                state="active",
                say=says,
                expects="reply",
                quick_replies=[],
                ended=False,
                options=dose.options(lang),
                version=version + 1,
            )
        elif meaning in ("stopped", "warning"):
            patient = get_patient(conn) or {"name": "", "language": lang}
            says = dose.safety_lines(warning, stop, lang, ref)

            def write_safety(now_iso: str) -> Events:
                written: Events = []
                if warning:
                    written += safety.raise_warning(conn, ref, patient, now_iso)
                if stop:
                    written += safety.stop_all(conn, ref, patient, now_iso)
                return written

            events = _conclude(conn, call_id, meaning, ("stop" if stop else "warning", "stt", None), says, now, ref, write_safety)
            turn = _ended_turn(call_id, says, version + 1)
        else:
            says = dose.closing(meaning, row["attempt_no"], lang, ref)
            events = _conclude(conn, call_id, meaning, (meaning, "stt", None), says, now, ref)
            turn = _ended_turn(call_id, says, version + 1)
    finally:
        conn.close()
    if turn.ended:
        state.bus.publish("call.ended", {"call_id": call_id, "outcome": meaning})
    for event_type, data in events:
        state.bus.publish(event_type, data)
    turn = await _voiced(request, turn)
    return {**turn.model_dump(), "heard": heard, "voice": "ok"}
