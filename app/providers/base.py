"""The five capabilities as Protocols, and the bundle the app carries (ARCHITECTURE: providers registry).

A capability is the primary noun (vision, stt, tts, llm, telephony); Sarvam, the
recorded demo adapters and any future vendor are variants of it. Only
app/providers/registry.py chooses a variant.
"""

from dataclasses import dataclass
from typing import Any, Protocol

from app.providers.sarvam.stt import Transcript


class ProviderUnavailable(Exception):
    """The capability is switched off in this build or has no key."""


class VisionProvider(Protocol):
    name: str

    async def extract(self, *, sample_id: str | None = None, image_bytes: bytes | None = None) -> Any: ...


class STTProvider(Protocol):
    name: str

    async def transcribe(
        self,
        audio: bytes,
        *,
        file_name: str,
        content_type: str,
        language_code: str,
        keyterms: list[str] | None = None,
    ) -> Transcript | None: ...


class TTSProvider(Protocol):
    name: str
    # True when this provider can synthesise new audio (it then warms the cache before Answer).
    live: bool

    async def audio_url(self, text: str, lang: str) -> str | None: ...


class LLMProvider(Protocol):
    name: str

    async def classify_json(self, *, system: str, text: str, schema: dict[str, Any]) -> dict[str, Any]: ...


class TelephonyProvider(Protocol):
    name: str

    async def place_call(self, *, call_id: int, kind: str, language: str, slot_label: str) -> None: ...


@dataclass(frozen=True)
class Providers:
    vision: VisionProvider
    stt: STTProvider
    tts: TTSProvider
    llm: LLMProvider
    telephony: TelephonyProvider
