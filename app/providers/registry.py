"""The one place that decides live versus demo for every capability (decision D-04).

No other module may look at the key to pick an adapter (threat T-01-28).
The live LLM is built only here and always wrapped in ScrubbedLLM, so no text reaches
Sarvam-105B without passing the PII scrubber first (SAFE-02, threat T-02-25).
"""

import logging

from app.calls.bus import EventBus
from app.config import Settings, has_sarvam_key
from app.privacy import Scrubber, ScrubbedLLM
from app.providers.base import Providers
from app.providers.demo import BrowserPhone, CommittedAudioTTS, NoSTT, NullLLM
from app.providers.demo_vision import RecordedVisionProvider
from app.providers.sarvam.adapters import SarvamSTTProvider, SarvamTTSProvider, SarvamVisionProvider
from app.providers.sarvam.llm import SarvamLLM
from app.voice import VoiceConfig, load_voice_config

log = logging.getLogger("nadi")


def _load_voice(settings: Settings) -> VoiceConfig | None:
    try:
        return load_voice_config(settings.nadi_data_dir)
    except (OSError, ValueError):
        log.warning("voice.json could not be read; spoken lines fall back to the browser voice")
        return None


def build_providers(settings: Settings, bus: EventBus) -> Providers:
    voice = _load_voice(settings)
    if has_sarvam_key(settings):
        return Providers(
            vision=SarvamVisionProvider(settings),
            stt=SarvamSTTProvider(settings),
            tts=SarvamTTSProvider(settings, voice),
            llm=ScrubbedLLM(SarvamLLM(settings), Scrubber()),
            telephony=BrowserPhone(bus),
        )
    return Providers(
        vision=RecordedVisionProvider(settings.nadi_data_dir),
        stt=NoSTT(),
        tts=CommittedAudioTTS(settings, voice),
        llm=NullLLM(),
        telephony=BrowserPhone(bus),
    )


def log_providers(settings: Settings, providers: Providers) -> None:
    # Presence only, never the value.
    log.info("Sarvam key present: %s", "yes" if has_sarvam_key(settings) else "no")
    log.info(
        "providers: vision=%s stt=%s tts=%s llm=%s telephony=%s",
        providers.vision.name,
        providers.stt.name,
        providers.tts.name,
        providers.llm.name,
        providers.telephony.name,
    )
