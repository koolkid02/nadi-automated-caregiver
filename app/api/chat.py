"""The chat on the patient's phone and the setup call it leads to (Phase 2.1, plan 02): routes and the Yes effect.

The reducer (app.rx.machine) and the setup script (app.calls.setup) are pure; this module is the thin shell. A demo
sample goes into the chat, the sender answers only the doubtful items by tap, and when none is open Nadi places a
setup call (calls.kind setup) to the simulated phone, only for a saved profile that has call consent (PROF-03, T-02.1-21).
On the call the patient answers by tap; the patient's Yes saves the meal times and the schedule, then deletes the photo
copy, in that order: commit first, unlink second (D-09, RX-05).

Chat lines are text only and never voiced (D-02). A line's id is stable (version, phrase, hash of the text), so a page
that adds only unseen ids shows each line once however it was fetched. Every id and option the page sends is checked
before it is used: the prescription id before any SQL, the option against what the step offered (422), the state
version before anything is saved (409) (T-02.1-01).
"""

import hashlib
import logging
import sqlite3
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api import rx
from app.api.rx import AnswerIn
from app.calls.orchestrator import end_call, expire_ringing
from app.calls.setup import (
    SETUP_KIND,
    MEALS,
    SetupState,
    SetupTurn,
    apply_choice,
    ctx_with_meals,
    current_turn,
    plan_message,
)
from app.calls.turns import Say, TurnOut
from app.db.connection import connect
from app.db.repo import get_patient
from app.refdata.loader import phrase
from app.rx import store
from app.rx.machine import FinaliseError, InvalidInput, finalise_rows
from app.rx.model import Ctx, RxTurn, Session
from app.rx.readback import line
from app.samples import UnknownSampleError, sample_label

log = logging.getLogger("nadi")

router = APIRouter()

MAX_OPTION_CHARS = 40
SAVE_FAILED = "The schedule could not be saved. The prescription is still waiting."
BAD_STATE = "This prescription is not waiting for the setup call"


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


def _call_turn_rows(conn: sqlite3.Connection, call_id: int, says: list[Say], option_id: str, label: str, now_iso: str) -> None:
    """One patient row (the tap) and one nadi row (what Nadi said back); text is a template or an option label only."""
    seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM call_turns WHERE call_id = ?", (call_id,)).fetchone()[0]
    conn.execute(
        "INSERT INTO call_turns (call_id, seq, speaker, intent, intent_source, text, created_at) "
        "VALUES (?, ?, 'patient', ?, 'tap', ?, ?)",
        (call_id, seq, option_id, label, now_iso),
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

    Checks in order: a saved profile (409), call consent (no_consent), a setup call already open for this prescription
    (already), another call ringing or active (busy). Only then does it insert the calls row (kind setup, ringing) and
    the setup_calls row, commit, and ring the simulated phone.
    """
    state = request.app.state
    conn = _open(request)
    try:
        patient = rx._patient(conn)
        row = rx._row(conn, rx_id)
        session = store.load_session(conn, rx_id)
        if row["status"] != "confirming" or session is None or session.mode != "chat" or session.awaiting.kind != "summary":
            raise HTTPException(status_code=409, detail=BAD_STATE)
        now = state.clock.now()
        expire_ringing(conn, state.bus, now)
        refused = {"placed": False, "call_id": None}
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
    }


def _newest_chat_row(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM prescriptions WHERE patient_id = 1 AND status IN ('confirming', 'confirmed') "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1"
    ).fetchone()


def _latest_setup(conn: sqlite3.Connection, rx_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT sc.call_id, sc.state_json, c.state AS call_state FROM setup_calls sc JOIN calls c ON c.id = sc.call_id "
        "WHERE sc.prescription_id = ? ORDER BY sc.call_id DESC LIMIT 1",
        (rx_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "call_id": row["call_id"],
        "call_state": row["call_state"],
        "state": SetupState.model_validate_json(row["state_json"]),
    }


def chat_view(
    request: Request,
    conn: sqlite3.Connection,
    rx_id: str | None = None,
    *,
    say: list[Say] | None = None,
    call: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The chat as the page draws it, rebuilt from the database (a reload gives the same chat as a live walk).

    `say` is the turn just produced, shown instead of the rebuilt current question; `call` is a placement result. Neither
    changes anything stored. Read only: nothing here writes, so a reload never moves the version.
    """
    state = request.app.state
    expire_ringing(conn, state.bus, state.clock.now())
    row = rx._row(conn, rx_id) if rx_id is not None else _newest_chat_row(conn)
    if row is None:
        return _empty(request, conn)
    rx_id = row["id"]
    session = store.load_session(conn, rx_id)
    patient = get_patient(conn)
    if session is None or patient is None or session.mode != "chat" or row["status"] not in ("confirming", "confirmed"):
        return _empty(request, conn)
    ctx = rx.build_ctx(request, patient)
    version = row["version"]
    lang = session.lang
    name = patient["name"]
    setup = _latest_setup(conn, rx_id)
    open_call = setup is not None and setup["call_state"] in ("ringing", "active")
    meals_told = setup is not None and len(setup["state"].meals) == len(MEALS)
    plan_text = (
        plan_message(session, ctx_with_meals(setup["state"], ctx), name) if meals_told and setup is not None else None
    )

    sender_text = "Prescription sent"
    if session.sample_id:
        try:
            sender_text = f"Sample prescription: {sample_label(session.sample_id)}"
        except UnknownSampleError:
            pass
    messages = [_msg(f"{rx_id}:sent", sender_text, lang, who="sender", label=session.provenance_line or None)]
    quick: list[dict[str, Any]] = []
    call_info = call

    if row["status"] == "confirmed":
        agreed = setup is not None and setup["state"].outcome == "agreed"
        if not agreed:
            return _empty(request, conn)
        stage = "agreed"
    elif session.awaiting.kind != "summary":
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
        stage = "calling" if open_call else "ready"
        if say:
            messages += _says(rx_id, version, say)

    if stage != "doubts":
        messages.append(_msg(f"{rx_id}:clear", line("chat_all_clear", lang, ctx).text, lang))
        if setup is not None:
            calling = line("chat_calling", lang, ctx, patient=name).text
            messages.append(_msg(f"{rx_id}:calling:{setup['call_id']}", calling, lang))
        if plan_text is not None:
            messages.append(_msg(f"{rx_id}:plan", plan_text, lang))
        if stage == "agreed":
            messages.append(_msg(f"{rx_id}:agreed", line("chat_agreed", lang, ctx, patient=name).text, lang))
        if stage == "ready":
            reason = call["reason"] if call else None
            if setup is None and not patient["consent_calls"]:
                reason = reason or "no_consent"
            if reason == "no_consent":
                messages.append(_msg(f"{rx_id}:consent", line("chat_needs_consent", lang, ctx, patient=name).text, lang))
            if reason == "busy":
                messages.append(_msg(f"{rx_id}:busy:{version}", line("chat_busy", lang, ctx).text, lang))
            quick.append({"kind": "call", "id": "call", "label": "Call now", "medicine_id": None})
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


async def _after_turn(request: Request, turn: RxTurn) -> dict[str, Any]:
    """The chat after a turn: when nothing is left to ask, Nadi places the setup call."""
    call = await place_setup_call(request, turn.prescription_id) if turn.status == "summary" else None
    return _chat_response(request, turn.prescription_id, say=turn.say, call=call)


@router.post("/api/chat/sample/{sample_id}")
async def chat_sample(sample_id: str, request: Request) -> dict[str, Any]:
    """The sender taps a demo sample: it opens in the chat (it keeps its hand-written fixture label)."""
    _, _, turn, _ = rx.start_sample_session(sample_id, request, mode="chat")
    return await _after_turn(request, turn)


@router.post("/api/chat/{rx_id}/answer")
async def chat_answer(rx_id: str, body: AnswerIn, request: Request) -> dict[str, Any]:
    rx_id = rx._check(rx_id)
    _require_chat(request, rx_id)
    turn = await rx.answer_turn(request, rx_id, body, voiced=False)
    return await _after_turn(request, turn)


@router.post("/api/chat/{rx_id}/call")
async def chat_call(rx_id: str, request: Request) -> dict[str, Any]:
    """Call now: place the setup call on request (the same checks as after the last doubt)."""
    rx_id = rx._check(rx_id)
    _require_chat(request, rx_id)
    call = await place_setup_call(request, rx_id)
    return _chat_response(request, rx_id, call=call)


@router.get("/api/chat/state")
def chat_state(request: Request) -> dict[str, Any]:
    """The chat rebuilt after a reload from the newest chat-mode prescription."""
    return _chat_response(request, None)


# -- the patient's taps on the setup call ---------------------------------------------------


class SetupReplyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    option_id: str = Field(max_length=MAX_OPTION_CHARS)
    expected_version: int


@router.post("/api/calls/{call_id}/setup-reply")
async def setup_reply(call_id: int, body: SetupReplyIn, request: Request) -> TurnOut:
    state = request.app.state
    conn = _open(request)
    try:
        now = state.clock.now()
        expire_ringing(conn, state.bus, now)
        call = conn.execute("SELECT * FROM calls WHERE id = ?", (call_id,)).fetchone()
        if call is None:
            raise HTTPException(status_code=404, detail="call not found")
        if call["kind"] != SETUP_KIND or call["state"] != "active":
            raise HTTPException(status_code=409, detail="This is not an active setup call")
        setup = _setup_row(conn, call_id)
        if setup is None:
            raise HTTPException(status_code=409, detail="This is not an active setup call")
        if setup["version"] != body.expected_version:
            raise HTTPException(status_code=409, detail=rx.STALE_MESSAGE)
        rx_id = setup["prescription_id"]
        old = SetupState.model_validate_json(setup["state_json"])
        session, ctx, _ = _setup_context(request, conn, rx_id)
        offered = {option.id: option.label for option in current_turn(old, session, ctx).options}
        try:
            new, turn = apply_choice(old, body.option_id, session, ctx)
        except InvalidInput as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        now_iso = now.isoformat(timespec="microseconds")
        if not _save_setup(conn, call_id, new, body.expected_version, now_iso):
            conn.rollback()
            raise HTTPException(status_code=409, detail=rx.STALE_MESSAGE)
        version = body.expected_version + 1
        events: list[tuple[str, dict[str, Any]]] = []
        photo_to_delete = False
        if new.outcome == "agreed":
            # The Yes: the schedule first (one transaction of its own, which also commits the saved call state), then
            # the patient's meal times, then the end of the call, then the photo copy (commit first, unlink second).
            try:
                rows = finalise_rows(session, ctx_with_meals(new, ctx))
                store.finalise(conn, rx_id, rows, now_iso)
            except (FinaliseError, store.RxStoreError) as exc:
                log.warning("setup call could not save the schedule: %s", type(exc).__name__)
                conn.execute("UPDATE setup_calls SET outcome = 'setup_failed' WHERE call_id = ?", (call_id,))
                end_call(conn, call_id, "setup_failed", now, ("active",))
                conn.commit()
                state.bus.publish("call.ended", {"call_id": call_id, "outcome": "setup_failed"})
                state.bus.publish("setup.changed", {"prescription_id": rx_id})
                raise HTTPException(status_code=409, detail=SAVE_FAILED) from None
            conn.execute(
                "UPDATE patients SET breakfast = ?, lunch = ?, dinner = ?, bedtime = ?, updated_at = ? WHERE id = 1",
                (*(new.meals[meal] for meal in MEALS), now_iso),
            )
            photo_to_delete = True
            events.append(("schedule.changed", {"prescription_id": rx_id}))
        _call_turn_rows(conn, call_id, turn.say, body.option_id, offered.get(body.option_id, body.option_id), now_iso)
        if turn.ended:
            end_call(conn, call_id, new.outcome or "ended", now, ("active",))
            events.append(("call.ended", {"call_id": call_id, "outcome": new.outcome}))
        conn.commit()
        for event_type, data in events:
            state.bus.publish(event_type, data)
        state.bus.publish("setup.changed", {"prescription_id": rx_id})
        if photo_to_delete:
            try:
                store.delete_photo(conn, state.settings, rx_id, now_iso)
            except OSError as exc:
                # The janitor sweeps any file no open prescription references, so a failed unlink is retried at startup.
                log.warning("photo copy not deleted after the setup call: %s", type(exc).__name__)
    finally:
        conn.close()
    out = _turn_out(call_id, turn, version)
    await rx._voice(request, out.say)
    return out
