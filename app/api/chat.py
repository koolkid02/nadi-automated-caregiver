"""The chat on the patient's phone and the setup call it leads to (Phase 2.1, plan 02): routes and the Yes effect.

The reducer (app.rx.machine) and the setup script (app.calls.setup) are pure; this module is the thin shell. A demo
sample goes into the chat, the sender answers only the doubtful items by tap, and when none is open Nadi places a
setup call (calls.kind setup) to the simulated phone, only for a saved profile that has call consent (PROF-03, T-02.1-21).
On the call the patient answers by tap; the patient's Yes saves the meal times and the schedule, then deletes the photo
copy, in that order: commit first, unlink second (D-09, RX-05).

A No on the setup call is Not now (D-P6): it, Not now and a call nobody took save nothing, stop nothing, raise no alert and
leave the prescription waiting with its photo, with Call again (D-09). Calls stop only when the patient asks on a dose or
test call; the chat and the Setup call card then show that stop (D-P1, D-P3).

Chat lines are text only and never voiced (D-02). A line's id is stable (version, phrase, hash of the text), so a page
that adds only unseen ids shows each line once however it was fetched. Every id and option the page sends is checked
before it is used: the prescription id before any SQL, the option against what the step offered (422), the state
version before anything is saved (409) (T-02.1-01).
"""

import asyncio
import hashlib
import json
import logging
import sqlite3
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from time import perf_counter
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.datastructures import UploadFile

from app.api import rx, rx_upload
from app.api.probe import EXT_BY_MIME, MAX_AUDIO_BYTES, MAX_BODY_BYTES
from app.api.rx import MAX_ANSWER_CHARS, AnswerIn
from app.api.rx_edit import EditIn, VersionIn, add_turn, edit_turn, remove_turn
from app.api.rx_upload import TYPED_LINE
from app.calls.dose import find_warning
from app.calls.orchestrator import end_call, expire_ringing
from app.calls import small_talk
from app import emergency
from app.calls.safety import raise_warning, raise_warning_once
from app.calls.setup import (
    SETUP_KIND,
    MEAL_TIME_SCHEMA,
    MEAL_TIME_SYSTEM,
    MEALS,
    SetupState,
    SetupTurn,
    apply_choice,
    apply_doubt_choice,
    apply_doubt_text,
    apply_text,
    ctx_with_meals,
    current_turn,
    plan_message,
    propose_time_turn,
    _says_stop,
)
from app.calls.turns import Say, TurnOut
from app.db.connection import connect
from app import debug_trace
from app.clock import format_ist
from app.db.repo import calls_stopped, get_patient, recent_alerts
from app.providers.base import ProviderUnavailable
from app.providers.sarvam.client import SarvamError
from app.refdata.loader import phrase
from app.rx import store
from app.rx.machine import (
    MAX_MEDICINES,
    FinaliseError,
    InvalidInput,
    check_saveable,
    finalise_rows,
    new_session,
    reask_incomplete,
    start,
    typed_medicine,
)
from app.rx.machine import view as machine_view
from app.rx.model import Ctx, RxTurn, Session
from app.rx.llm_fallback import LLM_TIMEOUT_SECONDS
from app.rx.readback import line
from app.rx.typed import MAX_TYPED_CHARS, parse_medicine, split_medicines
from app.samples import UnknownSampleError, sample_label
from app.stt_answer import transcribe_answer

log = logging.getLogger("nadi")

router = APIRouter()

MAX_OPTION_CHARS = 40
BAD_STATE = "This prescription is not waiting for the setup call"
CALL_IN_PROGRESS = "Wait until the call ends"
LAST_MEDICINE = "Keep at least one medicine. To start again, send a new prescription."


def _open(request: Request) -> sqlite3.Connection:
    return connect(request.app.state.settings.db_path)


def _utc_iso(moment: datetime) -> str:
    """The format orchestrator.expire_ringing compares created_at against."""
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds")


# -- the setup call's stored state ---------------------------------------------------------


def _setup_row(conn: sqlite3.Connection, call_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM setup_calls WHERE call_id = ?", (call_id,)).fetchone()


def _save_setup(conn: sqlite3.Connection, call_id: int, state: SetupState, expected_version: int, now_iso: str) -> bool:
    """Save the call's state only if its version is still `expected_version`; False on a lost race (no commit)."""
    cur = conn.execute(
        "UPDATE setup_calls SET state_json = ?, version = version + 1, outcome = ?, updated_at = ? "
        "WHERE call_id = ? AND version = ?",
        (state.model_dump_json(), state.outcome, now_iso, call_id, expected_version),
    )
    return cur.rowcount == 1


def _call_turn_rows(
    conn: sqlite3.Connection,
    call_id: int,
    says: list[Say],
    intent: str,
    text: str | None,
    now_iso: str,
    source: str = "tap",
) -> None:
    """One patient row (the tap or the meaning of what was said) and one nadi row (what Nadi said back).

    The text is a template or an option label only, and None for a spoken answer: the transcript is never stored.
    """
    seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM call_turns WHERE call_id = ?", (call_id,)).fetchone()[0]
    conn.execute(
        "INSERT INTO call_turns (call_id, seq, speaker, intent, intent_source, text, created_at) "
        "VALUES (?, ?, 'patient', ?, ?, ?, ?)",
        (call_id, seq, intent, source, text, now_iso),
    )
    if says:
        conn.execute(
            "INSERT INTO call_turns (call_id, seq, speaker, phrase_id, text, created_at) VALUES (?, ?, 'nadi', ?, ?, ?)",
            (call_id, seq + 1, says[0].phrase_id, " ".join(s.text for s in says), now_iso),
        )


def _setup_context(request: Request, conn: sqlite3.Connection, prescription_id: str) -> tuple[Session, Ctx, dict]:
    """The session the call is about, the Ctx (profile meal times) and the patient; 409 if the prescription moved on."""
    row = conn.execute("SELECT status FROM prescriptions WHERE id = ?", (prescription_id,)).fetchone()
    session = store.load_session(conn, prescription_id) if row is not None else None
    patient = get_patient(conn)
    if row is None or session is None or patient is None or row["status"] != "confirming":
        raise HTTPException(status_code=409, detail=BAD_STATE)
    return session, rx.build_ctx(request, patient), patient


def _turn_out(call_id: int, turn: SetupTurn, version: int) -> TurnOut:
    return TurnOut(
        call_id=call_id,
        state="ended" if turn.ended else "active",
        say=turn.say,
        expects="none" if turn.ended else "reply",
        quick_replies=[],
        ended=turn.ended,
        options=turn.options,
        version=version,
    )


def setup_turn(request: Request, conn: sqlite3.Connection, call: sqlite3.Row) -> TurnOut:
    """The current step of a kind-setup call (the opening before the first tap), not yet voiced."""
    setup = _setup_row(conn, call["id"])
    if setup is None:
        raise HTTPException(status_code=409, detail=BAD_STATE)
    state = SetupState.model_validate_json(setup["state_json"])
    session, ctx, _ = _setup_context(request, conn, setup["prescription_id"])
    return _turn_out(call["id"], current_turn(state, session, ctx), setup["version"])


# -- placing the setup call ----------------------------------------------------------------


async def place_setup_call(request: Request, rx_id: str) -> dict[str, Any]:
    """Place the setup call for a prescription with nothing left to ask: {placed, call_id, reason}.

    Checks in order: a saved profile (409), a plan that can be saved (incomplete: the dry run of the save, and the chat
    asks the one question that is missing), call consent (no_consent), a setup call already open for this prescription
    (already), another call ringing or active (busy). Only then does it insert the calls row (kind setup, ringing) and
    the setup_calls row, commit, and ring the simulated phone: the patient is never called for a plan that cannot be saved.
    """
    state = request.app.state
    conn = _open(request)
    try:
        patient = rx._patient(conn)
        row = rx._row(conn, rx_id)
        session = store.load_session(conn, rx_id)
        if row["status"] != "confirming" or session is None or session.mode != "chat":
            raise HTTPException(status_code=409, detail=BAD_STATE)
        # A prescription from the patient's screen is called about with its doubts still open: the call asks them.
        asks_on_call = session.call_doubts and session.awaiting.kind not in ("done", "edit")
        if session.awaiting.kind != "summary" and not asks_on_call:
            raise HTTPException(status_code=409, detail=BAD_STATE)
        now = state.clock.now()
        expire_ringing(conn, state.bus, now)
        refused = {"placed": False, "call_id": None}
        problem = check_saveable(session, rx.build_ctx(request, patient)) if session.awaiting.kind == "summary" else None
        if problem is not None and asks_on_call:
            # The gap becomes a question on the call: re-open it and place the call all the same.
            reopened = reask_incomplete(session, rx.build_ctx(request, patient))
            if reopened is not None:
                store.save_session(conn, rx_id, reopened[0], session.version, now.isoformat())
            problem = None
        if problem is not None:
            log.warning("setup call not placed, the schedule cannot be saved yet: %s", problem)
            reopened = reask_incomplete(session, rx.build_ctx(request, patient))
            if reopened is not None:
                store.save_session(conn, rx_id, reopened[0], session.version, now.isoformat())
            return {**refused, "reason": "incomplete"}
        if calls_stopped(conn) is not None:  # a stop the patient asked for on a dose or test call is in force: no setup call (D-P3)
            return {**refused, "reason": "calls_stopped"}
        if not patient["consent_calls"]:
            return {**refused, "reason": "no_consent"}
        if conn.execute(
            "SELECT 1 FROM setup_calls sc JOIN calls c ON c.id = sc.call_id "
            "WHERE sc.prescription_id = ? AND c.state IN ('ringing', 'active') LIMIT 1",
            (rx_id,),
        ).fetchone():
            return {**refused, "reason": "already"}
        if conn.execute("SELECT 1 FROM calls WHERE state IN ('ringing', 'active') LIMIT 1").fetchone():
            return {**refused, "reason": "busy"}
        language = patient["language"]
        iso = _utc_iso(now)
        try:
            cur = conn.execute(
                "INSERT INTO calls (patient_id, kind, slot_label, slot_at, language, state, created_at) "
                "VALUES (1, ?, 'setup', ?, ?, 'ringing', ?)",
                (SETUP_KIND, iso, language, iso),
            )
            call_id = cur.lastrowid
            setup = SetupState(
                prescription_id=rx_id, lang=language, profile_meals={meal: patient[meal] for meal in MEALS}
            )
            conn.execute(
                "INSERT INTO setup_calls (call_id, prescription_id, state_json, version, created_at, updated_at) "
                "VALUES (?, ?, ?, 0, ?, ?)",
                (call_id, rx_id, setup.model_dump_json(), iso, iso),
            )
            conn.commit()
        except sqlite3.IntegrityError:  # the same instant twice: it is the same placement
            conn.rollback()
            return {**refused, "reason": "already"}
    finally:
        conn.close()
    await state.providers.telephony.place_call(call_id=call_id, kind=SETUP_KIND, language=language, slot_label="setup")
    state.bus.publish("setup.changed", {"prescription_id": rx_id})
    return {"placed": True, "call_id": call_id, "reason": None}


# -- the chat ------------------------------------------------------------------------------


def _from_app(request: Request) -> bool:
    """True when the request comes from the patient's own screen (?surface=app): its doubts are asked on the setup call."""
    return request.query_params.get("surface") == "app"


def _id(rx_id: str, version: int, say: Say) -> str:
    digest = hashlib.sha1(say.text.encode("utf-8")).hexdigest()[:8]
    return f"{rx_id}:{version}:{say.phrase_id or 'say'}:{digest}"


def _msg(message_id: str, text: str, lang: str, who: str = "nadi", label: str | None = None) -> dict[str, Any]:
    return {"id": message_id, "who": who, "text": text, "lang": lang, "label": label}


def _says(rx_id: str, version: int, says: list[Say]) -> list[dict[str, Any]]:
    return [_msg(_id(rx_id, version, s), s.text, s.lang) for s in says]


def _empty(request: Request | None = None, conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    """No chat yet: Nadi's welcome (in the profile language when there is one) and nothing to answer."""
    messages: list[dict[str, Any]] = []
    if request is not None and conn is not None:
        patient = get_patient(conn)
        lang = patient["language"] if patient else "en"
        messages.append(_msg("welcome", phrase(rx._ref(request), lang, "chat_welcome"), lang))
    return {
        "stage": "empty",
        "prescription_id": None,
        "version": None,
        "messages": messages,
        "quick_replies": [],
        "call": None,
        "plan_message": None,
        "medicines": [],
        "edit_medicine_id": None,
    }


def _newest_chat_row(conn: sqlite3.Connection) -> sqlite3.Row | None:
    """The newest prescription the chat shows: waiting or saved.

    Newest means last inserted (rowid), never created_at: the app clock can be moved back (Demo > Reset after Next slot),
    and a plan saved while it was ahead would otherwise outrank every prescription sent after the reset.
    """
    return conn.execute(
        "SELECT * FROM prescriptions WHERE patient_id = 1 AND status IN ('confirming', 'confirmed') "
        "ORDER BY rowid DESC LIMIT 1"
    ).fetchone()


def _latest_setup(conn: sqlite3.Connection, rx_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT sc.call_id, sc.state_json, c.state AS call_state, c.outcome AS call_outcome, c.created_at AS call_at, "
        "c.ended_at AS call_ended_at FROM setup_calls sc JOIN calls c ON c.id = sc.call_id "
        "WHERE sc.prescription_id = ? ORDER BY sc.call_id DESC LIMIT 1",
        (rx_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "call_id": row["call_id"],
        "call_state": row["call_state"],
        "call_outcome": row["call_outcome"],
        "call_at": row["call_at"],
        "call_ended_at": row["call_ended_at"],
        "state": SetupState.model_validate_json(row["state_json"]),
    }


def _panel(session: Session, ctx: Ctx) -> list[dict[str, Any]]:
    """The kept medicines for "Change something": the card the Phase 2 editor takes (id, title, locked, field values)."""
    cards = machine_view(session, ctx)["medicines"]
    return [
        {
            "id": card["id"],
            "title": card["title"],
            "locked": card["locked"],
            "fields": {name: {"value": field["value"]} for name, field in card["fields"].items()},
        }
        for card in cards
        if card["status"] != "removed"
    ]


def chat_view(
    request: Request,
    conn: sqlite3.Connection,
    rx_id: str | None = None,
    *,
    say: list[Say] | None = None,
    call: dict[str, Any] | None = None,
    echo: str | None = None,
) -> dict[str, Any]:
    """The chat as the page draws it, rebuilt from the database (a reload gives the same chat as a live walk).

    `say` is the turn just produced, shown instead of the rebuilt current question; `call` is a placement result; `echo`
    is the sender's own typed message, shown as the first bubble once (a reload says only "Typed medicines": the text is
    never stored). None of them changes anything stored. Read only: nothing here writes, so a reload never moves the version.
    """
    state = request.app.state
    expire_ringing(conn, state.bus, state.clock.now())
    row = rx._row(conn, rx_id) if rx_id is not None else _newest_chat_row(conn)
    if row is None:
        return _empty(request, conn)
    rx_id = row["id"]
    session = store.load_session(conn, rx_id)
    patient = get_patient(conn)
    if (
        session is None
        or patient is None
        or session.mode != "chat"
        or row["status"] not in ("confirming", "confirmed")
    ):
        return _empty(request, conn)
    ctx = rx.build_ctx(request, patient)
    version = row["version"]
    lang = session.lang
    name = patient["name"]
    setup = _latest_setup(conn, rx_id)
    open_call = setup is not None and setup["call_state"] in ("ringing", "active")
    meals_told = (
        setup is not None and setup["call_outcome"] != "setup_failed" and len(setup["state"].meals) == len(MEALS)
    )
    plan_text = (
        plan_message(session, ctx_with_meals(setup["state"], ctx), name) if meals_told and setup is not None else None
    )

    sender_text = "Prescription sent"
    if session.sample_id:
        try:
            sender_text = f"Sample prescription: {sample_label(session.sample_id)}"
        except UnknownSampleError:
            pass
    if session.source == "typed":
        sender_text = echo or "Typed medicines"
    messages = [_msg(f"{rx_id}:sent", sender_text, lang, who="sender", label=session.provenance_line or None)]
    quick: list[dict[str, Any]] = []
    call_info = call

    if row["status"] == "confirmed":
        agreed = (setup is not None and setup["state"].outcome == "agreed") or session.saved_by_caregiver
        if not agreed:
            return _empty(request, conn)
        stage = "agreed"
    elif session.awaiting.kind != "summary" and not session.call_doubts:
        stage = "doubts"
        current = say if say is not None else rx.next_turn(session, ctx).say
        messages += _says(rx_id, version, current)
        for option in session.awaiting.options:
            quick.append(
                {
                    "kind": "choice",
                    "id": option.id,
                    "label": option.label,
                    "medicine_id": session.awaiting.medicine_id,
                }
            )
    else:
        if open_call:
            stage = "calling"
        elif calls_stopped(conn) is not None:
            stage = "stopped"  # a stop the patient asked for is in force: no call can be placed, so no Call button either
        elif setup is not None and setup["state"].outcome == "not_now":
            stage = "not_now"
        elif setup is not None and setup["call_outcome"] in ("no_answer", "abandoned", "declined"):
            stage = "no_answer"
        else:
            stage = "ready"
        if say and not session.call_doubts:  # the doubts of a patient-screen prescription are asked on the call
            messages += _says(rx_id, version, say)

    if stage != "doubts":
        messages.append(_msg(f"{rx_id}:clear", line("chat_all_clear", lang, ctx).text, lang))
        if setup is not None:
            calling = line("chat_calling", lang, ctx, patient=name).text
            messages.append(_msg(f"{rx_id}:calling:{setup['call_id']}", calling, lang))
        if plan_text is not None:
            messages.append(_msg(f"{rx_id}:plan:{setup['call_id']}", plan_text, lang))
        if stage == "agreed":
            # The line claims the photo is gone only when the deletion really happened: photo_deleted_at is stamped
            # after the unlink succeeded (or the file was already gone), never from the call's outcome alone.
            phrase_id = "chat_agreed" if row["photo_deleted_at"] is not None else "chat_agreed_pending"
            if session.source == "typed":
                phrase_id = "chat_agreed_typed"  # there was never a photo, so the line says nothing about one
            if session.saved_by_caregiver:
                messages.append(_msg(f"{rx_id}:saved", line("chat_saved_by_caregiver", lang, ctx).text, lang))  # nobody said yes
            else:
                messages.append(_msg(f"{rx_id}:{phrase_id}", line(phrase_id, lang, ctx, patient=name).text, lang))
        if stage == "stopped":
            messages.append(_msg(f"{rx_id}:stopped", line("chat_calls_stopped_asked", lang, ctx, patient=name).text, lang))
        if stage in ("not_now", "no_answer") and setup is not None:
            phrase_id = "chat_not_now" if stage == "not_now" else "chat_no_answer"
            messages.append(_msg(f"{rx_id}:{stage}:{setup['call_id']}", line(phrase_id, lang, ctx, patient=name).text, lang))
        if stage in ("ready", "not_now", "no_answer"):
            reason = call["reason"] if call else None
            if setup is None and not patient["consent_calls"]:
                reason = reason or "no_consent"
            if reason == "no_consent":
                messages.append(_msg(f"{rx_id}:consent", line("chat_needs_consent", lang, ctx, patient=name).text, lang))
            if reason == "busy":
                messages.append(_msg(f"{rx_id}:busy:{version}", line("chat_busy", lang, ctx).text, lang))
            quick.append(
                {"kind": "call", "id": "call", "label": "Call now" if stage == "ready" else "Call again", "medicine_id": None}
            )
        if stage == "calling" and call_info is None and setup is not None:
            call_info = {"placed": True, "call_id": setup["call_id"], "reason": None}
    return {
        "stage": stage,
        "prescription_id": rx_id,
        "version": version,
        "messages": messages,
        "quick_replies": quick,
        "call": call_info,
        "plan_message": plan_text,
        "meals": {meal: ctx.meals.get(meal) or SCREEN_DEFAULT_MEALS[meal] for meal in MEALS},
        "medicines": [] if stage == "agreed" else _panel(session, ctx),
        "edit_medicine_id": session.awaiting.medicine_id if stage == "doubts" and session.awaiting.kind == "edit" else None,
    }


def _chat_response(request: Request, rx_id: str | None, **kwargs: Any) -> dict[str, Any]:
    conn = _open(request)
    try:
        return chat_view(request, conn, rx_id, **kwargs)
    finally:
        conn.close()


def _require_chat(request: Request, rx_id: str) -> None:
    """404 for an unknown prescription, 409 unless it is a chat-mode prescription still being asked."""
    conn = _open(request)
    try:
        row = rx._row(conn, rx_id)
        session = store.load_session(conn, rx_id)
    finally:
        conn.close()
    if row["status"] != "confirming" or session is None or session.mode != "chat":
        raise HTTPException(status_code=409, detail="This prescription is not in the chat")


def _asks_on_call(request: Request, rx_id: str) -> bool:
    conn = _open(request)
    try:
        session = store.load_session(conn, rx_id)
    finally:
        conn.close()
    return session is not None and session.call_doubts


async def _after_turn(request: Request, turn: RxTurn, echo: str | None = None) -> dict[str, Any]:
    """The chat after a turn: when nothing is left to ask, Nadi places the setup call."""
    call = None
    if turn.status == "summary" or _asks_on_call(request, turn.prescription_id):
        call = await place_setup_call(request, turn.prescription_id)
    # An incomplete plan re-opens a question: the chat shows that question, not the empty summary turn.
    say = None if call is not None and call["reason"] == "incomplete" else turn.say
    return _chat_response(request, turn.prescription_id, say=say, call=call, echo=echo)


@router.post("/api/chat/sample/{sample_id}")
async def chat_sample(sample_id: str, request: Request) -> dict[str, Any]:
    """The sender taps a demo sample: it opens in the chat (it keeps its hand-written fixture label)."""
    _, _, turn, _ = rx.start_sample_session(sample_id, request, mode="chat", call_doubts=_from_app(request))
    return await _after_turn(request, turn)


def _blank(stage: str, rx_id: str | None, messages: list[dict[str, Any]], quick: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """A chat with no readable prescription yet: the photo is being read, could not be read, or was not taken."""
    return {
        "stage": stage,
        "prescription_id": rx_id,
        "version": None,
        "messages": messages,
        "quick_replies": quick or [],
        "call": None,
        "plan_message": None,
        "medicines": [],
        "edit_medicine_id": None,
    }


async def _convert_to_chat(request: Request, rx_id: str) -> RxTurn | None:
    """Open a freshly read prescription (a demo sample or a read photo) in the chat, once.

    Only a version-0 Phase 2 session whose medicines are all still pending is converted: mode chat, then the chat's
    own opening (what was found, and the doubtful items only). The save checks the version, so a second poll or a
    second tab that lost the race changes nothing and gets None (it then just shows the chat as saved).
    """
    conn = _open(request)
    try:
        row = rx._row(conn, rx_id)
        session = store.load_session(conn, rx_id)
        patient = get_patient(conn)
        if row["status"] != "confirming" or session is None or patient is None:
            return None
        if session.mode == "chat" or session.version != 0 or any(m.status != "pending" for m in session.medicines):
            return None
        ctx = rx.build_ctx(request, patient)
        converted, turn = start(session.model_copy(update={"mode": "chat", "call_doubts": _from_app(request)}), ctx)
        if not store.save_session(conn, rx_id, converted, 0, ctx.now.isoformat()):
            return None
        return turn.model_copy(update={"version": 1})
    finally:
        conn.close()


@router.post("/api/chat/upload")
async def chat_upload(request: Request) -> dict[str, Any]:
    """The sender sends a prescription photo in the chat (D-02, SETUP-01).

    The Phase 2 upload runs unchanged (its size, type and pixel limits, the no-key answer of D-11 that never fakes a
    reading and stores nothing, the one Document AI job with its 90 s limit). Only its answer is mapped to the chat: no key
    says so as a Nadi line, an exact recorded sample opens as a chat-mode sample, and a live photo is "reading"
    until GET /api/chat/{id}/extraction says it is done.
    """
    answer = await rx_upload.upload(request)
    body = json.loads(answer.body)
    status = body.get("status")
    if status == "demo":
        conn = _open(request)
        try:
            lang = (get_patient(conn) or {"language": "en"})["language"]
        finally:
            conn.close()
        # A fresh id each time, so sending a second photo says it again.
        return _blank("empty", None, [_msg(f"demo:{uuid.uuid4().hex[:8]}", body["message"], lang)])
    if status == "sample":
        rx_id = body["turn"]["prescription_id"]
        turn = await _convert_to_chat(request, rx_id)
        if turn is None:
            return _chat_response(request, rx_id)
        return await _after_turn(request, turn)
    rx_id = body["prescription_id"]
    conn = _open(request)
    try:
        lang = (get_patient(conn) or {"language": "en"})["language"]
    finally:
        conn.close()
    return _blank("reading", rx_id, [_msg(f"{rx_id}:reading", s["text"], s["lang"] or lang) for s in body["say"]])


@router.get("/api/chat/{rx_id}/extraction")
async def chat_extraction(rx_id: str, request: Request) -> dict[str, Any]:
    """Where the reading of the photo is, as the chat draws it: {state, elapsed_s, prescription_id, chat}.

    `chat` is None while it runs; once done the prescription is converted to chat mode (opening it with what was found)
    and Nadi places the setup call if nothing is in doubt; a failed reading carries Nadi's line and the two quick
    replies Retake photo and Type the medicines. A poll after the conversion just shows the chat as it is.
    """
    rx_id = rx._check(rx_id)
    out = await rx_upload.extraction(rx_id, request)
    state = out["state"]
    head = {"state": state, "elapsed_s": out["elapsed_s"], "prescription_id": rx_id, "chat": None}
    if state == "running":
        return head
    if state == "failed":
        lang = out["say"][0]["lang"] if out["say"] else "en"
        messages = [_msg(f"{rx_id}:failed", s["text"], s["lang"] or lang) for s in out["say"]]
        quick = [{"kind": o["id"], "id": o["id"], "label": o["label"], "medicine_id": None} for o in out["options"]]
        return {**head, "chat": _blank("failed", rx_id, messages, quick)}
    if state == "abandoned":
        return {**head, "chat": _chat_response(request, None)}
    turn = await _convert_to_chat(request, rx_id)
    if turn is not None:
        return {**head, "chat": await _after_turn(request, turn)}
    return {**head, "chat": _chat_response(request, rx_id)}


class TypedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=MAX_TYPED_CHARS)


def typed_prescription(request: Request, text: str, mode: str) -> tuple[str, Session, RxTurn, Ctx]:
    """Create a prescription from typed medicines, one per line (D-02, SETUP-01). `mode` is "chat" (the patient's chat) or
    "readback" (the caregiver setup, which reads every medicine back). Returns (id, session, first turn, ctx).

    Every line goes through the same typed-edit checks as a Phase 2 typed correction (app.rx.typed, machine.typed_medicine):
    the values are the sender's own, a name that is near, a sound-alike or not on the list is still asked, and a missing
    timing or duration stays missing and is asked. The prescription is created first and earlier open ones are
    abandoned after (IN-04). The text is only matched, never evaluated, and is not stored. A message with no drugs.csv
    brand in it is not a medicine: warning words get the 108 line and an alert, anything else the fixed small-talk line,
    as a 422 with that sentence.
    """
    state = request.app.state
    rx_id = uuid.uuid4().hex
    conn = _open(request)
    warned: list[tuple[str, dict[str, Any]]] = []
    try:
        patient = rx._patient(conn)
        ctx = rx.build_ctx(request, patient)
        lang = patient["language"]
        # A message with no medicine in it is never read as one ("Hi" is not a medicine): warning words first (108 line
        # and a caregiver alert), then the fixed small-talk reply, both as the 422 sentence the chat shows.
        if find_warning(text, ctx.ref) is not None:
            warned = raise_warning_once(conn, ctx.ref, patient, ctx.now)
            warned += emergency.start(conn, patient, ctx.now, call_id=None, source="chat", alert_events=warned, quote=text, quote_lang=lang)
            conn.commit()
            lead = emergency.warning_line(conn, patient, lang)
            reply = lead.text if lead is not None else phrase(ctx.ref, lang, "call_warning")
        else:
            spoken = small_talk.route_text(text, ctx)
            reply = None if spoken == small_talk.MEDICINES else small_talk.reply(spoken, lang, patient["name"], ctx.ref)
        if reply is not None:
            for event_type, data in warned:
                state.bus.publish(event_type, data)
            raise HTTPException(status_code=422, detail=reply)
        medicines = []
        for chunk in split_medicines(text, ctx):
            fields = parse_medicine(chunk, ctx)
            if "brand" not in fields:
                continue
            try:
                medicines.append(typed_medicine(len(medicines) + 1, fields, ctx))
            except InvalidInput:
                continue  # a name the matcher cannot take (for example too long) is not a medicine
        if not medicines:
            raise HTTPException(status_code=422, detail=phrase(rx._ref(request), lang, "chat_typed_none"))
        if len(medicines) > MAX_MEDICINES:
            raise HTTPException(status_code=422, detail=f"A prescription can have at most {MAX_MEDICINES} medicines")
        session = new_session(
            prescription_id=rx_id,
            lang=lang,
            source="typed",
            sample_id=None,
            provenance_kind="live",
            provenance_line=TYPED_LINE,
            cards=[],
            ctx=ctx,
            mode=mode,
        )
        session, turn = start(session.model_copy(update={"medicines": medicines, "call_doubts": _from_app(request) and mode == "chat"}), ctx)
        now_iso = ctx.now.isoformat()
        store.create_prescription(
            conn,
            rx_id=rx_id,
            patient_id=1,
            source="typed",
            sample_id=None,
            provenance_kind="live",
            session=session,
            photo_name=None,
            now_iso=now_iso,
        )
        rx._abandon_open(conn, request, 1, now_iso, keep=rx_id)
    finally:
        conn.close()
    state.bus.publish("setup.changed", {"prescription_id": rx_id})
    return rx_id, session, turn, ctx


@router.post("/api/chat/typed")
async def chat_typed(body: TypedIn, request: Request) -> dict[str, Any]:
    """The sender types the medicines instead of sending a photo (see typed_prescription)."""
    _, _, turn, _ = typed_prescription(request, body.text, "chat")
    return await _after_turn(request, turn, echo=body.text.strip())


@router.post("/api/chat/{rx_id}/answer")
async def chat_answer(rx_id: str, body: AnswerIn, request: Request) -> dict[str, Any]:
    rx_id = rx._check(rx_id)
    _require_chat(request, rx_id)
    turn = await rx.answer_turn(request, rx_id, body, voiced=False)
    return await _after_turn(request, turn)


# -- Change something: edit, remove or add a medicine before the call (D-04) --------------------------------------


def _no_call_in_progress(request: Request, rx_id: str) -> None:
    """409 while a setup call for this prescription is ringing or in progress: nothing is changed mid-call."""
    state = request.app.state
    conn = _open(request)
    try:
        expire_ringing(conn, state.bus, state.clock.now())  # a ring nobody took must not block a change
        busy = conn.execute(
            "SELECT 1 FROM setup_calls sc JOIN calls c ON c.id = sc.call_id "
            "WHERE sc.prescription_id = ? AND c.state IN ('ringing', 'active') LIMIT 1",
            (rx_id,),
        ).fetchone()
    finally:
        conn.close()
    if busy:
        raise HTTPException(status_code=409, detail=CALL_IN_PROGRESS)


async def _changed(request: Request, result: Any) -> dict[str, Any] | JSONResponse:
    """The chat after a change: a refused field is the Phase 2 422 as it is; otherwise the read-back, then the call."""
    if isinstance(result, JSONResponse):
        return result
    return await _after_turn(request, result)


@router.post("/api/chat/{rx_id}/medicines", response_model=None)
async def chat_add_medicine(rx_id: str, body: VersionIn, request: Request) -> dict[str, Any] | JSONResponse:
    """Add a medicine that was missed: an empty card, then the form (the Phase 2 add route, text only)."""
    rx_id = rx._check(rx_id)
    _require_chat(request, rx_id)
    _no_call_in_progress(request, rx_id)
    return await _changed(request, await add_turn(request, rx_id, body, voiced=False))


@router.post("/api/chat/{rx_id}/medicines/{medicine_id}/edit", response_model=None)
async def chat_edit_medicine(rx_id: str, medicine_id: str, body: EditIn, request: Request) -> dict[str, Any] | JSONResponse:
    """Edit a medicine: validated like a typed correction, read back, and counted only after Correct."""
    rx_id = rx._check(rx_id)
    _require_chat(request, rx_id)
    _no_call_in_progress(request, rx_id)
    return await _changed(request, await edit_turn(request, rx_id, medicine_id, body, voiced=False))


@router.delete("/api/chat/{rx_id}/medicines/{medicine_id}", response_model=None)
async def chat_remove_medicine(rx_id: str, medicine_id: str, body: VersionIn, request: Request) -> dict[str, Any] | JSONResponse:
    """Remove a medicine (the page asks twice: Remove, then Really remove?). The last one cannot be removed."""
    rx_id = rx._check(rx_id)
    _require_chat(request, rx_id)
    _no_call_in_progress(request, rx_id)
    conn = _open(request)
    try:
        session = store.load_session(conn, rx_id)
    finally:
        conn.close()
    kept = [m.id for m in session.medicines if m.status != "removed"] if session is not None else []
    if kept == [medicine_id]:
        raise HTTPException(status_code=422, detail=LAST_MEDICINE)
    return await _changed(request, await remove_turn(request, rx_id, medicine_id, body, voiced=False))


@router.post("/api/chat/{rx_id}/call")
async def chat_call(rx_id: str, request: Request) -> dict[str, Any]:
    """Call now: place the setup call on request (the same checks as after the last doubt)."""
    rx_id = rx._check(rx_id)
    _require_chat(request, rx_id)
    call = await place_setup_call(request, rx_id)
    return _chat_response(request, rx_id, call=call)


SCREEN_DEFAULT_MEALS = {"breakfast": "08:00", "lunch": "13:30", "dinner": "20:30", "bedtime": "22:00"}


class SaveScheduleIn(BaseModel):
    """The four meal times of the caregiver's one screen, "HH:MM" each."""

    model_config = ConfigDict(extra="forbid")

    breakfast: str = Field(pattern=r"^\d{2}:\d{2}$")
    lunch: str = Field(pattern=r"^\d{2}:\d{2}$")
    dinner: str = Field(pattern=r"^\d{2}:\d{2}$")
    bedtime: str = Field(pattern=r"^\d{2}:\d{2}$")


def _minutes_of(hhmm: str) -> int | None:
    hours, minutes = int(hhmm[:2]), int(hhmm[3:])
    return hours * 60 + minutes if hours < 24 and minutes < 60 else None


@router.post("/api/chat/{rx_id}/save-schedule")
async def chat_save_schedule(rx_id: str, body: SaveScheduleIn, request: Request) -> dict[str, Any]:
    """Save the schedule with the caregiver's meal times and no patient call. The setup call stays an optional extra."""
    rx_id = rx._check(rx_id)
    _require_chat(request, rx_id)
    _no_call_in_progress(request, rx_id)
    meals = {meal: getattr(body, meal) for meal in MEALS}
    stamps = [_minutes_of(meals[meal]) for meal in MEALS]
    if None in stamps or any(a >= b for a, b in zip(stamps, stamps[1:])):
        raise HTTPException(status_code=422, detail="Meal times must be real times, in order from breakfast to bedtime")
    state = request.app.state
    now_iso = state.clock.now().isoformat(timespec="microseconds")
    conn = _open(request)
    try:
        patient = rx._patient(conn)
        session = store.load_session(conn, rx_id)
        ctx = rx.build_ctx(request, patient)
        try:
            rows = finalise_rows(session, replace(ctx, meals={**ctx.meals, **meals}))
            marked = session.model_copy(update={"saved_by_caregiver": True})
            if not store.save_session(conn, rx_id, marked, session.version, now_iso):
                raise HTTPException(status_code=409, detail=rx.STALE_MESSAGE)
            store.finalise(conn, rx_id, rows, now_iso)
        except (FinaliseError, store.RxStoreError) as exc:
            conn.rollback()
            raise HTTPException(status_code=409, detail=BAD_STATE) from exc
        conn.execute(
            "UPDATE patients SET breakfast = ?, lunch = ?, dinner = ?, bedtime = ?, updated_at = ? WHERE id = 1",
            (*(meals[meal] for meal in MEALS), now_iso),
        )
        conn.commit()
        try:
            store.delete_photo(conn, state.settings, rx_id, now_iso)
        except OSError as exc:
            log.warning("photo copy not deleted after the schedule save: %s", type(exc).__name__)
    finally:
        conn.close()
    state.bus.publish("schedule.changed", {"prescription_id": rx_id})
    state.bus.publish("setup.changed", {"prescription_id": rx_id})
    return _chat_response(request, rx_id)


@router.get("/api/chat/state")
def chat_state(request: Request) -> dict[str, Any]:
    """The chat rebuilt after a reload from the newest chat-mode prescription."""
    return _chat_response(request, None)


# -- the patient's taps on the setup call ---------------------------------------------------


NO_SPEECH_OPTION = "no_speech"  # sent by the phone's hands-free loop after its no-speech timeout (plan 03-07)


class SetupReplyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    option_id: str = Field(max_length=MAX_OPTION_CHARS)
    expected_version: int


def _active_setup_call(request: Request, conn: sqlite3.Connection, call_id: int) -> tuple[sqlite3.Row, sqlite3.Row]:
    """The active setup call and its stored state, or 404 and 409. Expires a stale ring first."""
    state = request.app.state
    expire_ringing(conn, state.bus, state.clock.now())
    call = conn.execute("SELECT * FROM calls WHERE id = ?", (call_id,)).fetchone()
    if call is None:
        raise HTTPException(status_code=404, detail="call not found")
    if call["kind"] != SETUP_KIND or call["state"] != "active":
        raise HTTPException(status_code=409, detail="This is not an active setup call")
    setup = _setup_row(conn, call_id)
    if setup is None:
        raise HTTPException(status_code=409, detail="This is not an active setup call")
    return call, setup


def _apply_setup_step(
    request: Request,
    conn: sqlite3.Connection,
    call_id: int,
    old: SetupState,
    new: SetupState,
    turn: SetupTurn,
    expected_version: int,
    heard: tuple[str, str, str | None],
    session: Session,
    ctx: Ctx,
    patient: dict,
    answered: Session | None = None,
) -> TurnOut:
    """Save one step of the setup call and carry out its effects; shared by the tap route and the voice route.

    `heard` is (intent, source, text) for the patient's row in call_turns: a tap quotes its option label, a spoken
    answer quotes only what it meant and never the words. A step that changed nothing (a repeat) saves nothing.
    """
    state = request.app.state
    rx_id = old.prescription_id
    now = state.clock.now()
    now_iso = now.isoformat(timespec="microseconds")
    changed = new != old or (answered is not None and answered is not session)
    if changed and not _save_setup(conn, call_id, new, expected_version, now_iso):
        conn.rollback()
        raise HTTPException(status_code=409, detail=rx.STALE_MESSAGE)
    if answered is not None and answered is not session:
        # A doubt was answered on the call: the prescription session moves with the call state (version-checked).
        if not store.save_session(conn, rx_id, answered, session.version, now_iso):
            conn.rollback()
            raise HTTPException(status_code=409, detail=rx.STALE_MESSAGE)
        session = answered
    version = expected_version + 1 if changed else expected_version
    events: list[tuple[str, dict[str, Any]]] = []
    photo_to_delete = False
    if new.outcome == "agreed":
        # The Yes: the schedule first (one transaction of its own, which also commits the saved call state), then
        # the patient's meal times, then the end of the call, then the photo copy (commit first, unlink second).
        try:
            rows = finalise_rows(session, ctx_with_meals(new, ctx))
            store.finalise(conn, rx_id, rows, now_iso)
        except (FinaliseError, store.RxStoreError) as exc:
            # A FinaliseError message names a brand and what is missing, never the patient.
            log.warning(
                "setup call could not save the schedule: %s: %s",
                type(exc).__name__,
                exc if isinstance(exc, FinaliseError) else "storage error",
            )
            # Nothing was saved, so the stored state must not say "agreed" (the Setup card and the chat read it), and
            # the patient hears the failure line instead of an error.
            failed = new.model_copy(update={"outcome": None})
            turn = SetupTurn(say=[line("setup_failed", new.lang, ctx)], ended=True)
            conn.execute(
                "UPDATE setup_calls SET state_json = ?, outcome = 'setup_failed' WHERE call_id = ?",
                (failed.model_dump_json(), call_id),
            )
            intent, source, text = heard
            _call_turn_rows(conn, call_id, turn.say, intent, text, now_iso, source)
            end_call(conn, call_id, "setup_failed", now, ("active",))
            conn.commit()
            state.bus.publish("call.ended", {"call_id": call_id, "outcome": "setup_failed"})
            state.bus.publish("setup.changed", {"prescription_id": rx_id})
            return _turn_out(call_id, turn, version)
        conn.execute(
            "UPDATE patients SET breakfast = ?, lunch = ?, dinner = ?, bedtime = ?, updated_at = ? WHERE id = 1",
            (*(new.meals[meal] for meal in MEALS), now_iso),
        )
        photo_to_delete = True
        events.append(("schedule.changed", {"prescription_id": rx_id}))
    intent, source, text = heard
    _call_turn_rows(conn, call_id, turn.say, intent, text, now_iso, source)
    if turn.ended:
        end_call(conn, call_id, new.outcome or "ended", now, ("active",))
        events.append(("call.ended", {"call_id": call_id, "outcome": new.outcome}))
    conn.commit()
    if photo_to_delete:
        # Commit first, unlink second, and before the events: a page that refetches on an event then reads the
        # real deletion result (photo_deleted_at), so the chat never claims a deletion that did not happen.
        try:
            store.delete_photo(conn, state.settings, rx_id, now_iso)
        except OSError as exc:
            # The janitor sweeps any file no open prescription references, so a failed unlink is retried at startup.
            log.warning("photo copy not deleted after the setup call: %s", type(exc).__name__)
    for event_type, data in events:
        state.bus.publish(event_type, data)
    state.bus.publish("setup.changed", {"prescription_id": rx_id})
    return _turn_out(call_id, turn, version)


@router.post("/api/calls/{call_id}/setup-reply")
async def setup_reply(call_id: int, body: SetupReplyIn, request: Request) -> TurnOut:
    conn = _open(request)
    try:
        _call, setup = _active_setup_call(request, conn, call_id)
        if setup["version"] != body.expected_version:
            raise HTTPException(status_code=409, detail=rx.STALE_MESSAGE)
        old = SetupState.model_validate_json(setup["state_json"])
        session, ctx, patient = _setup_context(request, conn, setup["prescription_id"])
        offered = {option.id: option.label for option in current_turn(old, session, ctx).options}
        heard = (body.option_id, "tap", offered.get(body.option_id, body.option_id))
        answered: Session | None = None
        try:
            if body.option_id == NO_SPEECH_OPTION:
                # D-P7: the hands-free loop's no-speech timeout. It is the empty reply, the unclear path: the question is
                # asked again, the unclear count goes up, and it is never a yes, a time or a Not now.
                if old.step == "doubt":
                    new, answered, turn = apply_doubt_text(old, "", session, ctx)
                else:
                    new, turn, _ask = apply_text(old, "", session, ctx)
                heard = (NO_SPEECH_OPTION, "silence", None)
            elif old.step == "doubt":
                new, answered, turn = apply_doubt_choice(old, body.option_id, session, ctx)
            else:
                new, turn = apply_choice(old, body.option_id, session, ctx)
        except InvalidInput as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        out = _apply_setup_step(
            request, conn, call_id, old, new, turn, body.expected_version, heard, session, ctx, patient, answered
        )
    finally:
        conn.close()
    await rx._voice(request, out.say)
    return out


def _declared_length(request: Request) -> int:
    declared = request.headers.get("content-length")
    if declared is None:
        raise HTTPException(status_code=411, detail="Content-Length is required.")
    try:
        return int(declared)
    except ValueError:
        raise HTTPException(status_code=400, detail="Bad Content-Length.") from None


def _voice_note_turn(
    request: Request, call_id: int, setup: sqlite3.Row, phrase_id: str
) -> dict[str, Any]:
    """The question as it stands with one voice line in front (no key, or nothing could be heard); nothing is saved."""
    conn = _open(request)
    try:
        old = SetupState.model_validate_json(setup["state_json"])
        session, ctx, _ = _setup_context(request, conn, setup["prescription_id"])
        turn = current_turn(old, session, ctx)
    finally:
        conn.close()
    turn = turn.model_copy(update={"say": [line(phrase_id, old.lang, ctx)]})
    out = _turn_out(call_id, turn, setup["version"])
    return {**out.model_dump(), "heard": None, "voice": "demo" if phrase_id == "voice_demo" else "failed"}


@router.post("/api/calls/{call_id}/setup-voice", response_model=None)
async def setup_voice(call_id: int, request: Request, response: Response) -> dict[str, Any]:
    """The patient held the mic on the setup call (see _setup_voice). Every 200 response carries a Server-Timing header
    with the speech-to-text and the total time in milliseconds, like dose-voice (D-P7): durations only, never a word."""
    started = perf_counter()
    timing = {"stt": 0.0}
    result = await _setup_voice(call_id, request, timing)
    total = (perf_counter() - started) * 1000
    response.headers["Server-Timing"] = f"stt;dur={timing['stt']:.1f}, total;dur={total:.1f}"
    return result


async def _setup_voice(call_id: int, request: Request, timing: dict[str, float]) -> dict[str, Any]:
    """The patient held the mic on the setup call. The audio lives in memory only; the transcript is returned once as
    `heard` and is never written anywhere (T-02.1-16). With no key Nadi says plainly that voice is not available and
    nothing changes. The guards and their order are those of the test call's reply-voice (T-02.1-15).

    A warning word is checked first on every spoken reply (D-04, SAFE-01): the 108 line is said and the caregiver is
    alerted, and then either the same question is asked again with nothing changed, or, when the same reply also asks to
    stop calling, the call ends as Not now with the 108 line in front (D-P6)."""
    state = request.app.state
    if _declared_length(request) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Audio is larger than 2 MB.")

    # Check the call before parsing the body, so a ringing or ended call never reads audio.
    conn = _open(request)
    try:
        call, setup = _active_setup_call(request, conn, call_id)
        language = call["language"]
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

    if setup["version"] != expected_version:  # a stale turn is refused before the audio is sent anywhere
        del audio
        raise HTTPException(status_code=409, detail=rx.STALE_MESSAGE)
    heard: str | None = None
    unavailable = False
    stt_started = perf_counter()
    try:
        # No keyterms: a setup answer is yes, no or a clock time and no brand is named before the patient's yes, so the
        # medicine names could only pull a short "haan" towards "Pan" (the stt_answer module explains the language hint).
        transcript = await transcribe_answer(
            state.providers.stt, audio, route="setup-voice", lang=language, file_name=f"rec.{ext}", content_type=mime
        )
        if transcript is None:
            unavailable = True  # no speech-to-text without a key: say so, never invent a transcript
        else:
            heard = transcript.text.strip()
            debug_trace.trace("setup_voice", call_id=call_id, lang=language, transcript=heard)
            debug_trace.note(heard=heard, lang=language)
    except (SarvamError, ProviderUnavailable) as exc:
        log.warning("setup voice not transcribed status=%s", getattr(exc, "status", type(exc).__name__))
    finally:
        timing["stt"] = (perf_counter() - stt_started) * 1000
        del audio  # in memory only; nothing was ever written

    if unavailable or heard is None or len(heard) > MAX_ANSWER_CHARS:
        # Not transcribed (or not something an answer can be): nothing is acted on.
        return _voice_note_turn(request, call_id, setup, "voice_demo" if unavailable else "voice_failed")

    conn = _open(request)
    try:
        _call, setup = _active_setup_call(request, conn, call_id)  # the call may have ended while it was transcribed
        if setup["version"] != expected_version:
            raise HTTPException(status_code=409, detail=rx.STALE_MESSAGE)
        old = SetupState.model_validate_json(setup["state_json"])
        session, ctx, patient = _setup_context(request, conn, setup["prescription_id"])
        warned = find_warning(heard, ctx.ref) is not None
        if warned and not _says_stop(heard, ctx):
            # A warning sign and nothing to act on: the 108 line, the caregiver's alert, and the same question once
            # more. The setup state and its version do not change (D-04, SAFE-01).
            now_iso = state.clock.now().isoformat(timespec="microseconds")
            turn = current_turn(old, session, ctx)
            lead = emergency.warning_line(conn, patient, old.lang)  # the calm line that alerts the caregiver, or None
            turn = turn.model_copy(update={"say": [lead or line("call_warning", old.lang, ctx), *turn.say]})
            _call_turn_rows(conn, call_id, turn.say, "warning", None, now_iso, "stt")
            events = raise_warning(conn, ctx.ref, patient, now_iso)
            events += emergency.start(conn, patient, state.clock.now(), call_id=call_id, source="setup_call", alert_events=events, quote=heard, quote_lang=old.lang)
            conn.commit()
            for event_type, data in events:
                state.bus.publish(event_type, data)
            state.bus.publish("setup.changed", {"prescription_id": old.prescription_id})
            out = _turn_out(call_id, turn, setup["version"])
            await rx._voice(request, out.say)
            return {**out.model_dump(), "heard": heard, "voice": "ok"}
        answered = None
        if old.step == "doubt":
            new, answered, turn = apply_doubt_text(old, heard, session, ctx)
            may_ask_llm = False
        else:
            new, turn, may_ask_llm = apply_text(old, heard, session, ctx)
        # The meaning only (yes, unclear, time:HH:MM...), the same label the call log stores; never the words.
        doubt_answered = answered is not None and answered is not session
        log.info("setup-voice read step=%s intent=%s unclear=%d", old.step, _meaning_label(old, new, doubt_answered), new.unclear)
        if may_ask_llm and state.providers.llm.live:
            proposal = await _propose_meal_time(request, heard, old, patient, ctx)
            if proposal is not None:
                new, turn = proposal
        events = []
        if warned:
            # Warning and a stop phrase in one reply: the 108 line first, then the Not now ending (D-04, then D-P6).
            # The alert is written in the same transaction as the end of the call, which commits it.
            now_iso = state.clock.now().isoformat(timespec="microseconds")
            lead = emergency.warning_line(conn, patient, old.lang)
            turn = turn.model_copy(update={"say": [lead or line("call_warning", old.lang, ctx), *turn.say]})
            events = raise_warning(conn, ctx.ref, patient, now_iso)
            events += emergency.start(conn, patient, state.clock.now(), call_id=call_id, source="setup_call", alert_events=events, quote=heard, quote_lang=old.lang)
        out = _apply_setup_step(
            request, conn, call_id, old, new, turn, expected_version, (_meaning_label(old, new, doubt_answered), "stt", None),
            session, ctx, patient, answered,
        )
        for event_type, data in events:
            state.bus.publish(event_type, data)
    finally:
        conn.close()
    await rx._voice(request, out.say)
    return {**out.model_dump(), "heard": heard, "voice": "ok"}


async def _propose_meal_time(
    request: Request, heard: str, old: SetupState, patient: dict, ctx: Ctx
) -> tuple[SetupState, SetupTurn] | None:
    """Live mode only (D-10): ask the scrubbed model for the time of a meal answer the parser could not read.

    Only providers.llm is used (ScrubbedLLM: names and phones are redacted and 8+ digit runs refused, SAFE-02), only at a
    meal question, never for a yes, no or not now. What comes back is untrusted and is never applied: a valid time
    becomes a question, 'Did you say 8:15?', that only the patient's yes or tap accepts. Any problem is the normal
    unclear path (None). Nothing here logs the utterance or the model's answer.
    """
    meal = MEALS[old.meal_index]
    try:
        raw = await asyncio.wait_for(
            request.app.state.providers.llm.classify_json(
                system=MEAL_TIME_SYSTEM,
                text=f"Meal: {meal}. The person said: {heard}",
                schema=MEAL_TIME_SCHEMA,
                redact=[patient.get(key) or "" for key in ("name", "caregiver_name", "phone", "caregiver_phone")],
            ),
            LLM_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # timeout, refused, HTTP error, non-JSON: all mean "not understood"
        log.info("meal-time fallback unavailable: %s", type(exc).__name__)
        return None
    return propose_time_turn(old, raw, ctx)


def _meaning_label(old: SetupState, new: SetupState, doubt_answered: bool = False) -> str:
    """What the spoken answer meant, for the call log: yes, no, not_now, time:HH:MM, unclear or repeat (never the words)."""
    if new.outcome == "agreed" or (old.step == "consent" and new.step in ("doubt", "meal")):
        return "yes"
    if doubt_answered:
        return "doubt_answered"
    if new.outcome == "not_now":
        return "not_now"
    if new.meals != old.meals:
        return "time:" + next(v for k, v in new.meals.items() if old.meals.get(k) != v)
    if new.pending_time is not None and new.pending_time != old.pending_time:
        return "time_proposed"  # the live model proposed a time; it waits for the patient's yes
    return "unclear" if new.unclear > old.unclear else "repeat"


# -- what the caregiver's dashboard shows about the setup call -------------------------------------------------


def _at_label(moment: str | None) -> str | None:
    try:
        return format_ist(datetime.fromisoformat(moment)) if moment else None
    except ValueError:
        return None


def setup_status(conn: sqlite3.Connection) -> dict[str, Any]:
    """{status, label, at_label, alert, calls_stopped} from the newest chat prescription and its newest setup call.

    Wording says only what happened on the phone: it never claims reminders have begun or that a call is scheduled.
    The alert is the newest stop_calls alert while calls are stopped (a stop the patient asked for on a dose or test
    call, D-P1); the setup call itself never stops calls (D-P6), so no status here says the patient said no.
    """
    stopped = calls_stopped(conn) is not None
    alerts = [a for a in recent_alerts(conn, 5) if a["kind"] == "stop_calls"]
    alert = (
        {"message": alerts[0]["message"], "at_label": _at_label(alerts[0]["created_at"])} if alerts and stopped else None
    )
    out: dict[str, Any] = {"status": "none", "label": "No setup call yet", "at_label": None, "alert": alert, "calls_stopped": stopped}
    patient = get_patient(conn)
    row = _newest_chat_row(conn)
    if patient is None or row is None:
        return out
    session = store.load_session(conn, row["id"])
    if session is None or session.mode != "chat":
        return out
    name = patient["name"]
    setup = _latest_setup(conn, row["id"])
    if setup is None:
        out.update(status="chatting", label="The prescription is being checked in the chat")
        return out
    outcome = setup["state"].outcome
    if setup["call_state"] in ("ringing", "active"):
        out.update(status="calling", label=f"Nadi is calling {name}", at_label=_at_label(setup["call_at"]))
    elif setup["call_outcome"] == "setup_failed":
        out.update(
            status="setup_failed",
            label=f"{name} said yes, but Nadi could not save the schedule. Nothing is saved.",
            at_label=_at_label(setup["call_ended_at"]),
        )
    elif outcome == "agreed":
        out.update(status="agreed", label=f"{name} said yes. The schedule is saved.", at_label=_at_label(setup["call_ended_at"]))
    elif outcome == "not_now":
        out.update(status="not_now", label=f"{name} asked to be called another time. Nothing is saved.", at_label=_at_label(setup["call_ended_at"]))
    elif setup["call_outcome"] in ("no_answer", "abandoned", "declined"):
        out.update(status="no_answer", label=f"{name} did not take the call. Nothing is saved.", at_label=_at_label(setup["call_ended_at"]))
    else:
        out.update(status="chatting", label="The prescription is being checked in the chat")
    return out


@router.get("/api/setup/status")
def get_setup_status(request: Request) -> dict[str, Any]:
    """The Setup call card. Not behind the caregiver-view consent: it reports the patient's answer about calls, not
    dose adherence, and the caregiver must always see a stop the patient asked for (D-P1)."""
    state = request.app.state
    conn = _open(request)
    try:
        expire_ringing(conn, state.bus, state.clock.now())
        return setup_status(conn)
    finally:
        conn.close()
