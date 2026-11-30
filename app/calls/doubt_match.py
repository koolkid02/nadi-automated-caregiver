"""Reading a spoken answer to a prescription doubt on the setup call (quick-call-doubts).

Pure and deterministic: no model, no clock, no network. `match_option(text, options)` returns the id of the ONE offered
option the words plainly choose, or None. Nothing here guesses: a reply that names two options ("500 not 650"), none, or
only an option that was not offered is None, and the call asks again. The id is always one of `options`, so the machine's
own answer function (the one the chat's /api/chat/{id}/answer uses) still validates it.

Three readers, in order:
  duration ids (`duration:N`, `duration:ongoing`): "5 days", "paanch din", "1 week", "ek hafta", "month", "until the
      doctor says stop", "ongoing";
  timing ids (`pattern:CODE`): morning, afternoon, night, "morning and night" (1-0-1), "three times" (1-1-1), "only when
      needed" (SOS), subah, dopahar, raat;
  any other closed choice (strength, brand, form, dose, food, keep/remove): the words that only ONE option carries.
Hindi and Hinglish words are authored by Claude and are not native-reviewed.
"""

import re
import unicodedata
from collections.abc import Sequence

from app.calls.turns import OptionOut

__all__ = ["match_option", "tokens"]

_NUMBERS: dict[str, str] = {
    # English
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8",
    "nine": "9", "ten": "10", "twelve": "12", "fourteen": "14", "fifteen": "15", "thirty": "30",
    # Hindi (Latin) and Devanagari
    "ek": "1", "do": "2", "teen": "3", "char": "4", "chaar": "4", "paanch": "5", "panch": "5", "pach": "5",
    "chhe": "6", "chhah": "6", "che": "6", "saat": "7", "sat": "7", "aath": "8", "ath": "8", "nau": "9", "das": "10",
    "dus": "10", "barah": "12", "chaudah": "14", "pandrah": "15", "tees": "30",
    "एक": "1", "दो": "2", "तीन": "3", "चार": "4", "पाँच": "5", "पांच": "5", "छह": "6", "छः": "6", "सात": "7",
    "आठ": "8", "नौ": "9", "दस": "10", "बारह": "12", "चौदह": "14", "पंद्रह": "15", "तीस": "30",
}  # fmt: skip
_DAY_WORDS = frozenset({"day", "days", "din", "दिन", "roz", "dinon"})
_WEEK_WORDS = frozenset({"week", "weeks", "hafta", "hafte", "haftah", "हफ़्ता", "हफ्ता", "हफ़्ते", "हफ्ते", "सप्ताह"})
_MONTH_WORDS = frozenset({"month", "months", "mahina", "mahine", "mahinah", "महीना", "महीने", "मास"})
_ONGOING = (
    "ongoing", "continue", "lifelong", "life long", "forever", "always", "hamesha", "sada", "jari", "जारी", "हमेशा",
    "until the doctor", "till the doctor", "doctor says stop", "doctor says to stop", "doctor stops", "doctor tells me to stop",
    "jab tak doctor", "jab tak dr", "doctor ke rokne tak", "doctor kehne tak", "डॉक्टर के रोकने तक", "जब तक डॉक्टर",
)  # fmt: skip
_MORNING = frozenset({"morning", "subah", "subha", "सुबह", "savere", "breakfast"})
_AFTERNOON = frozenset({"afternoon", "noon", "dopahar", "dophar", "दोपहर", "lunch"})
_NIGHT = frozenset({"night", "raat", "rat", "रात", "bedtime"})
_TIMES = frozenset({"time", "times", "baar", "bar", "बार", "dafa"})
_SOS = (
    "only when needed", "when needed", "when i need", "if needed", "as needed", "only if needed", "sos",
    "jab zaroorat", "jab zarurat", "zarurat padne", "zaroorat padne", "zarurat hone", "zaroorat hone", "jarurat",
    "जब ज़रूरत", "जब जरूरत", "ज़रूरत पड़ने", "जरूरत पड़ने", "सिर्फ़ ज़रूरत", "सिर्फ जरूरत", "kabhi kabhi",
)  # fmt: skip
_REMOVE = ("remove", "delete", "hatao", "hata do", "hata de", "nikal do", "nikalo", "हटाओ", "हटा दो", "हटाएं")
_STOP = frozenset({"a", "an", "the", "is", "it", "of", "mg", "ml", "tablet", "tablets", "tab", "this", "that", "i", "take"})
_WORD = re.compile(r"[^\s,;:!?\"'()\[\]।\u2026]+")  # a word is a run without spaces or punctuation (Devanagari marks stay in)


def tokens(text: str) -> list[str]:
    """Lower-cased words, number words turned into digits ("paanch" -> "5"), punctuation dropped."""
    folded = unicodedata.normalize("NFC", text or "").lower()
    out = []
    for word in _WORD.findall(folded):
        word = word.strip("./")
        for part in word.split("-"):  # "Pan-D" is two words, so the shared "pan" alone never picks one
            out.append(_NUMBERS.get(part, part))
    return [word for word in out if word]


def _has_phrase(words: list[str], phrase: str) -> bool:
    wanted = tokens(phrase)
    return bool(wanted) and any(words[i : i + len(wanted)] == wanted for i in range(len(words) - len(wanted) + 1))


def _ids(options: Sequence[OptionOut]) -> set[str]:
    return {option.id for option in options}


def _duration(words: list[str], offered: set[str]) -> str | None:
    """The duration option the words name, or None. A week or a month counts only as the whole option offered."""
    if any(_has_phrase(words, phrase) for phrase in _ONGOING) and "duration:ongoing" in offered:
        return "duration:ongoing"
    numbers = [w for w in words if w.isdigit()]
    found: set[str] = set()
    for i, word in enumerate(words):
        following = words[i + 1] if i + 1 < len(words) else ""
        if word in _WEEK_WORDS:
            count = int(words[i - 1]) if i > 0 and words[i - 1].isdigit() else 1
            found.add(f"duration:{7 * count}")
        elif word in _MONTH_WORDS:
            count = int(words[i - 1]) if i > 0 and words[i - 1].isdigit() else 1
            found.add(f"duration:{30 * count}")
        elif word.isdigit() and following in _DAY_WORDS:
            found.add(f"duration:{int(word)}")
    if not found and len(numbers) == 1 and not any(w in _WEEK_WORDS | _MONTH_WORDS for w in words):
        found.add(f"duration:{int(numbers[0])}")  # a bare "5": the number is the days
    found &= offered
    return next(iter(found)) if len(found) == 1 else None


def _timing(words: list[str], offered: set[str]) -> str | None:
    """The timing option the words name, or None. SOS wins only on its own words; periods are combined."""
    if any(_has_phrase(words, phrase) for phrase in _SOS):
        return "pattern:SOS" if "pattern:SOS" in offered else None
    if any(_has_phrase(words, phrase) for phrase in _REMOVE) and "remove" in offered:
        return "remove"
    periods = {
        name
        for name, vocabulary in (("m", _MORNING), ("a", _AFTERNOON), ("n", _NIGHT))
        if any(word in vocabulary for word in words)
    }
    for i, word in enumerate(words):
        if word in _TIMES and i > 0 and words[i - 1].isdigit():
            count = int(words[i - 1])
            code = {1: None, 2: "1-0-1", 3: "1-1-1"}.get(count)
            if code is not None and not periods:
                return f"pattern:{code}" if f"pattern:{code}" in offered else None
    if any(word in {"thrice", "tds"} for word in words) and not periods:
        return "pattern:1-1-1" if "pattern:1-1-1" in offered else None
    if any(word in {"twice", "bd", "bid"} for word in words) and not periods:
        return "pattern:1-0-1" if "pattern:1-0-1" in offered else None
    code = {
        frozenset({"m"}): "1-0-0",
        frozenset({"a"}): "0-1-0",
        frozenset({"n"}): "0-0-1",
        frozenset({"m", "n"}): "1-0-1",
        frozenset({"m", "a", "n"}): "1-1-1",
    }.get(frozenset(periods))
    return f"pattern:{code}" if code and f"pattern:{code}" in offered else None


def _distinctive(words: list[str], options: Sequence[OptionOut]) -> str | None:
    """The one option that carries words no other option has, when the reply says them. Two options said is None."""
    bags = {option.id: {w for w in tokens(option.label) if w not in _STOP} for option in options}
    spoken = set(words)
    hits = []
    for option_id, bag in bags.items():
        unique = bag - set().union(*(other for key, other in bags.items() if key != option_id))
        if unique & spoken:
            hits.append(option_id)
    if len(hits) == 1:
        return hits[0]
    if not hits:  # a reply that is the whole of one label ("keep it as written") with nothing unique is still one option
        whole = [i for i, bag in bags.items() if bag and bag <= spoken]
        return whole[0] if len(whole) == 1 else None
    return None


def match_option(text: str, options: Sequence[OptionOut]) -> str | None:
    """The id of the one offered option the words choose, or None (unclear: the question is asked again)."""
    words = tokens(text)
    if not words or not options:
        return None
    offered = _ids(options)
    if any(i.startswith("duration:") for i in offered):
        return _duration(words, offered)
    if any(i.startswith("pattern:") for i in offered):
        return _timing(words, offered)
    return _distinctive(words, options)
