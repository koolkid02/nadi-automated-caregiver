"""The patient's one-thread screen (Phase 3.1): GET /app is the page, GET /api/app/state is what it draws.

Reads, never writes. The 02.1 chat is built for the caregiver ("{patient} said yes", "Plan for {patient}"), so its
lines about the patient never reach this screen: only the sender's bubble and the doubt questions are kept, and every
other line is a fixed patient-voiced template ("app_*" phrases). Bubble audio is a lookup of committed or cached
files only; a state read never calls text-to-speech (it would be a paid call on a GET).
"""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse

from app.api.calls import _open, _ref
from app.api.chat import chat_view
from app.calls import plan_view
from app.calls.dose_store import meal_times
from app.clock import IST
from app.db.repo import get_patient
from app.refdata.loader import ReferenceData, phrase
from app.rx.readback import fill
from app.rx.store import active_medicines
from app.speech import resolve_audio_url
from app.voice import VoiceConfig, load_voice_config

router = APIRouter()

_WEB = Path(__file__).resolve().parent.parent / "web"


@router.get("/app", include_in_schema=False)
def patient_page() -> FileResponse:
    return FileResponse(_WEB / "patient.html", media_type="text/html")


def _bubble(message_id: str, who: str, kind: str, text: str, lang: str, label: str | None = None) -> dict[str, Any]:
    return {"id": message_id, "who": who, "kind": kind, "text": text, "lang": lang, "label": label, "audio_url": None}


def _is_doubt(message_id: str) -> bool:
    """A doubt line's id is "{rx}:{version}:{phrase_id}:{hash}": its second segment is all digits."""
    parts = message_id.split(":")
    return len(parts) >= 3 and parts[1].isdigit()


def _patient_line(ref: ReferenceData, lang: str, phrase_id: str, message_id: str) -> dict[str, Any]:
    return _bubble(message_id, "nadi", "text", fill(phrase(ref, lang, phrase_id)), lang)


def _call_suffix(dropped: list[dict[str, Any]], stage_word: str) -> str | None:
    """The call id of the dropped chat line "{rx}:{stage_word}:{call_id}", or None."""
    for message in dropped:
        parts = message["id"].split(":")
        if len(parts) == 3 and parts[1] == stage_word:
            return parts[2]
    return None


def patient_thread(
    chat: dict[str, Any],
    patient: dict[str, Any],
    ref: ReferenceData,
    *,
    before: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    after: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
) -> list[dict[str, Any]]:
    """The thread the patient sees, built from the chat view of the caregiver (pure: no database, no network).

    The order is the sender's line (and any doubt line), `before`, the line of the chat's stage, then `after`. There is no
    greeting: the thread starts empty (quick-call-doubts), and the doubts are asked on the setup call, not here.
    """
    lang = patient["language"]
    thread: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    for message in chat["messages"]:
        if message["id"].endswith(":sent"):
            thread.append(_bubble(message["id"], "sender", "sent", message["text"], message["lang"], message.get("label")))
        elif _is_doubt(message["id"]):
            thread.append(_bubble(message["id"], "nadi", "text", message["text"], message["lang"]))
        else:
            dropped.append(message)

    thread.extend(before)
    stage = chat["stage"]
    rx_id = chat["prescription_id"]
    if stage == "calling":
        call_id = _call_suffix(dropped, "calling")
        if call_id is not None:
            thread.append(_patient_line(ref, lang, "app_calling", f"{rx_id}:app_calling:{call_id}"))
    elif stage == "ready":
        if any(m["id"].endswith(":consent") for m in dropped):
            thread.append(_patient_line(ref, lang, "app_no_consent", f"{rx_id}:app_no_consent"))
        else:
            thread.append(_patient_line(ref, lang, "app_ready", f"{rx_id}:app_ready:{chat['version']}"))
    elif stage in ("not_now", "no_answer"):
        call_id = _call_suffix(dropped, stage)
        if call_id is not None:
            phrase_id = "app_not_now" if stage == "not_now" else "app_no_answer"
            thread.append(_patient_line(ref, lang, phrase_id, f"{rx_id}:{phrase_id}:{call_id}"))
    elif stage == "stopped":
        thread.append(_patient_line(ref, lang, "app_stopped", f"{rx_id}:app_stopped"))
    elif stage == "agreed":
        thread.append(_patient_line(ref, lang, "app_saved", f"{rx_id}:app_saved"))
    thread.extend(after)
    return thread


def _local(created_at: str) -> datetime:
    """A stored UTC ISO string as an aware time (a naive value is UTC); shown in IST by plan_view."""
    parsed = datetime.fromisoformat(created_at)
    return (parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)).astimezone(IST)


def _summary(call_id: int, text: str, lang: str) -> dict[str, Any]:
    return _bubble(f"call:{call_id}", "nadi", "summary", text, lang)


def _setup_summaries(conn: sqlite3.Connection, rx_id: str, lang: str, ref: ReferenceData) -> list[dict[str, Any]]:
    """One line per ended setup call of this prescription (a Yes gives none: the saved line and the plan report it)."""
    found = []
    for row in conn.execute(
        "SELECT calls.id, calls.created_at, calls.outcome FROM calls JOIN setup_calls ON setup_calls.call_id = calls.id "
        "WHERE setup_calls.prescription_id = ? AND calls.state = 'ended' AND calls.outcome IS NOT NULL "
        "ORDER BY calls.id",
        (rx_id,),
    ):
        text = plan_view.summary_text("setup", row["outcome"], _local(row["created_at"]), [], lang, ref)
        if text is not None:
            found.append(_summary(row["id"], text, lang))
    return found


def _plan_bubbles(
    rows: list[dict[str, Any]], meals: dict[str, str], now: datetime, rx_id: str, lang: str, ref: ReferenceData
) -> list[dict[str, Any]]:
    """The plan and the invitation, from the saved schedule: what will ring from now on."""
    groups = plan_view.daily_plan(plan_view.upcoming_groups(rows, meals, now))
    sos, unsupported = plan_view.special_names(rows)
    if groups:
        example = groups[0].items[0].name
    elif sos:
        example = sos[0]
    else:
        example = rows[0]["matched_brand"] or rows[0]["brand"]
    plan = _bubble(f"{rx_id}:app_plan", "nadi", "plan", plan_view.plan_message(groups, sos, unsupported, lang, ref), lang)
    invite = _bubble(f"{rx_id}:app_invite", "nadi", "invite", plan_view.invite_text(example, lang, ref), lang)
    return [plan, invite]


def _call_summaries(conn: sqlite3.Connection, lang: str, ref: ReferenceData) -> list[dict[str, Any]]:
    """One line per ended dose call (the last 30), from the call's outcome and its own dose slot's medicine names.

    Never reads call_turns: what the patient said is not an input.
    """
    found = []
    for row in conn.execute(
        "SELECT calls.id, calls.created_at, calls.outcome, dose_slots.items_json FROM calls "
        "LEFT JOIN dose_slots ON dose_slots.id = calls.group_id "
        "WHERE calls.kind = 'dose' AND calls.state = 'ended' AND calls.outcome IS NOT NULL "
        "ORDER BY calls.id DESC LIMIT 30"
    ):
        names = [item["name"] for item in json.loads(row["items_json"])] if row["items_json"] else []
        text = plan_view.summary_text("dose", row["outcome"], _local(row["created_at"]), names, lang, ref)
        if text is not None:
            found.append(_summary(row["id"], text, lang))
    found.reverse()
    return found


def patient_replies(chat: dict[str, Any], patient: dict[str, Any], ref: ReferenceData) -> list[dict[str, Any]]:
    """The chat's quick replies; the call button is worded for the patient ("Call me now")."""
    lang = patient["language"]
    replies = []
    for reply in chat["quick_replies"]:
        if reply["kind"] == "call":
            phrase_id = "chat_ui_call_me" if reply["label"] == "Call now" else "chat_ui_call_me_again"
            reply = {**reply, "label": phrase(ref, lang, phrase_id)}
        replies.append(reply)
    return replies


def _voice_config(request: Request) -> VoiceConfig | None:
    try:
        return load_voice_config(request.app.state.settings.nadi_data_dir)
    except (OSError, ValueError):
        return None


@router.get("/api/app/state")
async def app_state(request: Request, response: Response) -> dict[str, Any]:
    """The patient's thread, rebuilt from the database: {patient, stage, prescription_id, version, messages, quick_replies, call}."""
    response.headers["Cache-Control"] = "no-store"
    ref = _ref(request)
    conn = _open(request)
    try:
        patient = get_patient(conn)
        if patient is None:
            return {
                "patient": None,
                "stage": "no_profile",
                "prescription_id": None,
                "version": None,
                "messages": [],
                "quick_replies": [],
                "call": None,
            }
        chat = chat_view(request, conn)
        who = {"name": patient["name"], "language": patient["language"]}
        lang = patient["language"]
        before = _setup_summaries(conn, chat["prescription_id"], lang, ref) if chat["prescription_id"] else []
        after: list[dict[str, Any]] = []
        if chat["stage"] == "agreed":
            rows = active_medicines(conn, 1)
            if rows:
                now = request.app.state.clock.now()
                after.extend(_plan_bubbles(rows, meal_times(patient), now, chat["prescription_id"], lang, ref))
        after.extend(_call_summaries(conn, lang, ref))
        messages = patient_thread(chat, who, ref, before=before, after=after)
        replies = patient_replies(chat, who, ref)
    finally:
        conn.close()
    voice = _voice_config(request)
    if voice is not None:
        settings = request.app.state.settings
        for message in messages:
            if message["who"] == "nadi" and message["kind"] in ("text", "plan", "invite"):
                # tts=None: a committed or cached file, else None. A read never synthesises.
                message["audio_url"] = await resolve_audio_url(
                    message["text"], message["lang"], settings=settings, voice=voice, tts=None
                )
    return {
        "patient": who,
        "stage": chat["stage"],
        "prescription_id": chat["prescription_id"],
        "version": chat["version"],
        "messages": messages,
        "quick_replies": replies,
        "call": chat["call"],
    }
