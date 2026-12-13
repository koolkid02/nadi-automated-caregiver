"""The patient asks a question (plan 03.1-03, D-07; the router of docs/ASK_NADI.md).

POST /api/app/ask (typed or tapped), POST /api/app/ask-voice (a held mic) and GET /api/app/ask-config. The order is fixed
and every step can only narrow what is shown:

1. the saved profile (409 without one);
2. warning words and urgent symptom phrases first: the fixed 108 line and a caregiver alert, and nothing else runs;
3. with no saved plan: a line of medicine names (kind "medicines"; the page sends it to /api/chat/typed), a question the
   deterministic router answers (app/ask: family messages, food notes, small talk, feelings), or the fixed help line;
4. with a saved plan: the four original fixed intents (no key), then the deterministic router (app/ask/router.py): the
   patient's own records, the sourced food/medicine rules, fixed lines, or the family relay;
5. only with a key and only for a question the router does not know: sarvam-105b behind the PII scrubber with a plan-only
   prompt, and only a reply that passes ask_plan.check_answer is shown;
6. anything else: "I'm not sure about that. I've asked your family." and the question goes to the family (family_questions
   and an info alert, once per day per identical question; nothing is written without the caregiver-view consent).

What a patient asks or hears is never logged. It is stored only when Nadi passes the question to the family (step 6, or an
explicit "tell my daughter ..."), with phone and ID numbers removed; an answer is never stored.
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

from app import debug_trace, emergency, trace_readings
from app.api.calls import _open, _ref
from app.api.dose import _declared_length
from app.api.probe import EXT_BY_MIME, MAX_AUDIO_BYTES, MAX_BODY_BYTES
from app.api.rx import build_ctx
from app.ask import answers as ask_answers
from app.ask import router as ask_router
from app.ask import scope as ask_scope
from app.calls import ask_plan, safety, small_talk
from app.calls.dose import DoseItem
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


def _reply(
    answer: str, lang: str, kind: str, heard: str | None, voice: str | None, intent: str | None = None, source: str | None = None
) -> dict[str, Any]:
    debug_trace.note(call_id=None, call_kind="ask_page", lang=lang, decision=f"{kind}:{intent}" if intent else kind, source=source)
    debug_trace.said([answer])
    return {"answer": answer, "lang": lang, "kind": kind, "heard": heard, "voice": voice, "intent": intent, "source": source}


def _from(reply: "ask_answers.Reply", lang: str, heard: str | None, voice: str | None) -> dict[str, Any]:
    return _reply(reply.text, lang, reply.kind, heard, voice, reply.intent, reply.source)


# Questions that need a saved plan: with none, the no-plan flow below answers them.
_PLAN_PARENTS = ("her_day", "her_medicines")
_LEGACY_INTENT = {
    "which_now": "her_day.which_now", "next_call": "her_day.next", "repeat_plan": "her_day.plan", "what_for": "her_medicines.what_for"
}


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
    if debug_trace.enabled():
        debug_trace.note(heard=text, tap=None, step="ask")
        debug_trace.reading(**trace_readings.of(text, ref), llm_live=state.providers.llm.live)
    conn = _open(request)
    events: Events = []
    made: ask_answers.Reply | None = None
    try:
        patient = get_patient(conn)
        if patient is None:
            raise HTTPException(status_code=409, detail="Save the patient profile first.")
        lang = patient["language"]
        now = state.clock.now()
        live = state.providers.llm.live
        if ask_router.is_urgent(text, ref):
            events = safety.raise_warning_once(conn, ref, patient, now)
            events += emergency.start(conn, patient, now, call_id=None, source="ask", alert_events=events, quote=text, quote_lang=lang)
            conn.commit()
            lead = emergency.warning_line(conn, patient, lang)  # "I'm alerting {caregiver} right now ... call 108", or the plain 108 line
            kind, answer = "warning", lead.text if lead is not None else phrase(ref, lang, "call_warning")
        elif (kind_out := ask_scope.classify(text)) is not None and not ask_router.skips_scope(ask_router.route(text, ref)):
            made = ask_answers.scope_reply(
                conn, patient, text, kind_out, now=now, ref=ref, unclear=getattr(state, "ask_unclear", 0)
            )
            conn.commit()
            kind, answer = "", ""
        else:
            rows = active_medicines(conn, 1)
            if not rows:
                # No saved plan yet: a line of medicine names for the typed flow (the page sends those on to
                # /api/chat/typed), a question the router knows (family, food notes, small talk), or the fixed help line.
                # Nothing here ever creates a medicine.
                spoken = small_talk.route_text(text, build_ctx(request, patient))
                if spoken == small_talk.MEDICINES:
                    return _reply("", lang, "medicines", heard, voice)
                routed = ask_router.route(text, ref)
                if routed.intent not in (ask_router.UNKNOWN, ask_router.GREETING) and routed.parent not in _PLAN_PARENTS:
                    made = ask_answers.answer(conn, patient, text, routed, rows=[], now=now, ref=ref, unclear=getattr(state, "ask_unclear", 0))
                if made is None:
                    greeted = routed.intent == ask_router.GREETING
                    return _reply(
                        small_talk.reply(spoken, lang, patient["name"], ref), lang, "talk", heard, voice,
                        ask_router.GREETING if greeted else None, "phrase" if greeted else None,
                    )
                conn.commit()
            else:
                if small_talk.is_greeting(text):  # a bare "hi" is not a question about the plan: greet back, no model call
                    return _reply(small_talk.reply(small_talk.GREETING, lang, patient["name"], ref), lang, "talk", heard, voice, ask_router.GREETING, "phrase")
                facts = ask_plan.build_facts(rows, meal_times(patient), now, _due_group(conn), lang, ref)
                if not live:  # the four original fixed intents first: they match the whole question
                    found = ask_plan.answer_intent(text, facts, ref)
                    if found is not None:
                        return _reply(found.text, lang, found.kind, heard, voice, _LEGACY_INTENT.get(ask_plan.detect(text, facts, ref)), "record")
                routed = ask_router.route(text, ref)
                if not (live and routed.intent == ask_router.UNKNOWN):
                    made = ask_answers.answer(conn, patient, text, routed, rows=rows, now=now, ref=ref, due=_due_group(conn),
                                               unclear=getattr(state, "ask_unclear", 0))
                    if made is not None:
                        conn.commit()
            kind, answer = "", ""
    finally:
        conn.close()
    for event_type, data in events:
        state.bus.publish(event_type, data)
    if kind == "warning":
        return _reply(answer, lang, kind, heard, voice, "urgent", "phrase")
    if made is not None:
        state.ask_unclear = (getattr(state, "ask_unclear", 0) + 1) if made.unsure else 0
        for event_type, data in made.events:
            state.bus.publish(event_type, data)
        return _from(made, lang, heard, voice)

    # Only here: a live model and a question the router did not know. The model never writes freely: its reply is shown
    # only after ask_plan.check_answer; otherwise the question goes to the family like any unknown question.
    written = await _ask_model(request, facts, patient, text, ref) if state.providers.llm.live else None
    debug_trace.reading(llm_answer_used=written is not None)
    if written is not None:
        return _reply(written, lang, "model", heard, voice, "model", "model")
    return _from(_relay_unknown(request, text), lang, heard, voice)


def _relay_unknown(request: Request, text: str) -> "ask_answers.Reply":
    """Not understood. About health: the honest "I'm not sure" line, with the question passed to the family (deduped per day).
    Not about health: a gentle ask-again line (a kind closer on the third in a row), nobody alerted."""
    state = request.app.state
    conn = _open(request)
    try:
        patient = get_patient(conn)
        made = ask_answers.answer(
            conn, patient, text, ask_router.Route(ask_router.UNKNOWN, "none"), rows=[], now=state.clock.now(), ref=_ref(request),
            unclear=getattr(state, "ask_unclear", 0),
        )
        state.ask_unclear = (getattr(state, "ask_unclear", 0) + 1) if made is not None and made.unsure else 0
        conn.commit()
    finally:
        conn.close()
    assert made is not None
    for event_type, data in made.events:
        state.bus.publish(event_type, data)
    return made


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
