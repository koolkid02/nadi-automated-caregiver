"""The one symptom reader (data/symptoms.json): used by the call reader, the activity log, chat and Ask Nadi.

Each symptom has an id, a tier (urgent: the emergency redirect; notify: tell the caregiver) and English, Hindi and Hinglish
(Roman-script Hindi) spoken forms. The tiers are PRODUCT ASSUMPTIONS and must be reviewed by a clinician before any real use.
Nadi never diagnoses: this only decides who is told, never what is wrong.

Matching is on whole words (a phrase is a run of words), with rapidfuzz for light typos in longer Roman-script words, and a
phrase that is negated ("no headache", "sar dard nahi") does not match. `negation=False` (used for the urgent warning check,
where a false alarm is the safe error) skips the negation filter.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from rapidfuzz import fuzz

from app.config import Settings
from app.rx.utterance import normalise

FILE = "symptoms.json"
FUZZY_MIN_LEN = 5  # only words this long may differ by a typo
FUZZY_SCORE = 86
_NEG_BEFORE = frozenset({"no", "not", "without", "never", "nahi", "nahin", "nhi", "na", "नहीं", "नही", "बिना", "bina", "koi", "कोई", "kabhi"})
_NEG_AFTER = frozenset({"nahi", "nahin", "nhi", "नहीं", "नही", "gone", "gayi", "gaya", "गया", "गई", "ठीक", "theek", "better", "away"})
_NEG_AFTER_OK = frozenset({"nahi", "nahin", "nhi", "नहीं", "नही", "gone", "away"})


# Words that may sit between a feeling and its name without changing it ("feeling very tired", "bahut thakan").
_FILLER = frozenset({
    "very", "really", "so", "quite", "too", "a", "an", "lot", "lots", "of", "bit", "little", "though", "just", "also", "again",
    "bahut", "bohot", "boht", "kaafi", "thoda", "thodi", "bilkul", "zyada", "jyada", "bhi",
    "बहुत", "काफी", "काफ़ी", "थोड़ा", "थोड़ी", "ज़्यादा", "ज्यादा", "भी",
})


@dataclass(frozen=True)
class Match:
    id: str
    tier: str


@dataclass(frozen=True)
class _Entry:
    id: str
    tier: str
    variants: tuple[tuple[str, ...], ...]


def _tokens(text: str) -> list[str]:
    words = (w.strip("-./,") for w in normalise(text or "").split())
    return [w for w in words if w]


@lru_cache(maxsize=4)
def _load(path: str) -> tuple[_Entry, ...]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    entries = []
    for item in data["symptoms"]:
        variants = {tuple(_tokens(v)) for lang in ("en", "hi", "hinglish") for v in item.get(lang, [])}
        entries.append(_Entry(item["id"], item["tier"], tuple(sorted((v for v in variants if v), key=len, reverse=True))))
    return tuple(entries)


def entries(data_dir: Path | str | None = None) -> tuple[_Entry, ...]:
    return _load(str(Path(data_dir if data_dir is not None else Settings().nadi_data_dir) / FILE))


def _word_ok(spoken: str, wanted: str) -> bool:
    if spoken == wanted:
        return True
    return len(wanted) >= FUZZY_MIN_LEN and wanted.isascii() and spoken.isascii() and fuzz.ratio(spoken, wanted) >= FUZZY_SCORE


def _runs(spoken: list[str], phrase: tuple[str, ...]) -> list[int]:
    size = len(phrase)
    return [i for i in range(len(spoken) - size + 1) if all(_word_ok(spoken[i + k], phrase[k]) for k in range(size))]


_FILL = frozenset({"have", "has", "had", "a", "any", "is", "are", "feel", "feeling", "having", "am", "i", "koi", "कोई", "hai", "hain"})


_SUBJECT = frozenset({"i", "main", "mujhe", "मैं", "मुझे", "me"})


def _negated(spoken: list[str], start: int, end: int) -> bool:
    k = start - 1
    new_clause = False
    while k >= 0 and spoken[k] in _FILL and start - k <= 3:
        new_clause = new_clause or spoken[k] in _SUBJECT
        k -= 1
    if new_clause and k >= 0 and spoken[k] in _NEG_BEFORE:
        k = -1  # "No, I am feeling sick": the no answered the question; "I ..." starts a new thought
    if k >= 0 and spoken[k] in _NEG_BEFORE:
        return True
    return any(w in _NEG_AFTER_OK for w in spoken[end:end + 2])


_PAST_TO_PRESENT = {"was": "is", "were": "are", "felt": "feel", "got": "get", "tha": "hai", "thi": "hai", "the": "hain", "था": "है", "थी": "है", "थे": "हैं"}


def _present(words: list[str]) -> list[str]:
    """"my head was aching" read as "my head is aching": a symptom told in the past is still worth the caregiver knowing."""
    return [_PAST_TO_PRESENT.get(w, w) for w in words]


def find(text: str, data_dir: Path | str | None = None, *, negation: bool = True) -> list[Match]:
    """Every symptom the words carry, in glossary order (several symptoms in one sentence give several matches)."""
    spoken = _tokens(text)
    if not spoken:
        return []
    stripped = [w for w in spoken if w not in _FILLER]
    readings = [spoken, stripped] if stripped != spoken and stripped else [spoken]
    for reading in list(readings):  # the same words with the past tense read as present
        shifted = _present(reading)
        if shifted != reading:
            readings.append(shifted)
    found: list[Match] = []
    for entry in entries(data_dir):
        matched = False
        for reading in readings:
            for phrase in entry.variants:
                hits = _runs(reading, phrase)
                if negation:
                    hits = [i for i in hits if not _negated(reading, i, i + len(phrase))]
                if hits:
                    matched = True
                    break
            if matched:
                break
        if matched:
            found.append(Match(entry.id, entry.tier))
    return found


def ids(text: str, data_dir: Path | str | None = None) -> list[str]:
    return [m.id for m in find(text, data_dir)]


def tier(text: str, data_dir: Path | str | None = None, *, negation: bool = True) -> str | None:
    """urgent, notify or None for what was said (urgent wins over notify)."""
    matches = find(text, data_dir, negation=negation)
    if any(m.tier == "urgent" for m in matches):
        return "urgent"
    return "notify" if matches else None
