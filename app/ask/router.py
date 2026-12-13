"""The deterministic question router of Ask Nadi: text in, one intent out. No I/O except reading the lexicon, no model.

Order (every step can only narrow what the patient sees):

1. urgent: a warning word (data/warning_words.json) or an urgent symptom phrase (data/event_phrases.json). The caller must
   run its safety path (the fixed 108 line and the caregiver alert) and never answer casually;
2. a bare greeting;
3. the phrase lexicon data/ask_intents.json: a phrase whose words appear as a run in the normalised question wins (the
   longest run first; a tie between parents is settled by PARENT_ORDER). With no run, a near match: every word of a phrase
   must be close to a word of the question (rapidfuzz ratio), the mean must reach FUZZY_CUTOFF, and the winner must beat a
   different intent by FUZZY_MARGIN, else the question is unknown (a wrong answer is worse than "I'm not sure");
4. a feeling or symptom (data/event_phrases.json, read through app.calls.events): the feeling acknowledgement;
5. unknown.

The memory parent (did you tell my son, what did I tell you) is answered from the alert rows (app/memory.py).
Leaf names are "parent.sub" (her_day.next) or a bare parent (reach_family). `Route.parent` is the answer family.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz

from app.calls import events, small_talk
from app.calls.dose import find_warning
from app.config import Settings
from app.refdata.loader import ReferenceData
from app.rx.utterance import normalise

LEXICON_FILE = "ask_intents.json"
FUZZY_CUTOFF = 90.0  # mean per-word ratio of the phrase against the best window of the question
FUZZY_WORD_FLOOR = 75.0  # every word must reach this on its own
FUZZY_MIN_CHARS = 4  # a shorter word must match exactly
FUZZY_MARGIN = 3.0  # the winner must beat the best other intent by this much
PARENT_ORDER = ("memory", "reach_family", "food_and_mixing", "her_medicines", "her_day", "small_talk")

URGENT = "urgent"
FEELING = "feeling"
UNKNOWN = "unknown"
GREETING = "small_talk.greeting"
IDENTITY = ("small_talk.who", "small_talk.age", "small_talk.name", "small_talk.my_name", "small_talk.eat")  # about Nadi (or her name): never an out-of-scope redirect


def skips_scope(route: "Route") -> bool:
    """The routes the out-of-scope redirect must not take over: passing a message on, memory questions, and who or what Nadi is."""
    return route.parent in ("reach_family", "memory") or route.intent in IDENTITY


@dataclass(frozen=True)
class Route:
    intent: str
    method: str  # urgent | greeting | exact | fuzzy | feeling | none
    score: float = 0.0
    matched: str = ""

    @property
    def parent(self) -> str:
        return self.intent.split(".", 1)[0]

    @property
    def sub(self) -> str:
        return self.intent.split(".", 1)[1] if "." in self.intent else ""


def _words(text: str) -> list[str]:
    return [w for w in (word.strip("-./") for word in normalise(text or "").replace("-", " ").split()) if w]


@lru_cache(maxsize=4)
def _load(path: str) -> tuple[tuple[str, tuple[str, ...]], ...]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    out: list[tuple[str, tuple[str, ...]]] = []
    for leaf, table in data["intents"].items():
        for lang in ("en", "hinglish", "hi"):
            for phrase_text in table.get(lang, []):
                words = tuple(_words(phrase_text))
                if words:
                    out.append((leaf, words))
    return tuple(out)


def lexicon(data_dir: Path | str | None = None) -> tuple[tuple[str, tuple[str, ...]], ...]:
    return _load(str(Path(data_dir if data_dir is not None else Settings().nadi_data_dir) / LEXICON_FILE))


def _has_run(spoken: list[str], words: tuple[str, ...]) -> bool:
    n = len(words)
    return any(tuple(spoken[i : i + n]) == words for i in range(len(spoken) - n + 1))


def _near(spoken: list[str], words: tuple[str, ...]) -> float:
    """The best mean per-word ratio of the phrase over a window of the question, or 0 when a word is too far off."""
    n = len(words)
    best = 0.0
    for i in range(len(spoken) - n + 1):
        ratios: list[float] = []
        for heard, want in zip(spoken[i : i + n], words):
            ratio = 100.0 if heard == want else fuzz.ratio(heard, want)
            if heard != want and (len(want) < FUZZY_MIN_CHARS or ratio < FUZZY_WORD_FLOOR):
                ratios = []
                break
            ratios.append(ratio)
        if ratios:
            best = max(best, sum(ratios) / n)
    return best


def _rank(parent: str) -> int:
    return PARENT_ORDER.index(parent) if parent in PARENT_ORDER else len(PARENT_ORDER)


def _lexicon_route(spoken: list[str], data_dir: Path | str | None) -> Route | None:
    entries = lexicon(data_dir)
    exact: list[tuple[int, int, str, tuple[str, ...]]] = []
    for leaf, words in entries:
        if _has_run(spoken, words):
            exact.append((-len(words), _rank(leaf.split(".", 1)[0]), leaf, words))
    if exact:
        exact.sort()
        _, _, leaf, words = exact[0]
        return Route(leaf, "exact", 100.0, " ".join(words))
    scored: dict[str, tuple[float, tuple[str, ...]]] = {}
    for leaf, words in entries:
        if len(words) < 2 and len(words[0]) < 6:
            continue
        score = _near(spoken, words)
        if score >= FUZZY_CUTOFF and score > scored.get(leaf, (0.0, ()))[0]:
            scored[leaf] = (score, words)
    if not scored:
        return None
    ranked = sorted(scored.items(), key=lambda kv: (-kv[1][0], _rank(kv[0].split(".", 1)[0])))
    leaf, (score, words) = ranked[0]
    for other, (other_score, _) in ranked[1:]:
        if other.split(".", 1)[0] != leaf.split(".", 1)[0] and score - other_score < FUZZY_MARGIN:
            return None
    return Route(leaf, "fuzzy", score, " ".join(words))


def is_urgent(text: str, ref: ReferenceData | None) -> bool:
    """A warning word or an urgent symptom phrase. Never negation-filtered: a false alarm is the safe error."""
    if ref is not None and find_warning(text, ref) is not None:
        return True
    try:
        return "urgent_symptom" in events.classify(text, ref)
    except Exception:  # the symptom table is owned elsewhere; a failure must not stop the warning words above
        return False


def route(text: str, ref: ReferenceData | None = None, data_dir: Path | str | None = None) -> Route:
    """The intent of one question (see the module docstring for the order)."""
    if is_urgent(text, ref):
        return Route(URGENT, "urgent", 100.0)
    spoken = _words(text)
    if not spoken:
        return Route(UNKNOWN, "none")
    if small_talk.is_greeting(text):
        return Route(GREETING, "greeting", 100.0)
    found = _lexicon_route(spoken, data_dir)
    if found is not None and found.intent == "small_talk.my_name" and len(spoken) > 6:
        found = None  # "my name is ... explain my plan": a long sentence is a question, not an introduction
    if found is not None:
        return found
    try:
        feeling = events.feeling_label(text) is not None or any(
            n in ("feeling_good", "feeling_bad") for n in events.matched(text, ref)
        )
    except Exception:
        feeling = False
    if feeling:
        return Route(FEELING, "feeling", 100.0)
    return Route(UNKNOWN, "none")


def intents(data_dir: Path | str | None = None) -> list[str]:
    """Every leaf intent the lexicon names, plus the rule-based ones."""
    return sorted({leaf for leaf, _ in lexicon(data_dir)} | {URGENT, FEELING, GREETING, UNKNOWN})


def describe(data_dir: Path | str | None = None) -> dict[str, Any]:
    leaves = intents(data_dir)
    return {"intents": leaves, "count": len(leaves)}
