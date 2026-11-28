"""Answer by voice, and switch the read-back language (plan 02-09, VOICE-02, VOICE-03, CONF-01, CONF-02).

`POST /api/rx/{id}/answer-voice` takes the recording the caregiver held the mic for. Saaras turns it into text
(biased by this prescription's brand names) and the text goes through understand_and_apply, the same path as a typed
answer, so voice adds no understanding logic of its own. The audio lives in memory only and is dropped in a `finally`;
the transcript is returned once as `heard` and is never written anywhere (threat T-02-20). With no key Nadi says plainly
that voice is not available and nothing changes (T-02-21): a transcript is never invented.

`POST /api/rx/{id}/language` switches Nadi's spoken lines between English and Hindi for this prescription only. The
patient's profile language is untouched and the screen stays English (01-CONTEXT D-03).
"""

import logging
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from starlette.datastructures import UploadFile

from app.api.probe import EXT_BY_MIME, MAX_AUDIO_BYTES, MAX_BODY_BYTES
from app.api.rx import (
    MAX_ANSWER_CHARS,
    STALE_MESSAGE,
    _check,
    _open,
    _patient,
    _row,
    build_ctx,
    respond,
    understand_and_apply,
)
from app.providers.base import ProviderUnavailable
from app.providers.sarvam.client import SarvamError
from app.providers.sarvam.stt import MAX_KEYTERM_CHARS, MAX_KEYTERMS
from app.rx import store
from app.rx.machine import Ctx, InvalidInput, next_turn, relocalise
from app.rx.model import RxTurn, Session
from app.rx.readback import line
from app.voice import LANG_CODES

log = logging.getLogger("nadi")

router = APIRouter()

NOT_CONFIRMING = "This prescription is not being confirmed"


def keyterms_for(session: Session, ctx: Ctx) -> list[str]:
    """This prescription's brand names, to bias Saaras (CLAUDE.md: at most 50 terms of at most 64 characters).

    For every medicine still on the list: the drugs.csv brand of the resolved row ("Dolo 650"), the family label
    ("Dolo", so "Dolo 500" is heard too) and the brand as it was read from the photo. Nothing else (no patient data).
    """
    terms: list[str] = []
    seen: set[str] = set()

    def add(value: object) -> None:
        text = " ".join(str(value).split()) if isinstance(value, str) else ""
        if text and len(text) <= MAX_KEYTERM_CHARS and text.casefold() not in seen:
            seen.add(text.casefold())
            terms.append(text)

    for med in session.medicines:
        if med.status == "removed":
            continue
        add(med.matched_brand)
        if med.matched_family is not None and med.matched_family in ctx.matcher.keys:
            add(ctx.matcher.label(med.matched_family))
        add(med.fields["brand"].value)
    return terms[:MAX_KEYTERMS]


def _declared_length(request: Request) -> int:
    declared = request.headers.get("content-length")
    if declared is None:
        raise HTTPException(status_code=411, detail="Content-Length is required.")
    try:
        return int(declared)
    except ValueError:
        raise HTTPException(status_code=400, detail="Bad Content-Length.") from None


async def _unchanged_turn(request: Request, rx_id: str, phrase_id: str) -> dict:
    """The question as it stands, with one voice line in front: voice was not available or not understood."""
    conn = _open(request)
    try:
        session = store.load_session(conn, rx_id)
        if session is None:
            raise HTTPException(status_code=409, detail=NOT_CONFIRMING)
        ctx = build_ctx(request, _patient(conn))
    finally:
        conn.close()
    turn = next_turn(session, ctx)
    turn = turn.model_copy(update={"say": [line(phrase_id, session.lang, ctx)]})
    out = await respond(request, rx_id, session, turn, ctx)
    return {**out.model_dump(), "heard": None, "voice": "demo" if phrase_id == "voice_demo" else "failed"}


@router.post("/api/rx/{rx_id}/answer-voice", response_model=None)
async def answer_voice(rx_id: str, request: Request) -> dict:
    """The caregiver held the mic. The audio is never stored and the transcript is returned once, never saved."""
    rx_id = _check(rx_id)
    state = request.app.state
    if _declared_length(request) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Audio is larger than 2 MB.")

    # Check the prescription before parsing the body, so a saved or abandoned one never reads audio.
    conn = _open(request)
    try:
        row = _row(conn, rx_id)
        if row["status"] != "confirming":
            raise HTTPException(status_code=409, detail=NOT_CONFIRMING)
        session = store.load_session(conn, rx_id)
        if session is None:
            raise HTTPException(status_code=409, detail=STALE_MESSAGE)
        ctx = build_ctx(request, _patient(conn))
        language = session.lang
        keyterms = keyterms_for(session, ctx)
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

    heard: str | None = None
    unavailable = False
    try:
        transcript = await state.providers.stt.transcribe(
            audio,
            file_name=f"rec.{ext}",
            content_type=mime,
            language_code=LANG_CODES[language],
            keyterms=keyterms or None,
        )
        if transcript is None:
            unavailable = True  # no speech-to-text without a key: say so, never invent a transcript
        else:
            heard = transcript.text.strip() or None  # an empty transcript counts as nothing heard
    except (SarvamError, ProviderUnavailable) as exc:
        log.warning("voice answer not transcribed status=%s", getattr(exc, "status", type(exc).__name__))
    finally:
        del audio  # in memory only; nothing was ever written

    if heard is None or len(heard) > MAX_ANSWER_CHARS:
        # Not transcribed (or not something a medicine answer can be): nothing is acted on.
        return await _unchanged_turn(request, rx_id, "voice_demo" if unavailable else "voice_failed")
    turn = await understand_and_apply(request, rx_id, heard, "voice", expected_version)
    return {**turn.model_dump(), "heard": heard, "voice": "ok"}


class LanguageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lang: Literal["en", "hi"]
    expected_version: int


@router.post("/api/rx/{rx_id}/language")
async def set_language(rx_id: str, body: LanguageIn, request: Request) -> RxTurn:
    """Switch Nadi's spoken lines for this prescription and say the current question again in that language."""
    rx_id = _check(rx_id)
    conn = _open(request)
    try:
        row = _row(conn, rx_id)
        if row["status"] != "confirming":
            raise HTTPException(status_code=409, detail=NOT_CONFIRMING)
        session = store.load_session(conn, rx_id)
        if session is None or session.version != body.expected_version:
            raise HTTPException(status_code=409, detail=STALE_MESSAGE)
        ctx = build_ctx(request, _patient(conn))
        try:
            new, turn = relocalise(session, body.lang, ctx)
        except InvalidInput as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if not store.save_session(conn, rx_id, new, body.expected_version, ctx.now.isoformat()):
            raise HTTPException(status_code=409, detail=STALE_MESSAGE)
        turn = turn.model_copy(update={"version": body.expected_version + 1})
    finally:
        conn.close()
    return await respond(request, rx_id, new, turn, ctx)
