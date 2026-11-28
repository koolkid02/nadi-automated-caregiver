"""Settings and the live/demo capability resolver (decision D-04).

One Sarvam key drives all four capabilities. A key counts only when it is
non-empty after stripping and is not a well-known placeholder, because an
empty string from Compose (`${SARVAM_API_KEY:-}`) must mean "demo mode".
The key value is never logged or returned from any endpoint.
"""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Environment only: no dotenv file is read by the app itself.
    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False)

    sarvam_api_key: str = ""
    nadi_data_dir: Path = Path("data")
    nadi_runtime_dir: Path = Path("data/runtime")
    nadi_enable_probe: bool = False
    nadi_scheduler_enabled: bool = True
    log_level: str = "info"
    # Extra Host names the app answers to (comma-separated; "*.example.com" matches subdomains).
    # localhost and 127.0.0.1 are always allowed. Needed for a tunnel such as cloudflared.
    allowed_hosts: str = ""

    @property
    def db_path(self) -> Path:
        return self.nadi_runtime_dir / "nadi.sqlite3"


PLACEHOLDER_KEYS = {"changeme", "your-key-here", "replace-me", "xxx", "<your-key>"}

CAPABILITIES = ("vision", "stt", "tts", "llm")


class CapabilityStatus(BaseModel):
    mode: Literal["live", "demo"]
    label: str
    detail: str


_LABELS = {
    "vision": "Vision",
    "stt": "Speech-to-text",
    "tts": "Text-to-speech",
    "llm": "LLM",
}

_LIVE_DETAIL = {
    "vision": "Sarvam Document AI",
    "stt": "Sarvam Saaras v4",
    "tts": "Sarvam Bulbul (cached)",
    "llm": "Sarvam-105B key found (not used yet in this build)",
}

_DEMO_DETAIL = {
    "vision": "Recorded output for 3 sample prescriptions",
    "stt": "Tap replies; voice is not transcribed",
    "tts": "Pre-recorded Bulbul audio, else browser voice",
    "llm": "Off: fixed phrases only",
}


def has_sarvam_key(settings: Settings) -> bool:
    key = settings.sarvam_api_key.strip()
    return bool(key) and key.lower() not in PLACEHOLDER_KEYS


def resolve_capabilities(settings: Settings) -> dict[str, CapabilityStatus]:
    live = has_sarvam_key(settings)
    details = _LIVE_DETAIL if live else _DEMO_DETAIL
    mode: Literal["live", "demo"] = "live" if live else "demo"
    return {
        name: CapabilityStatus(mode=mode, label=_LABELS[name], detail=details[name])
        for name in CAPABILITIES
    }


def any_demo(caps: dict[str, CapabilityStatus]) -> bool:
    return any(c.mode == "demo" for c in caps.values())


def app_title(caps: dict[str, CapabilityStatus]) -> str:
    return "Nadi — demo mode" if any_demo(caps) else "Nadi"
