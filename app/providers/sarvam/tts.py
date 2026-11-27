"""Sarvam Bulbul text-to-speech: POST /text-to-speech.

The response is {request_id, audios: [base64, ...]}; every item is decoded and
concatenated in order. `enable_preprocessing` is deliberately not sent: it is
not supported on bulbul:v3 (pitfall P10).
"""

import base64
import binascii

from app.providers.sarvam.client import SarvamClient, SarvamError

TTS_PATH = "/text-to-speech"
MAX_TEXT_CHARS = 2500


class SarvamTTS:
    def __init__(self, client: SarvamClient) -> None:
        self._client = client

    async def synthesize(
        self,
        text: str,
        *,
        lang_code: str,
        speaker: str,
        model: str,
        pace: float,
        codec: str = "mp3",
    ) -> bytes:
        if len(text) > MAX_TEXT_CHARS:
            raise ValueError(f"text is {len(text)} characters; Bulbul accepts at most {MAX_TEXT_CHARS}")
        body = {
            "text": text,
            "language_code": lang_code,
            "speaker": speaker,
            "model": model,
            "pace": pace,
            "output_audio_codec": codec,
        }
        response = await self._client.request("POST", TTS_PATH, json=body)
        try:
            payload = response.json()
            audios = payload.get("audios") if isinstance(payload, dict) else None
            chunks = [base64.b64decode(item, validate=True) for item in (audios or [])]
        except (ValueError, binascii.Error, TypeError):
            raise SarvamError(response.status_code, "bad_response", "TTS response was not valid audio JSON") from None
        audio = b"".join(chunks)
        if not audio:
            raise SarvamError(response.status_code, "empty_audio", "TTS response held no audio")
        return audio
