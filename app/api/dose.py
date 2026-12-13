"""The patient's replies on a dose call: taps (plan 03-01) and the held mic (plan 03-02, D-01, D-02, CALL-10).

POST /api/calls/{call_id}/dose-reply mirrors setup-reply: the body is closed, the option must be one the call offers, the
reply quotes the version it answers, and the call is claimed first so only one request can end it. POST
/api/calls/{call_id}/dose-voice is the same for a recording: the transcript is read by app/calls/dose.py dose_meaning (a
whitelist, never a model) and is returned once as `heard`, never stored. Taken is recorded only from the Taken tap or a
confident spoken taken (a positive signal and no hard veto) on an active dose call: not from Not yet, silence, an unclear
reply, a decline, a timeout, a stale version or a second reply. A taken reply that also holds a warning word records the dose
and raises the alert (both apply).
"""

import asyncio
import json
import logging
import sqlite3
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from time import perf_counter
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.datastructures import UploadFile

from app.api.calls import _call_row, _expire, _open, _ref, _voiced
from app.api.probe import EXT_BY_MIME, MAX_AUDIO_BYTES, MAX_BODY_BYTES
from app.api.rx import MAX_ANSWER_CHARS
from app import emergency, memory
from app.calls import checkins, compose, dose, dose_store, safety, talk
from app.calls import events as call_events
from app.calls.orchestrator import end_call
from app.calls.turns import Say, TurnOut
from app.db.repo import get_patient
from app.providers.base import ProviderUnavailable
from app.providers.sarvam.client import SarvamError
from app.refdata.loader import ReferenceData, phrase
from app.rx.llm_fallback import LLM_TIMEOUT_SECONDS
from app import debug_trace, trace_readings
from app.ask import scope
from app.stt_answer import transcribe_answer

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
    debug_trace.note(call_id=call_id, call_kind="dose", decision=patient[0], source=patient[1], tap=patient[2])  # dev trace only
    debug_trace.said(says)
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


def _apply_intent(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    script: dose.Script,
    conv: dose.Conv,
    version: int,
    intent: str,
    source: str,
    text: str | None,
    now: datetime,
    ref: ReferenceData,
    heard: str | None = None,
    ack_ids: list[str] | None = None,
) -> tuple[TurnOut, Events, str | None]:
    """The one step shared by dose-reply and dose-voice (D-P5): advance the conversation by what the patient meant.

    Writes the patient's row (the meaning, how it was heard, the tap label or NULL) and Nadi's rows; when the step ends
    the call it claims the call and settles the slot in the same transaction. One commit; the caller publishes afterwards.
    Returns the turn to send back, the events, and the call outcome (None while the call goes on).
    """
    call_id = row["id"]
    lang = row["language"]
    person = get_patient(conn) or {"id": 1, "name": "", "language": lang}
    out = talk.Out()
    sent = True
    if intent == "esc_hospital":  # Nadi never calls a hospital: the 108 line, the caregiver alert and the emergency redirect
        says = dose.safety_lines(True, False, lang, ref, emergency.warning_line(conn, person, lang))

        def write_hospital(now_iso: str) -> Events:
            written: Events = []
            written += safety.raise_warning_once(conn, ref, person, now)
            written += emergency.start(conn, person, now, call_id=call_id, source="dose_call", alert_events=written)
            return written

        events = _conclude(conn, call_id, "warning", (intent, source, text), says, now, ref, write_hospital)
        return _ended_turn(call_id, says, version + 1), events, "warning"
    if conv.step == "followup":  # the memory follow-up: its answer is kept as a meaning, and the mood words are not acknowledged twice
        ack_ids = []
        memory.set_answer(conn, call_id, {"fu_better": "better", "fu_same": "same", "symptom": "symptom"}.get(intent, "unclear"))
    if intent in ("symptom", "symptom_not_yet") and heard:
        sent = talk.report_symptom(conn, person, call_id, lang, heard, now, ref, None, out, record=False)
    elif intent == "fu_same":  # still the same or worse: the existing symptom flow (a note to the caregiver unless one is already open today)
        sent = talk.report_symptom(conn, person, call_id, lang, heard or "", now, ref, None, out, record=False,
                                   labels=[(script.followup[1] if len(script.followup) > 1 else "") or "unwell"])
    elif intent == "esc_doctor":
        sent = talk._doctor_alert(conn, person, row, now, out)
    if intent == "taken" and conv.step == "meds" and not script.checkin:
        planned = checkins.plan(conn, row, person, now, heard, ref)  # a proactive question rides on this call (checkins.py)
        if planned:
            script = replace(script, checkin=planned)
    if conv.step in dose.CHECKIN_STEPS:
        kind = conv.step.removeprefix("checkin_")
        if not ack_ids:
            ack_ids = checkins.ack_for_answer(conn, kind, intent, ref, lang, call_id + version)
        if source == "tap" or not checkins.topic_in(heard, kind, ref):
            checkins.record_answer(conn, person, call_id, kind, intent, now, lang)  # words that name the topic are recorded by process_transcript
    soft = call_id + version if ack_ids and intent == "unclear" else None  # a mood reply: ask again gently, not as a failure
    adv = dose.advance(conv, intent, script, ref, soft)
    feeling = [dose._say(ref, lang, phrase_id) for phrase_id in (ack_ids or [])]
    spoken_intent = (bool(heard) and intent not in ("symptom", "symptom_not_yet", "repeat") and not intent.startswith(("which_one", "esc_"))
                     and conv.step != "followup")
    if spoken_intent and not compose.symptomatic(heard):
        # One utterance, several meanings: dose, order, answer, feeling, then the next question (calls/compose.py).
        ended = adv.outcome is not None and conv.step not in dose.CHECKIN_STEPS  # "checkin_end" is a goodbye, not the dose outcome
        split = 1 if adv.dose_outcome is not None else 0
        composed = compose.compose(
            conn, person, heard, ref=ref, lang=lang, now=now, feeling=feeling,
            dose_lines=list(adv.say) if ended else list(adv.say[:split]), question=[] if ended else list(adv.say[split:]),
            dose_read=intent if intent in ("taken", "not_yet") else None,
        )
        says = composed.says
        out.events += composed.events
    else:
        says = [*feeling, *adv.say]
    if not sent and says:  # the family cannot see alerts: never say "I am letting your caregiver know"
        says[0] = talk._ask_line(lang, "told_family_no_family")
    elif out.already and says and intent in ("symptom", "fu_same", "symptom_not_yet"):  # the same note is already open today: say so honestly
        says[0] = memory.already_told_say(ref, lang, out.already)
    if adv.outcome is not None:
        says = _with_memory_close(conn, call_id, person, now, ref, lang, script, adv.outcome, says)
    patient = (intent, source, text)
    now_iso = now.isoformat(timespec="microseconds")
    if adv.outcome is not None:
        events = [*out.events, *_conclude(conn, call_id, adv.outcome, patient, says, now, ref)]
        return _ended_turn(call_id, says, version + 1), events, adv.outcome
    _write_turns(conn, call_id, patient, says, now_iso)
    events = list(out.events)
    if adv.dose_outcome is not None:  # the dose is settled now; the call stays open for the check-in question
        conn.execute("UPDATE calls SET outcome = ? WHERE id = ? AND state = 'active'", (adv.dose_outcome, call_id))
        events += dose_store.settle(conn, now, ref)
    conn.commit()
    turn = TurnOut(
        call_id=call_id,
        state="active",
        say=says,
        expects="reply",
        quick_replies=[],
        ended=False,
        options=dose.step_options(adv.conv.step, row["language"]),
        version=version + 1,
    )
    return turn, events, None


def _with_memory_close(conn: sqlite3.Connection, call_id: int, person: dict[str, Any], now: datetime, ref: ReferenceData, lang: str,
                       script: dose.Script, outcome: str, says: list[Say]) -> list[Say]:
    """A call that ends after a symptom was reported (and the caregiver really has the note) closes with the fixed memory line
    ("I have told your caregiver about your headache. Take care.") instead of a bare goodbye. Never claims it without the alert row."""
    if outcome not in ("taken", "not_yet", "not_eaten") or any((s.phrase_id or "").startswith("mem_close") for s in says):
        return says
    facts = memory.call_facts(conn, call_id, person, now)
    debug_trace.reading(memory_call=facts.__dict__)
    if outcome == "not_yet" and script.attempt != 1:  # the final goodbye ("please take them when you can. Goodbye.") becomes the memory line
        closing = memory.closing_say(ref, lang, facts, dose=True)
        if closing is not None and any(s.phrase_id == "dose_not_yet_final" for s in says):
            return [closing if s.phrase_id == "dose_not_yet_final" else s for s in says]
    closing = memory.closing_say(ref, lang, facts)
    return [*says, closing] if closing is not None else says


@router.post("/api/calls/{call_id}/dose-reply")
async def dose_reply(call_id: int, body: DoseReplyIn, request: Request) -> TurnOut:
    state = request.app.state
    ref = _ref(request)
    conn = _open(request)
    try:
        row = _active_dose_call(request, conn, call_id)
        lang = row["language"]
        script, conv = dose_store.conversation(conn, row, ref)
        offered = {option.id: option.label for option in dose.step_options(conv.step, lang)}
        silent = body.option_id == dose.NO_SPEECH  # accepted at every question, never shown as a tap, never Taken (D-P7)
        if body.option_id not in offered and not silent:
            raise HTTPException(status_code=422, detail="reply must be one of: " + ", ".join(offered))
        version = dose_store.patient_turns(conn, call_id)
        if body.expected_version != version:
            raise HTTPException(status_code=409, detail=MOVED_ON)
        turn, events, outcome = _apply_intent(
            conn,
            row,
            script,
            conv,
            version,
            body.option_id,
            "silence" if silent else "tap",
            None if silent else offered[body.option_id],
            state.clock.now(),
            ref,
        )
    finally:
        conn.close()
    if outcome is not None:
        state.bus.publish("call.ended", {"call_id": call_id, "outcome": outcome})
    for event_type, data in events:
        state.bus.publish(event_type, data)
    return await _voiced(request, turn)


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


def _heard_intent(heard: str | None, conv: dose.Conv, script: dose.Script, ref: ReferenceData) -> str:
    """What a spoken reply meant at the current question, after the warning and stop checks. Deterministic only.

    The order is repeat, then which one, then the step's own meaning (D-P5). An empty transcript (heard None) is silence.
    """
    if heard is None:
        return dose.NO_SPEECH
    if conv.step == "escalate":  # after a symptom: doctor / hospital / no, or something else (back to the question)
        choice = talk._escalation(heard)
        return f"esc_{choice}" if choice else "esc_other"
    if dose.wants_repeat(heard, ref):
        return "repeat"
    if conv.step == "followup":  # "how is your headache now?": better, same or worse, or not an answer (the call moves on)
        return {"better": "fu_better", "same": "fu_same"}.get(checkins.followup_meaning(heard, ref), "unclear")
    which = None if conv.step in dose.CHECKIN_STEPS else dose.which_one(heard, list(script.items), ref)
    if which is not None:
        return f"which_one:{which}"
    if conv.step in dose.CHECKIN_STEPS:
        meant = checkins.meaning(heard, conv.step.removeprefix("checkin_"), ref)
        return "skip" if meant == "unclear" else meant
    if conv.step == "meds":
        return dose.dose_meaning(heard, ref)
    return dose.meal_meaning(heard, ref)


async def _understand(
    request: Request, step: str, script: dose.Script, heard: str, patient: dict[str, Any], ref: ReferenceData
) -> str | None:
    """sarvam-105b picks ONE meaning from a closed list for a reply the words could not read (D-P7), or None.

    The route has already ruled out warning words, stops, repeat and which one, so the model is only asked about the
    meal and medicine questions. providers.llm is the ScrubbedLLM: the patient's and caregiver's names and phone numbers
    are redacted and a text with digits left is refused. Any problem (timeout, refusal, HTTP error, bad JSON) means "not
    understood", and nothing logs the words or the answer. A "taken" from the model comes back as taken_check.
    """
    try:
        raw = await asyncio.wait_for(
            request.app.state.providers.llm.classify_json(
                system=dose.UNDERSTAND_SYSTEM,
                text=f"Question: {dose.understand_question(step, script, ref)}. Reply: {heard}",
                schema=dose.understand_schema(step),
                redact=[patient.get(key) or "" for key in ("name", "caregiver_name", "phone", "caregiver_phone")],
            ),
            LLM_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # timeout, refused, HTTP error, non-JSON: all mean "not understood"
        log.info("dose understanding unavailable: %s", type(exc).__name__)
        return None
    return dose.from_model(step, raw)


def _record_events(request: Request, call_id: int, heard: str | None, lang: str, ref: ReferenceData, reading: str | None = None) -> Events:
    """call_events, activity_events and their alerts for what was just said. Never lets a failure touch the call."""
    if not heard:
        return []
    conn = _open(request)
    try:
        patient = get_patient(conn)
        if patient is None:
            return []
        written = call_events.process_transcript(conn, patient, call_id, heard, lang, request.app.state.clock.now(), ref, reading=reading)
        conn.commit()
        return written
    except Exception:
        conn.rollback()
        log.exception("recording call events failed")
        return []
    finally:
        conn.close()


@router.post("/api/calls/{call_id}/dose-voice", response_model=None)
async def dose_voice(call_id: int, request: Request, response: Response) -> dict[str, Any]:
    """The patient held the mic on a dose call (see _dose_voice). Every 200 response carries a Server-Timing header with
    the speech-to-text and the total time in milliseconds, for the phone's per-turn timing line (D-P7): durations only,
    never a word."""
    started = perf_counter()
    timing = {"stt": 0.0}
    result = await _dose_voice(call_id, request, timing)
    total = (perf_counter() - started) * 1000
    response.headers["Server-Timing"] = f"stt;dur={timing['stt']:.1f}, total;dur={total:.1f}"
    return result


async def _dose_voice(call_id: int, request: Request, timing: dict[str, float]) -> dict[str, Any]:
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
    silent = False  # a transcript came back, with no words in it
    stt_started = perf_counter()
    try:
        transcript = await transcribe_answer(
            state.providers.stt,
            audio,
            route="dose-voice",
            lang=lang,
            file_name=f"rec.{ext}",
            content_type=mime,
            keyterms=keyterms,
        )
        timing["stt"] = (perf_counter() - stt_started) * 1000
        if transcript is None:
            unavailable = True  # no speech-to-text without a key: say so, never invent a transcript
        else:
            heard = transcript.text.strip() or None  # an empty transcript counts as nothing heard
            debug_trace.trace("dose_voice", call_id=call_id, lang=lang, transcript=transcript.text.strip())
            silent = heard is None
    except (SarvamError, ProviderUnavailable) as exc:
        timing["stt"] = (perf_counter() - stt_started) * 1000
        log.warning("dose voice not transcribed status=%s", getattr(exc, "status", type(exc).__name__))
    finally:
        del audio  # in memory only; nothing was ever written

    if unavailable or (heard is None and not silent) or (heard is not None and len(heard) > MAX_ANSWER_CHARS):
        return await _voice_note(request, call_id, "voice_demo" if unavailable else "voice_failed")

    # Safety first (D-04, D-05): a warning word, then a stop phrase, then the meaning of the reply. The single outcome is
    # decided before anything is written. A stop wins for the call (it must end every call) and the warning is never
    # dropped: its 108 line is said first and its alert is written in the same transaction.
    warning = heard is not None and dose.find_warning(heard, ref) is not None
    stop = heard is not None and dose.wants_stop(heard, ref)
    debug_trace.trace("dose_parse", call_id=call_id, warning=warning, stop=stop,
                      events=call_events.classify(heard, ref) if heard else None)
    debug_trace.note(heard=heard if heard is not None else "(silence)", lang=lang)
    debug_trace.reading(warning=warning, stop=stop, **trace_readings.of(heard, ref))

    # D-P7: only when the deterministic reading is unclear at the meal or medicine question and a live key exists, the model
    # may choose one meaning from a closed list. It is never asked about a warning, a stop, a tap, silence or the food question.
    llm_intent: str | None = None
    if heard is not None and not (stop or warning) and state.providers.llm.live:
        conn = _open(request)
        try:
            row = _active_dose_call(request, conn, call_id)
            script, conv = dose_store.conversation(conn, row, ref)
            patient_now = get_patient(conn) or {}
        finally:
            conn.close()
        if conv.step in ("meal", "meds") and _heard_intent(heard, conv, script, ref) == "unclear":
            llm_intent = await _understand(request, conv.step, script, heard, patient_now, ref)
            debug_trace.reading(llm_helper_used=True, llm_helper_returned=llm_intent)

    conn = _open(request)
    try:
        row = _active_dose_call(request, conn, call_id)  # the call may have ended while it was transcribed or understood
        version = dose_store.patient_turns(conn, call_id)
        if version != expected_version:
            raise HTTPException(status_code=409, detail=MOVED_ON)
        now = state.clock.now()
        if debug_trace.enabled():
            debug_trace.note(step=dose_store.conversation(conn, row, ref)[1].step)
        events: Events = []
        outcome: str | None = None
        no_words = False
        reading: str | None = None
        recorded = False
        if stop or warning:
            patient = get_patient(conn) or {"name": "", "language": lang}
            redirect = emergency.warning_line(conn, patient, lang) if warning else None  # the calm line that alerts the caregiver, or None
            says = dose.safety_lines(warning, stop, lang, ref, redirect)
            outcome = "stopped" if stop else "warning"
            if outcome == "warning":
                # "I took it but I feel dizzy": the alert fires AND the dose is recorded. Only a confident taken at the
                # medicine question counts (a stop, a hard veto, a question or a doubt never does), read by the same
                # deterministic reader as any other reply.
                script, conv = dose_store.conversation(conn, row, ref)
                if conv.step == "meds" and _heard_intent(heard, conv, script, ref) == "taken":
                    outcome = "taken"
                    reading = "taken"

            def write_safety(now_iso: str) -> Events:
                written: Events = []
                if warning:
                    written += safety.raise_warning(conn, ref, patient, now_iso)
                    written += emergency.start(conn, patient, now, call_id=call_id, source="dose_call", alert_events=written)
                if stop:
                    written += safety.stop_all(conn, ref, patient, now_iso)
                return written

            events = _conclude(conn, call_id, outcome, ("stop" if stop else "warning", "stt", None), says, now, ref, write_safety)
            turn = _ended_turn(call_id, says, version + 1)
        else:
            script, conv = dose_store.conversation(conn, row, ref)
            if heard is None:
                no_words = True  # nothing was said
            else:
                intent = llm_intent or _heard_intent(heard, conv, script, ref)
                source = "silence" if heard is None else "llm" if llm_intent else "stt"
                pre_events: Events = []
                acks = [] if intent == "repeat" or intent.startswith("which_one") else checkins.ack_ids(conn, heard, ref, lang, call_id + version)
                scope_kind = scope.classify(heard) if intent == "unclear" and conv.step != "escalate" else None
                if scope_kind is not None and not talk.has_symptom(heard):  # chit-chat or a doctor's decision: a kind redirect, then the question again
                    base = "scope_doctor" if scope_kind == "diagnosis" else "scope_redirect"
                    acks = [base if (call_id + version) % 3 == 0 else f"{base}_{(call_id + version) % 3 + 1}"]
                    debug_trace.reading(out_of_scope=scope_kind)
                if conv.step != "escalate" and talk.has_symptom(heard):
                    if conv.step == "meds" and intent == "taken":
                        # "I took it but I feel dizzy": the dose is recorded AND the caregiver is told
                        side = talk.Out()
                        told = talk.report_symptom(conn, get_patient(conn) or {}, call_id, lang, heard, now, ref, None, side, record=False)
                        acks = ["sym_alert"] if told else []
                        pre_events += side.events
                    elif conv.step == "meds" and intent == "not_yet":
                        intent, acks = "symptom_not_yet", []  # "I didn't take it, I have a headache": both are kept, the question is not asked again
                    else:
                        intent, acks = "symptom", []
                reading = {"symptom_not_yet": "not_yet"}.get(intent, intent if intent in ("taken", "not_yet", "eaten", "not_eaten") else None)  # what the call understood
                # The events and alerts are written first, in this transaction, so the spoken order line can only claim a
                # card that really exists (calls/compose.py). A failure here never stops the call.
                try:
                    pre_events += call_events.process_transcript(conn, get_patient(conn) or {"id": 1}, call_id, heard, lang, now, ref, reading=reading)
                    recorded = True
                except Exception:
                    conn.rollback()
                    log.exception("recording call events failed")
                turn, events, outcome = _apply_intent(conn, row, script, conv, version, intent, source, None, now, ref, heard, acks)
                events = [*pre_events, *events]
                if scope_kind is not None:
                    debug_trace.note(decision="out_of_scope")
    finally:
        conn.close()
    if no_words:
        return await _voice_note(request, call_id, "voice_failed")
    if not recorded:
        events = [*events, *_record_events(request, call_id, heard, lang, ref, reading)]
    if outcome is not None:
        state.bus.publish("call.ended", {"call_id": call_id, "outcome": outcome})
    for event_type, data in events:
        state.bus.publish(event_type, data)
    turn = await _voiced(request, turn)
    return {**turn.model_dump(), "heard": heard, "voice": "ok"}
