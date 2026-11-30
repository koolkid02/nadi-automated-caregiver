"""The patient asks a question about the saved plan (plan 03.1-03, D-07).

POST /api/app/ask (typed or tapped), POST /api/app/ask-voice (a held mic) and GET /api/app/ask-config. This is the one
place a model may write words a patient hears, so the order is fixed and every step can only narrow what is shown:

1. the saved profile (409 without one);
2. warning words first: the fixed 108 line and a caregiver alert, and nothing else runs (no intent, no model);
3. with no saved plan yet: small talk (app.calls.small_talk) or, for a line of medicine names, kind "medicines" (the
   page then sends the text to /api/chat/typed); otherwise the saved plan, then, with no key, four fixed intents or the fixed line;
4. with a key, sarvam-105b behind the PII scrubber with a plan-only prompt, reasoning off, a token cap, a timeout and a
   rate cap, and only a reply that passes ask_plan.check_answer is shown; anything else is the fixed line.

Nothing a patient asks or hears is stored or logged: the question, the transcript and the answer never reach the
database, the log or an alert (the alert holds the fixed warning template and the patient's name only).
"""

import asyncio
import json
import logging
import sqlite3
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.datastructures import UploadFile

from app.api.calls import _open, _ref
from app.api.dose import _declared_length
from app.api.probe import EXT_BY_MIME, MAX_AUDIO_BYTES, MAX_BODY_BYTES
from app.api.rx import build_ctx
from app.calls import ask_plan, safety, small_talk
from app.calls.dose import DoseItem, find_warning
from app.calls.dose_store import meal_times
from app.calls.plan_view import GroupView
from app.clock import IST
from app.db.repo import get_patient
from app.privacy import Scrubber
from app.providers.base import ProviderUnavailable
from app.providers.sarvam.client import SarvamError
from app.refdata.loader import ReferenceData, phrase
from app.rx.llm_fallback import LLM_TIMEOUT_SECONDS
from app.rx.store import active_medicines
from app.voice import LANG_CODES

log = logging.getLogger("nadi")

router = APIRouter()

ASK_WINDOW_SECONDS = 300
ASK_MAX_MODEL_CALLS = 20
MAX_KEYTERMS = 50
MAX_KEYTERM_CHARS = 64

Events = list[tuple[str, dict[str, Any]]]


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=ask_plan.MAX_QUESTION_CHARS)

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text must not be blank")
        return value


def _aware(stamp: str) -> datetime:
    parsed = datetime.fromisoformat(stamp)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _due_group(conn: sqlite3.Connection) -> GroupView | None:
    """The oldest ring group still waiting for Taken (a dose slot that is calling or waiting), as a view."""
    slot = conn.execute(
        "SELECT meal, phase, ring_at, items_json FROM dose_slots WHERE status IN ('calling', 'waiting') "
        "ORDER BY ring_at, id LIMIT 1"
    ).fetchone()
    if slot is None:
        return None
    items = tuple(DoseItem(**entry) for entry in json.loads(slot["items_json"]))
    return GroupView(_aware(slot["ring_at"]).astimezone(IST), slot["meal"], slot["phase"], items)


def _redact_values(patient: dict[str, Any]) -> list[str]:
    return [str(patient.get(key) or "") for key in ("name", "caregiver_name", "phone", "caregiver_phone")]


def _reply(answer: str, lang: str, kind: str, heard: str | None, voice: str | None) -> dict[str, Any]:
    return {"answer": answer, "lang": lang, "kind": kind, "heard": heard, "voice": voice}


async def _ask_model(
    request: Request, facts: ask_plan.PlanFacts, patient: dict[str, Any], text: str, ref: ReferenceData
) -> str | None:
    """The checked model answer, or None (the caller shows the fixed line). Never logs words."""
    state = request.app.state
    calls: deque[float] = getattr(state, "ask_calls", None) or deque()
    state.ask_calls = calls
    now = time.monotonic()
    while calls and now - calls[0] > ASK_WINDOW_SECONDS:
        calls.popleft()
    if len(calls) >= ASK_MAX_MODEL_CALLS:
        return None
    redact = _redact_values(patient)
    system = ask_plan.system_prompt(facts, ref)
    scrubbed = Scrubber().scrub(system, redact=redact)
    if scrubbed.refused or scrubbed.found:
        log.warning("ask: plan block held personal data")
        return None
    calls.append(now)
    try:
        raw = await asyncio.wait_for(
            state.providers.llm.classify_json(
                system=system,
                text="Question: " + text,
                schema=ask_plan.ANSWER_SCHEMA,
                redact=redact,
                max_tokens=ask_plan.LLM_MAX_TOKENS,
            ),
            LLM_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # timeout, refusal, HTTP error, bad JSON: all mean "not answered"
        log.info("ask: model unavailable: %s", type(exc).__name__)
        return None
    return ask_plan.check_answer(raw, facts, ref)


async def answer_question(
    request: Request, text: str, *, heard: str | None = None, voice: str | None = None
) -> dict[str, Any]:
    """Answer one question (typed, tapped or transcribed). Shared by both routes; see the module docstring for the order."""
    state = request.app.state
    ref = _ref(request)
    conn = _open(request)
    events: Events = []
    try:
        patient = get_patient(conn)
        if patient is None:
            raise HTTPException(status_code=409, detail="Save the patient profile first.")
        lang = patient["language"]
        now = state.clock.now()
        if find_warning(text, ref) is not None:
            events = safety.raise_warning_once(conn, ref, patient, now)
            conn.commit()
            kind, answer = "warning", phrase(ref, lang, "call_warning")
        else:
            rows = active_medicines(conn, 1)
            if not rows:
                # No saved plan yet: this is small talk, or a line of medicine names for the typed flow (the page
                # sends those on to /api/chat/typed). Nothing here ever creates a medicine.
                spoken = small_talk.route_text(text, build_ctx(request, patient))
                if spoken == small_talk.MEDICINES:
                    return _reply("", lang, "medicines", heard, voice)
                return _reply(small_talk.reply(spoken, lang, patient["name"], ref), lang, "talk", heard, voice)
            if small_talk.is_greeting(text):  # a bare "hi" is not a question about the plan: greet back, no model call
                return _reply(small_talk.reply(small_talk.GREETING, lang, patient["name"], ref), lang, "talk", heard, voice)
            facts = ask_plan.build_facts(rows, meal_times(patient), now, _due_group(conn), lang, ref)
            kind, answer = "", ""
    finally:
        conn.close()
    for event_type, data in events:
        state.bus.publish(event_type, data)
    if kind == "warning":
        return _reply(answer, lang, kind, heard, voice)

    fixed = phrase(ref, lang, ask_plan.FIXED_ID)
    if state.providers.llm.live:
        written = await _ask_model(request, facts, patient, text, ref)
        if written is None:
            return _reply(fixed, lang, "fixed", heard, voice)
        return _reply(written, lang, "model", heard, voice)
    found = ask_plan.answer_intent(text, facts, ref)
    if found is None:
        return _reply(fixed, lang, "fixed", heard, voice)
    return _reply(found.text, lang, found.kind, heard, voice)


@router.post("/api/app/ask")
async def ask(body: AskIn, request: Request, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return await answer_question(request, body.text)


def _keyterms(rows: list[dict[str, Any]]) -> list[str]:
    names: list[str] = []
    for row in rows:
        name = str(row["matched_brand"] or row["brand"])[:MAX_KEYTERM_CHARS]
        if name and name not in names:
            names.append(name)
    return names[:MAX_KEYTERMS]


@router.post("/api/app/ask-voice")
async def ask_voice(request: Request, response: Response) -> dict[str, Any]:
    """A held-mic question. The audio lives in memory only; the transcript is returned once as `heard`, never stored."""
    response.headers["Cache-Control"] = "no-store"
    state = request.app.state
    ref = _ref(request)
    if _declared_length(request) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Audio is larger than 2 MB.")
    conn = _open(request)
    try:
        patient = get_patient(conn)
        if patient is None:
            raise HTTPException(status_code=409, detail="Save the patient profile first.")
        lang = patient["language"]
        keyterms = _keyterms(active_medicines(conn, 1))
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
            heard = transcript.text.strip() or None
    except (SarvamError, ProviderUnavailable) as exc:
        log.warning("ask voice not transcribed status=%s", getattr(exc, "status", type(exc).__name__))
    finally:
        del audio  # in memory only; nothing was ever written

    if unavailable:
        return _reply(phrase(ref, lang, "voice_demo"), lang, "voice_demo", None, "demo")
    if heard is None or len(heard) > ask_plan.MAX_QUESTION_CHARS:
        return _reply(phrase(ref, lang, "voice_failed"), lang, "voice_failed", None, "failed")
    return await answer_question(request, heard, heard=heard, voice="ok")


@router.get("/api/app/ask-config")
def ask_config(request: Request, response: Response) -> dict[str, Any]:
    """What the composer draws: plan chips only with a saved plan (`enabled`); the box and mic with any saved profile (`talk`)."""
    response.headers["Cache-Control"] = "no-store"
    ref = _ref(request)
    conn = _open(request)
    try:
        patient = get_patient(conn)
        enabled = patient is not None and bool(active_medicines(conn, 1))
    finally:
        conn.close()
    lang = patient["language"] if patient is not None else "en"

    def label(phrase_id: str) -> str:
        return phrase(ref, lang, phrase_id)

    chips = (
        [
            {"label": label(phrase_id), "text": label(phrase_id)}
            for phrase_id in ("chat_ui_ask_now", "chat_ui_ask_next", "chat_ui_ask_plan")
        ]
        if enabled
        else []
    )
    return {
        "enabled": enabled,
        "talk": patient is not None,  # the composer (text box, mic) is drawn from the first moment with a saved profile
        "type_hint": label("app_type_message"),
        "busy": label("app_busy"),
        "mode": "model" if request.app.state.providers.llm.live else "plan",
        "lang": lang,
        "max_chars": ask_plan.MAX_QUESTION_CHARS,
        "chips": chips,
        "hint": label("chat_ui_ask_hint"),
        "send": label("chat_ui_ask_send"),
        "note_plan": label("chat_ui_ask_note_plan"),
        "note_model": label("chat_ui_ask_note_model"),
    }
