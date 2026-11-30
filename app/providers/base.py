"""The five capabilities as Protocols, and the bundle the app carries (ARCHITECTURE: providers registry).

A capability is the primary noun (vision, stt, tts, llm, telephony); Sarvam, the
recorded demo adapters and any future vendor are variants of it. Only
app/providers/registry.py chooses a variant.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from app.providers.sarvam.stt import Transcript


class ProviderUnavailable(Exception):
    """The capability is switched off in this build or has no key."""


class VisionTimeout(Exception):
    """Document AI did not finish inside the time we gave it."""


class VisionProvider(Protocol):
    name: str
    # True when this provider can read a new photo (the recorded demo provider only knows the three samples).
    live: bool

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
    # True when this provider can reach a real model (the demo NullLLM is not live).
    live: bool

    async def classify_json(
        self,
        *,
        system: str,
        text: str,
        schema: dict[str, Any],
        redact: Sequence[str] = (),
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """Classify `text` into `schema`. `redact` lists strings (names, phone numbers) that must never leave the app.

        `max_tokens` is an optional cap on the reply length; None keeps the adapter's own default.
        """
        ...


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
