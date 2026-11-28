"""Demo-mode VisionProvider: recorded output for the three sample prescriptions only.

With no Sarvam key the demo can show what Document AI returned for the three
self-made samples (fixtures recorded by the probe, decision D-14). It must never
pretend to read anything else (PITFALLS P20, threat T-01-22): an input that is
not one of the three sample ids, or the exact bytes of a recorded sample photo,
raises NotASampleError.

Plan 01-07 registers this as the demo VisionProvider.
"""

import hashlib
from pathlib import Path
from typing import Any

from app.samples import SAMPLES, UnknownSampleError, load_fixture

DEMO_MESSAGE = "Demo mode: pick one of the sample prescriptions, or add an API key to read your own."
# What an upload says with no key (D-11). It never fakes an extraction.
UPLOAD_DEMO_MESSAGE = "Reading new photos needs a Sarvam key — try one of the 3 sample prescriptions."


class NotASampleError(Exception):
    """The input is not one of the three sample prescriptions."""

    def __init__(self) -> None:
        super().__init__(DEMO_MESSAGE)
        self.message = DEMO_MESSAGE


class RecordedVisionProvider:
    name = "recorded"
    live = False

    def __init__(self, data_dir: Path | str) -> None:
        self.data_dir = Path(data_dir)

    def _usable_fixture(self, sample_id: str) -> dict[str, Any] | None:
        """A fixture with real recorded output to return, else None (missing, unreadable or an error)."""
        try:
            fixture = load_fixture(self.data_dir, sample_id)
        except (UnknownSampleError, ValueError):
            return None
        if not fixture or fixture.get("error") or fixture.get("response") is None:
            return None
        return fixture

    async def extract(self, *, sample_id: str | None = None, image_bytes: bytes | None = None) -> Any:
        if sample_id is not None:
            fixture = self._usable_fixture(sample_id)
            if fixture is None:
                raise NotASampleError()
            return fixture["response"]

        if image_bytes:
            matched = self.sample_for_image(image_bytes)
            if matched is not None:
                return self._usable_fixture(matched)["response"]  # type: ignore[index]
        raise NotASampleError()

    def sample_for_image(self, image_bytes: bytes) -> str | None:
        """The id of the sample whose recorded photo is exactly these bytes (sha256), else None (D-11).

        Only a usable fixture that recorded provenance.image_sha256 can match; hand-written fixtures carry no hash,
        so no uploaded photo ever maps to them.
        """
        digest = hashlib.sha256(image_bytes).hexdigest()
        for known_id, _label in SAMPLES:
            fixture = self._usable_fixture(known_id)
            if fixture is None:
                continue
            provenance = fixture.get("provenance")
            recorded_hash = provenance.get("image_sha256") if isinstance(provenance, dict) else None
            if isinstance(recorded_hash, str) and recorded_hash == digest:
                return known_id
        return None
