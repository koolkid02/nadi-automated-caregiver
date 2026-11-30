"""Sarvam Saaras speech-to-text: POST /speech-to-text (multipart).

`mode=codemix` keeps English brand names in Latin script so they can match
drugs.csv. `keyterms` biases recognition toward the patient's brand names; it is
only honoured by saaras:v4, goes in ONE form field as a JSON array, and is
limited to 50 terms of at most 64 characters each (the deprecated `keyterm` and
`hotwords` fields are never sent).
"""

import json
import logging
import time
from dataclasses import dataclass

from app.providers.sarvam.client import SarvamClient, SarvamError, json_body

log = logging.getLogger("nadi")

STT_PATH = "/speech-to-text"
MAX_KEYTERMS = 50
MAX_KEYTERM_CHARS = 64


@dataclass(frozen=True)
class Transcript:
    text: str
    language_code: str | None
    request_id: str | None
    latency_ms: int


def _validate_keyterms(keyterms: list[str]) -> None:
    if len(keyterms) > MAX_KEYTERMS:
        raise ValueError(f"keyterms: {len(keyterms)} given, at most {MAX_KEYTERMS} allowed")
    for term in keyterms:
        if len(term) > MAX_KEYTERM_CHARS:
            raise ValueError(f"keyterms: a term is {len(term)} characters, at most {MAX_KEYTERM_CHARS} allowed")


def clean_keyterms(keyterms: list[str]) -> list[str]:
    """The terms as Saaras wants them: trimmed, no empty entry, no repeat (ignoring case), in the order given."""
    seen: set[str] = set()
    cleaned: list[str] = []
    for term in keyterms:
        text = " ".join(str(term).split())
        if text and text.casefold() not in seen:
            seen.add(text.casefold())
            cleaned.append(text)
    return cleaned


class SarvamSTT:
    def __init__(self, client: SarvamClient) -> None:
        self._client = client

    async def transcribe(
        self,
        audio: bytes,
        *,
        file_name: str,
        content_type: str,
        language_code: str,
        mode: str = "codemix",
        model: str = "saaras:v4",
        keyterms: list[str] | None = None,
    ) -> Transcript:
        data = {"model": model, "mode": mode, "language_code": language_code}
        terms = clean_keyterms(keyterms) if keyterms else []
        if terms:
            _validate_keyterms(terms)
            data["keyterms"] = json.dumps(terms, ensure_ascii=False)
        # MediaRecorder reports "audio/webm;codecs=opus"; send only the base type.
        base_type = content_type.split(";", 1)[0].strip()
        started = time.perf_counter()
        try:
            response = await self._client.request(
                "POST", STT_PATH, data=data, files={"file": (file_name, audio, base_type)}
            )
        except SarvamError as exc:
            # Saaras's own reason (a short sentence about the request), so a 400 can be told apart from a bad
            # recording. Never the audio, the keyterms or the transcript.
            log.warning(
                "saaras rejected the request status=%s code=%s message=%s mime=%s bytes=%d keyterms=%d",
                exc.status, exc.code, exc.message[:300], base_type, len(audio), len(terms),
            )
            raise
        latency_ms = round((time.perf_counter() - started) * 1000)
        body = json_body(response)
        body = body if isinstance(body, dict) else {}
        return Transcript(
            text=str(body.get("transcript") or ""),
            language_code=body.get("language_code"),
            request_id=body.get("request_id"),
            latency_ms=latency_ms,
        )
