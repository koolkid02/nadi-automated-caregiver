"""The fixed lines of the emergency redirect: data/emergency_phrases_{en,hi}.json (apart from phrases_*.json on purpose).

Nothing here is written by a model; no line names an illness or gives advice. Hindi is not native-reviewed.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from app.config import Settings

_SLOT = re.compile(r"\{(\w+)\}")


@lru_cache(maxsize=8)
def _load(path: str) -> dict[str, str]:
    return dict(json.loads(Path(path).read_text(encoding="utf-8"))["phrases"])


def table(lang: str, data_dir: Path | str | None = None) -> dict[str, str]:
    base = Path(data_dir if data_dir is not None else Settings().nadi_data_dir)
    return _load(str(base / f"emergency_phrases_{'hi' if lang == 'hi' else 'en'}.json"))


def line(lang: str, key: str, data_dir: Path | str | None = None, **slots: object) -> str:
    """One fixed line with its {slots} filled; a key missing in Hindi falls back to English (never to a model)."""
    found = table(lang, data_dir).get(key)
    if found is None:
        found = table("en", data_dir)[key]
    return _SLOT.sub(lambda m: str(slots.get(m.group(1), m.group(0))), found)
