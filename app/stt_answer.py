"""Speech-to-text for a patient's spoken answer on a call (setup-voice and dose-voice).

Two things live here so both routes behave the same:

* the language hint. A patient on an English profile may still answer "haan", and Saaras given en-IN for one short Hindi
  word can write something that is not a yes. English profiles therefore send `unknown` (Saaras detects the language;
  `mode=codemix` is unchanged); Hindi profiles keep hi-IN, where codemix already keeps English words in Latin script. If
  Saaras refuses `unknown` with a 400, the same audio is sent once more with the profile's own code.
* a safe diagnostic line per transcript: the length, the language Saaras returned and the script, never the words,
  unless the developer sets NADI_DEBUG_VOICE=1, which adds the first 40 characters (a temporary, local-only switch).
"""

import logging
import os
from typing import Any

from app.providers.sarvam.client import SarvamError
from app.voice import LANG_CODES

log = logging.getLogger("nadi")

STT_UNKNOWN = "unknown"
DEBUG_ENV = "NADI_DEBUG_VOICE"
DEBUG_HEAD_CHARS = 40


def stt_language_hint(lang: str) -> str:
    """The Saaras language_code for a patient's answer: `unknown` for English, hi-IN for Hindi."""
    return STT_UNKNOWN if lang == "en" else LANG_CODES[lang]


def script_of(text: str) -> str:
    """none (no letters or digits), devanagari, latin, mixed or other: how the transcript is written."""
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return "digits" if any(ch.isdigit() for ch in text) else "none"
    devanagari = sum(1 for ch in letters if "ऀ" <= ch <= "ॿ")
    latin = sum(1 for ch in letters if ch.isascii())
    if devanagari and latin:
        return "mixed"
    if devanagari == len(letters):
        return "devanagari"
    if latin == len(letters):
        return "latin"
    return "other"


def log_transcript(route: str, sent: str, returned: str | None, text: str, audio_bytes: int = 0, mime: str = "") -> None:
    """One line per transcript. Never the key, never the audio; the words only under NADI_DEBUG_VOICE=1, 40 characters.

    `bytes` and `mime` say what the browser uploaded: a few hundred bytes is an empty recording, and a normal size with
    chars=0 means Saaras accepted the clip and heard no words in it."""
    line = (
        f"stt {route} sent={sent} returned={returned} chars={len(text)} script={script_of(text)} "
        f"bytes={audio_bytes} mime={mime.split(';', 1)[0].strip()}"
    )
    if os.environ.get(DEBUG_ENV) == "1":
        line += f" head={text[:DEBUG_HEAD_CHARS]!r}"
    log.info(line)


async def transcribe_answer(
    stt: Any,
    audio: bytes,
    *,
    route: str,
    lang: str,
    file_name: str,
    content_type: str,
    keyterms: list[str] | None = None,
) -> Any:
    """Transcribe one spoken answer with the language hint above; the transcript, or None when there is no key."""
    sent = stt_language_hint(lang)
    try:
        transcript = await stt.transcribe(
            audio, file_name=file_name, content_type=content_type, language_code=sent, keyterms=keyterms or None
        )
    except SarvamError as exc:
        own = LANG_CODES[lang]
        if sent == own or exc.status != 400:
            raise
        log.warning("stt %s: %s was refused (status=400), sending the profile language %s", route, sent, own)
        sent = own
        transcript = await stt.transcribe(
            audio, file_name=file_name, content_type=content_type, language_code=sent, keyterms=keyterms or None
        )
    if transcript is not None:
        log_transcript(
            route, sent, getattr(transcript, "language_code", None), str(transcript.text or ""), len(audio), content_type
        )
    return transcript
