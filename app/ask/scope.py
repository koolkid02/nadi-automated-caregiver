"""Is an utterance outside what Nadi is for? Deterministic: a word-list file (data/out_of_scope.json), never a model.

Kinds: "general" (jokes, news, weather ...), "rude" (abuse, sexual words) and "diagnosis" (asks Nadi to act as a doctor: which
medicine to take, whether to stop, a different dose). General and rude entries lose to health words, so "my knee pain is
like news to my doctor" is never redirected. Diagnosis wins over health words (it asks for a medical decision). An explicit
request to tell the family is never out of scope (the caller checks the router first).
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from rapidfuzz import fuzz

from app.ask import health

_WORD = re.compile(r"[\w']+", re.UNICODE)
_DEFAULT_DIR = Path(__file__).resolve().parents[2] / "data"
FUZZ = 85
MIN_FUZZ_LEN = 6


def _tokens(text: str) -> list[str]:
    return _WORD.findall((text or "").lower())


@lru_cache(maxsize=4)
def _load(path: str) -> dict[str, tuple[tuple[str, ...], ...]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {k: tuple(tuple(_tokens(p)) for p in data[k]) for k in ("general", "diagnosis", "rude")}


def _lexicon(data_dir: Path | str | None) -> dict[str, tuple[tuple[str, ...], ...]]:
    return _load(str((Path(data_dir) if data_dir else _DEFAULT_DIR) / "out_of_scope.json"))


def _hit(spoken: list[str], phrases: tuple[tuple[str, ...], ...]) -> bool:
    for phrase in phrases:
        n = len(phrase)
        if not n:
            continue
        for i in range(len(spoken) - n + 1):
            if spoken[i:i + n] == list(phrase):
                return True
        if n == 1 and len(phrase[0]) >= MIN_FUZZ_LEN:
            if any(len(w) >= MIN_FUZZ_LEN and fuzz.ratio(w, phrase[0]) >= FUZZ for w in spoken):
                return True
    return False


def classify(text: str, data_dir: Path | str | None = None) -> str | None:
    """"diagnosis", "rude", "general" or None. Never raises."""
    try:
        spoken = _tokens(text)
        if not spoken:
            return None
        lex = _lexicon(data_dir)
        if _hit(spoken, lex["diagnosis"]):
            return "diagnosis"
        if health.is_health(text, data_dir):
            return None
        if _hit(spoken, lex["rude"]):
            return "rude"
        if _hit(spoken, lex["general"]):
            return "general"
    except Exception:  # noqa: BLE001
        return None
    return None
