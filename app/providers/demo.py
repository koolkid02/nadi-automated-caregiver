"""Demo-mode adapters: what runs when there is no Sarvam key."""

from collections.abc import Sequence
from typing import Any

from app.calls.bus import EventBus
from app.config import Settings
from app.providers.base import ProviderUnavailable
from app.providers.sarvam.stt import Transcript
from app.speech import resolve_audio_url
from app.voice import VoiceConfig


class NoSTT:
    """No speech-to-text without a key: voice replies are acknowledged, never transcribed."""

    name = "none"

    async def transcribe(
        self,
        audio: bytes,
        *,
        file_name: str,
        content_type: str,
        language_code: str,
        keyterms: list[str] | None = None,
    ) -> Transcript | None:
        return None


class CommittedAudioTTS:
    """Plays only the committed Bulbul mp3s (or files already in the cache); never synthesises."""

    name = "committed-audio"
    live = False

    def __init__(self, settings: Settings, voice: VoiceConfig | None) -> None:
        self._settings = settings
        self._voice = voice

    async def audio_url(self, text: str, lang: str) -> str | None:
        if self._voice is None:
            return None
        return await resolve_audio_url(text, lang, settings=self._settings, voice=self._voice, tts=None)


class NullLLM:
    """No LLM without a key: every call is refused, and the phrase lists are all that understands an answer."""

    name = "null"
    live = False

    async def classify_json(
        self,
        *,
        system: str,
        text: str,
        schema: dict[str, Any],
        redact: Sequence[str] = (),
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        raise ProviderUnavailable("LLM is off in this build")


class BrowserPhone:
    """The simulated in-browser phone: placing a call rings every open phone screen."""

    name = "browser"

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus

    async def place_call(self, *, call_id: int, kind: str, language: str, slot_label: str) -> None:
        self._bus.publish(
            "call.incoming",
            {"call_id": call_id, "kind": kind, "language": language, "slot_label": slot_label},
        )
