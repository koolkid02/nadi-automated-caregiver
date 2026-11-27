"""Turn a spoken line into an audio URL (decision D-06).

Order: a committed Bulbul mp3 (data/audio, so no-key judges hear the real
voice), else a cached live Bulbul mp3 (data/runtime/tts_cache), else live
synthesis when a TTS client exists (cached atomically), else None, and the
browser falls back to speechSynthesis. The text is never logged.
"""

import asyncio
import logging
import os
import re
from pathlib import Path

import httpx

from app.config import Settings
from app.providers.sarvam.client import SarvamError
from app.providers.sarvam.tts import SarvamTTS
from app.voice import LANG_CODES, VoiceConfig, speech_key

log = logging.getLogger("nadi.speech")

KEY_RE = re.compile(r"^[0-9a-f]{16}$")
TTS_TIMEOUT_SECONDS = 15.0


def committed_audio_path(data_dir: Path, key: str) -> Path:
    return Path(data_dir) / "audio" / f"{key}.mp3"


def cached_audio_path(runtime_dir: Path, key: str) -> Path:
    return Path(runtime_dir) / "tts_cache" / f"{key}.mp3"


def write_audio_atomic(path: Path, audio: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_bytes(audio)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


async def resolve_audio_url(
    text: str,
    lang: str,
    *,
    settings: Settings,
    voice: VoiceConfig,
    tts: SarvamTTS | None,
) -> str | None:
    key = speech_key(voice, lang, text)
    url = f"/audio/{key}.mp3"
    if committed_audio_path(settings.nadi_data_dir, key).is_file():
        return url
    cached = cached_audio_path(settings.nadi_runtime_dir, key)
    if cached.is_file():
        return url
    if tts is None:
        return None
    try:
        audio = await asyncio.wait_for(
            tts.synthesize(
                text,
                lang_code=LANG_CODES[lang],
                speaker=voice.speakers[lang],
                model=voice.model,
                pace=voice.pace,
                codec=voice.codec,
            ),
            timeout=TTS_TIMEOUT_SECONDS,
        )
        write_audio_atomic(cached, audio)
    except SarvamError as exc:
        log.warning("tts failed status=%s", exc.status)
        return None
    except asyncio.TimeoutError:
        log.warning("tts failed status=timeout")
        return None
    except (httpx.HTTPError, ValueError, OSError) as exc:
        log.warning("tts failed status=%s", type(exc).__name__)
        return None
    return url


async def prefetch_audio(
    text: str,
    lang: str,
    *,
    settings: Settings,
    voice: VoiceConfig,
    tts: SarvamTTS | None,
) -> None:
    """Warm the cache for a line that will be spoken soon; the result is ignored."""
    await resolve_audio_url(text, lang, settings=settings, voice=voice, tts=tts)
