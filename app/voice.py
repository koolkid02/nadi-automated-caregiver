"""Voice settings and the audio key (decisions D-06, D-16).

`data/voice.json` pins the Bulbul model, pace and one speaker per language.
`speech_key` names every spoken line's audio file: the committed demo mp3s in
data/audio/ and the live cache in data/runtime/tts_cache/ are both looked up by
this key. The key covers model, speaker, language, pace and text, so changing
any of them can never play stale audio (pitfall M8). Changing this formula
means regenerating every committed mp3 with the developer's key.
"""

import hashlib
import json
from pathlib import Path

from pydantic import BaseModel

LANG_CODES = {"en": "en-IN", "hi": "hi-IN"}

VOICE_FILE = "voice.json"
KEY_LENGTH = 16


class VoiceConfig(BaseModel):
    model: str
    pace: float
    codec: str = "mp3"
    speakers: dict[str, str]
    candidates: dict[str, list[str]] = {}
    pinned: bool = False
    pinned_at: str | None = None


def load_voice_config(data_dir: Path | str) -> VoiceConfig:
    path = Path(data_dir) / VOICE_FILE
    return VoiceConfig.model_validate_json(path.read_text(encoding="utf-8"))


def save_voice_config(data_dir: Path | str, cfg: VoiceConfig) -> None:
    path = Path(data_dir) / VOICE_FILE
    path.write_text(json.dumps(cfg.model_dump(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def speech_key(cfg: VoiceConfig, lang: str, text: str) -> str:
    """First 16 hex chars of sha256 over '{model}|{speaker}|{lang_code}|{pace:g}|{text}'."""
    material = f"{cfg.model}|{cfg.speakers[lang]}|{LANG_CODES[lang]}|{cfg.pace:g}|{text}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:KEY_LENGTH]
