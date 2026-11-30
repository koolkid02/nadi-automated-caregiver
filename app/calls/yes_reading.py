"""Whether a spoken reply is a yes (setup call: the agreement, the plan question, a proposed meal time; dose call: the meal question).

A reply is a yes when it holds at least one yes-signal and no hedge or negation word. Words that are neither (filler,
"Hello", "you can", a medicine name) are allowed: people answer "Yes, you can. Haan." or "sure, please do", not a bare "yes".
A hedge or negation word anywhere ("okay wait", "haan lekin", "yes maybe", "pata nahi", "no problem") makes the reply unclear
or a No: a yes at the plan question saves the schedule and deletes the photo, so it is never guessed (WR-01, D-09).

On a dose call only the meal question uses it (app/calls/dose.py: a bare "ok" or "theek hai" counts as eaten there, which is
harmless). "Taken" reads a real yes word or another positive signal itself, with no hedge list: a hard veto, not a hedge,
blocks a dose (fix(quick-confident)).
Nothing here calls a model and nothing keeps the words.
"""

import re
from typing import Any

from app.rx.utterance import normalise

# Single words and phrases, written as people say or STT writes them (both scripts). Phrases match as a run of words.
_YES_SIGNALS = (
    "yes", "yeah", "yep", "sure", "ok", "okay", "haan", "ha", "हाँ", "हां", "जी", "theek", "ठीक",
    "you can", "go ahead", "please do", "of course", "do it", "of course you can",
    "bilkul", "zaroor", "zarur", "jarur", "ज़रूर", "जरूर", "बिल्कुल", "बिलकुल",
)

# Any of these anywhere makes the reply not a yes. Words the parser's lexicon calls a negation are added at run time.
# "not sure", "don't know" and "can't" are covered by "not", "pata" and "cannot": normalise spells "don't" out as "do not".
_HEDGES = frozenset(
    {
        "no", "nope", "not", "nahi", "nahin", "nhi", "na", "dont", "cant", "cannot", "wont", "never",
        "but", "however", "wait", "hold", "hang", "maybe", "perhaps", "later", "baad", "mat",
        "lekin", "par", "ruko", "ruk", "rukiye", "thehro", "shayad", "pata", "dunno",
        "नहीं", "नही", "ना", "मत", "लेकिन", "पर", "रुको", "रुक", "रुकिए", "ठहरो", "शायद", "पता", "बाद",
    }
)


def _words(spoken: list[str]) -> list[str]:
    """Words with the edge and inner dots and dashes taken off: "haan-ji" is two words, "can." is "can"."""
    return [word for token in spoken for word in re.split(r"[-./]+", token) if word]


def _has_run(words: list[str], phrase: list[str]) -> bool:
    return bool(phrase) and any(words[i : i + len(phrase)] == phrase for i in range(len(words) - len(phrase) + 1))


def says_yes(spoken: list[str], lexicon: dict[str, Any], intents: dict[str, Any] | None) -> bool:
    """True when `spoken` (normalised words) holds a yes-signal and no hedge or negation word.

    Yes-signals: the list above, the lexicon's "yes" words and the intents' "yes" phrases, both languages whatever the call
    language, because patients code-mix.
    """
    words = _words(spoken)
    if not words:
        return False
    if set(words) & (_HEDGES | {normalise(word) for word in lexicon.get("negation", ())}):
        return False
    signals = list(_YES_SIGNALS) + list(lexicon.get("yes", ()))
    for by_intent in (intents or {}).values():
        signals.extend(by_intent.get("yes", ()))
    return any(_has_run(words, normalise(signal).split()) for signal in signals)
