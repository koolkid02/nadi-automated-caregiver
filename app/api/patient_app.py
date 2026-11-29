"""The patient's one-thread screen (Phase 3.1): GET /app is the page, GET /api/app/state is what it draws.

Reads, never writes. The 02.1 chat is built for the caregiver ("{patient} said yes", "Plan for {patient}"), so its
lines about the patient never reach this screen: only the sender's bubble and the doubt questions are kept, and every
other line is a fixed patient-voiced template ("app_*" phrases). Bubble audio is a lookup of committed or cached
files only; a state read never calls text-to-speech (it would be a paid call on a GET).
"""

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse

from app.api.calls import _open, _ref
from app.api.chat import chat_view
from app.db.repo import get_patient
from app.refdata.loader import ReferenceData, phrase
from app.rx.readback import fill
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


def patient_thread(chat: dict[str, Any], patient: dict[str, Any], ref: ReferenceData) -> list[dict[str, Any]]:
    """The thread the patient sees, built from the chat view of the caregiver (pure: no database, no network)."""
    lang = patient["language"]
    thread = [
        _bubble("greeting", "nadi", "text", fill(phrase(ref, lang, "app_greeting"), name=patient["name"]), lang)
    ]
    dropped: list[dict[str, Any]] = []
    for message in chat["messages"]:
        if message["id"].endswith(":sent"):
            thread.append(_bubble(message["id"], "sender", "sent", message["text"], message["lang"], message.get("label")))
        elif _is_doubt(message["id"]):
            thread.append(_bubble(message["id"], "nadi", "text", message["text"], message["lang"]))
        else:
            dropped.append(message)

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
    return thread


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
        messages = patient_thread(chat, who, ref)
        replies = patient_replies(chat, who, ref)
    finally:
        conn.close()
    voice = _voice_config(request)
    if voice is not None:
        settings = request.app.state.settings
        for message in messages:
            if message["who"] == "nadi" and message["kind"] == "text":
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
