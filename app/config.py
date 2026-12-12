"""Settings and the live/demo capability resolver (decision D-04).

One Sarvam key is the switch for all four capabilities, but a capability reports "live"
only when it has a key AND a live code path in this build (WIRED below). A key alone never
makes the page claim more than the code does. A key counts only when it is
non-empty after stripping and is not a well-known placeholder, because an
empty string from Compose (`${SARVAM_API_KEY:-}`) must mean "demo mode".
The key value is never logged or returned from any endpoint.
"""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.samples import SAMPLES, hand_written_count, recorded_count


class Settings(BaseSettings):
    # Environment only: no dotenv file is read by the app itself.
    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False)

    sarvam_api_key: str = ""
    nadi_data_dir: Path = Path("data")
    nadi_runtime_dir: Path = Path("data/runtime")
    nadi_enable_probe: bool = False
    nadi_scheduler_enabled: bool = True
    # Demo seed for the caregiver screens: runs only with no Sarvam key. "0" turns it off; any other value (or empty) keeps it on.
    nadi_seed_demo: str = "1"
    # On-device OCR + deterministic parser for uploaded photos instead of the vision provider: "" (default, unchanged),
    # "auto", "tesseract", "rapidocr" or "pdf_text". See docs/OCR_BENCH.md.
    nadi_ocr_engine: str = ""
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

# Which capabilities have a live path in this build. Flip each one in the phase that wires it. All four are wired:
# vision (plan 02-12: photo upload through Document AI, with the D-18 failure policy and the D-11 demo message),
# stt and tts, and the LLM (plan 02-10: the correction fallback in understand_and_apply, behind the PII scrubber).
WIRED = {"vision": True, "stt": True, "tts": True, "llm": True}

_LIVE_DETAIL = {
    "vision": "Sarvam Document AI (the photo itself is sent as it is, not scrubbed)",
    "stt": "Sarvam Saaras v4",
    "tts": "Sarvam Bulbul (cached)",
    "llm": "Sarvam-105B (correction fallback; personal details removed from the text it receives)",
}

# Key present but nothing in this build calls it yet: reported as demo, with the reason.
_KEY_NOT_USED_DETAIL = {
    "vision": "Sarvam key found, not used yet in this build (sample prescriptions only)",
    "stt": "Sarvam key found, not used yet in this build",
    "tts": "Sarvam key found, not used yet in this build",
    "llm": "Sarvam-105B key found, not used yet in this build",
}

_DEMO_DETAIL = {
    "vision": "Sample prescriptions: recorded output not yet available",  # replaced by the on-disk count
    "stt": "Tap replies; voice is not transcribed",
    "tts": "Pre-recorded Bulbul audio, else browser voice",
    "llm": "Off: fixed phrases only",
}


def has_sarvam_key(settings: Settings) -> bool:
    key = settings.sarvam_api_key.strip()
    return bool(key) and key.lower() not in PLACEHOLDER_KEYS


def resolve_capabilities(settings: Settings) -> dict[str, CapabilityStatus]:
    has_key = has_sarvam_key(settings)
    caps: dict[str, CapabilityStatus] = {}
    for name in CAPABILITIES:
        if has_key and WIRED[name]:
            mode: Literal["live", "demo"] = "live"
            detail = _LIVE_DETAIL[name]
        else:
            mode = "demo"
            detail = _KEY_NOT_USED_DETAIL[name] if has_key else _DEMO_DETAIL[name]
            if name == "vision" and not has_key:
                # Claim only what is on disk (review WR-04).
                recorded = recorded_count(settings.nadi_data_dir)
                hand_written = hand_written_count(settings.nadi_data_dir)
                total = len(SAMPLES)
                if recorded and hand_written:
                    detail = (
                        f"Recorded output for {recorded} of {total} sample prescriptions; "
                        f"hand-written fixtures for {hand_written} (not recorded output)"
                    )
                elif recorded:
                    detail = f"Recorded output for {recorded} of {total} sample prescriptions"
                elif hand_written:
                    detail = f"Hand-written fixtures for {hand_written} of {total} sample prescriptions (not recorded output)"
        caps[name] = CapabilityStatus(mode=mode, label=_LABELS[name], detail=detail)
    return caps


def any_demo(caps: dict[str, CapabilityStatus]) -> bool:
    return any(c.mode == "demo" for c in caps.values())


def overall_status(caps: dict[str, CapabilityStatus]) -> Literal["demo", "mixed", "live"]:
    """'live' only when every capability is live, 'demo' when none is, else 'mixed'."""
    modes = {c.mode for c in caps.values()}
    if modes == {"live"}:
        return "live"
    if "live" in modes:
        return "mixed"
    return "demo"


_PILL = {"demo": "Demo mode", "mixed": "Partly live", "live": "Live"}
_TITLE = {"demo": "Nadi — demo mode", "mixed": "Nadi — partly live", "live": "Nadi"}


def pill_label(caps: dict[str, CapabilityStatus]) -> str:
    return _PILL[overall_status(caps)]


def app_title(caps: dict[str, CapabilityStatus]) -> str:
    return _TITLE[overall_status(caps)]
