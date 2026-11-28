"""Live adapters: Sarvam Document AI, Saaras and Bulbul behind the provider Protocols.

Each call opens its own SarvamClient with the key from settings, so no client
holds the key between calls. `transport` is a test seam for httpx.MockTransport.
"""

import httpx

from app.config import Settings
from app.providers.base import ProviderUnavailable, VisionTimeout
from app.providers.sarvam.client import SarvamClient, SarvamError, quiet_http_logs
from app.providers.sarvam.docai import run_extract
from app.providers.sarvam.stt import SarvamSTT, Transcript
from app.providers.sarvam.tts import SarvamTTS
from app.speech import resolve_audio_url
from app.voice import VoiceConfig


class _SarvamBase:
    def __init__(self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        quiet_http_logs()
        self._key = settings.sarvam_api_key.strip()
        self._transport = transport

    def _client(self) -> SarvamClient:
        return SarvamClient(self._key, transport=self._transport)


class SarvamVisionProvider(_SarvamBase):
    name = "sarvam-docai"
    live = True

    async def extract(self, *, sample_id: str | None = None, image_bytes: bytes | None = None):
        # sample_id means nothing live: only real image bytes go to Document AI.
        if not image_bytes:
            raise ProviderUnavailable("Document AI needs the prescription photo")
        async with self._client() as client:
            outcome = await run_extract(client, image_bytes=image_bytes, file_name="prescription.jpg")
        if outcome.status in ("failed", "rejected"):
            # A job Document AI itself gave up on: a fast failure, retried once by the caller (D-18).
            raise SarvamError(0, f"job_{outcome.status}", f"Document AI job {outcome.status}")
        if outcome.status == "error":
            error = outcome.error or {}
            if error.get("code") == "timeout" and error.get("status") is None:  # docai's own poll timeout, not an API code
                # The 90 s wait ran out: terminal, never retried (D-18).
                raise VisionTimeout(str((outcome.error or {}).get("message") or "Document AI timed out"))
            raise SarvamError(
                int((outcome.error or {}).get("status") or 0),
                (outcome.error or {}).get("code"),
                str((outcome.error or {}).get("message") or "Document AI failed"),
            )
        return outcome.response


class SarvamSTTProvider(_SarvamBase):
    name = "sarvam-saaras"

    async def transcribe(
        self,
        audio: bytes,
        *,
        file_name: str,
        content_type: str,
        language_code: str,
        keyterms: list[str] | None = None,
    ) -> Transcript | None:
        async with self._client() as client:
            return await SarvamSTT(client).transcribe(
                audio,
                file_name=file_name,
                content_type=content_type,
                language_code=language_code,
                mode="codemix",
                keyterms=keyterms,
            )


class SarvamTTSProvider(_SarvamBase):
    name = "sarvam-bulbul"
    live = True

    def __init__(
        self,
        settings: Settings,
        voice: VoiceConfig | None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(settings, transport=transport)
        self._settings = settings
        self._voice = voice

    async def audio_url(self, text: str, lang: str) -> str | None:
        if self._voice is None:
            return None
        async with self._client() as client:
            return await resolve_audio_url(
                text, lang, settings=self._settings, voice=self._voice, tts=SarvamTTS(client)
            )
