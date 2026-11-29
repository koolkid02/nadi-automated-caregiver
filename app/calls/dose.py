"""The dose call's script (plan 03-01): what Nadi says at a dose time and which taps it offers. Pure: no clock, DB or network.

Mirror of app/calls/setup.py. Every line is a fixed template from data/phrases_{en,hi}.json filled with slot values only
(D-01): a medicine name is a slot value, never part of a template (threat T-03-06), and the LLM never writes what the
patient hears. The Hindi tap labels and lines are authored by Claude and not native-reviewed.
"""

from typing import Any

from pydantic import BaseModel

from app.calls.turns import OptionOut, Say
from app.refdata.loader import ReferenceData, phrase
from app.rx import readback
from app.rx.utterance import normalise
from app.schedule.engine import RingGroup

DOSE_KIND = "dose"
DOSE_OPTIONS = ("taken", "not_yet")

# Tap labels as a code constant, like SETUP_LABELS. Hindi is not native-reviewed.
DOSE_LABELS = {
    "en": {"taken": "Taken", "not_yet": "Not yet"},
    "hi": {"taken": "ले ली", "not_yet": "अभी नहीं"},
}


class DoseItem(BaseModel):
    """One medicine of a ring group as it was said at the first ring (snapshot, so a later edit cannot change it)."""

    name: str
    count: float
    form: str | None = None
    food: str | None = None  # AC | PC | None, snapshotted for plan 03-05 (whether an after-food group asks about a meal)
    matched_brand: str | None = None  # snapshotted for plan 03-05 ("which one?" names the brand, generic and purpose)


def items_for_group(group: RingGroup, rows_by_id: dict[str, dict[str, Any]]) -> list[DoseItem]:
    """The medicines due in one ring group. The name is the matched brand, else the brand as written (as app/api/schedule.py)."""
    items = []
    for med_id, count in group.items:
        row = rows_by_id[str(med_id)]
        items.append(
            DoseItem(
                name=row["matched_brand"] or row["brand"],
                count=float(count),
                form=row["form"],
                food=row["food"],
                matched_brand=row["matched_brand"],
            )
        )
    return items


def options(lang: str) -> list[OptionOut]:
    labels = DOSE_LABELS.get(lang, DOSE_LABELS["en"])
    return [OptionOut(id=option_id, label=labels[option_id]) for option_id in DOSE_OPTIONS]


def slot_label(meal: str, phase: str) -> str:
    """"after dinner" / "at bedtime": the label stored on the call and shown in the call log."""
    return readback.when_label(meal, phase)


def _ph(ref: ReferenceData, lang: str, phrase_id: str) -> str:
    return phrase(ref, lang, phrase_id)


def _say(ref: ReferenceData, lang: str, phrase_id: str, **slots: object) -> Say:
    text = readback.fill(_ph(ref, lang, phrase_id), **slots)
    return Say(text=text, lang=lang, phrase_id=phrase_id)


def _when(meal: str, phase: str, lang: str, ref: ReferenceData) -> str:
    """The wording of setup._when ("before breakfast", "after dinner", "at bedtime"), copied rather than imported."""
    if phase == "at":
        return _ph(ref, lang, "setup_when_bedtime")
    noun = _ph(ref, lang, f"meal_{meal}")
    template = _ph(ref, lang, "setup_when_before" if phase == "before" else "setup_when_after")
    return readback.fill(template, meal=noun)


def _count(count: float, form: str | None, lang: str, ref: ReferenceData) -> str:
    """"one tablet", "half a tablet", "two capsules", "5 tablets": readback._count_phrase with phrase() (no Ctx).

    Only tablets and capsules ring, so any other form uses the tablet wording.
    """
    kind = form if form == "capsule" else "tablet"
    if count == 1:
        return _ph(ref, lang, f"rb_count_{kind}_one")
    if count == 0.5 and kind == "tablet":
        return _ph(ref, lang, "rb_count_half")
    if count in (2, 3, 4):
        number = _ph(ref, lang, f"num_{int(count)}").lower()
    else:
        whole, half = divmod(count, 1)
        number = (str(int(whole)) if whole else "") + ("½" if half else "") or "0"
    return readback.fill(_ph(ref, lang, f"rb_count_{kind}_many"), count=number)


def _join_and(parts: list[str], lang: str, ref: ReferenceData) -> str:
    """"A, B and C" with the language's own 'and' (readback.join_and wants a Ctx, so a private copy of its three lines)."""
    if len(parts) <= 1:
        return "".join(parts)
    return f"{', '.join(parts[:-1])} {_ph(ref, lang, 'rb_and')} {parts[-1]}"


def items_text(items: list[DoseItem], lang: str, ref: ReferenceData) -> str:
    """"Dolo 650, one tablet" lines joined with the language's 'and'."""
    lines = [
        readback.fill(_ph(ref, lang, "dose_item"), name=item.name, count=_count(item.count, item.form, lang, ref))
        for item in items
    ]
    return _join_and(lines, lang, ref)


def opening(items: list[DoseItem], meal: str, phase: str, attempt: int, lang: str, ref: ReferenceData) -> list[Say]:
    """The medicine question: dose_open on the first call, dose_recall_open on the re-call (D-01, D-03)."""
    phrase_id = "dose_open" if attempt == 1 else "dose_recall_open"
    return [
        _say(
            ref,
            lang,
            phrase_id,
            items=items_text(items, lang, ref),
            when=_when(meal, phase, lang, ref),
        )
    ]


def closing(option_id: str, attempt: int, lang: str, ref: ReferenceData) -> list[Say]:
    """What Nadi says as the call ends: Thank you after Taken, the re-call promise or the final goodbye after Not yet."""
    if option_id == "taken":
        return [_say(ref, lang, "dose_taken")]
    return [_say(ref, lang, "dose_not_yet" if attempt == 1 else "dose_not_yet_final")]


# -- what the patient said (plan 03-02, D-02 amendment, D-04, D-05) -------------------------------------------------
#
# Dose replies are read through normalise plus the intents and lexicon phrase lists, never through utterance.parse (whose
# yes set holds "ok", "theek" and "ji": a dose must never be recorded as taken from a hedge). Both languages' lists are
# read whatever the call language, because patients code-mix. Nothing here calls a model, and nothing keeps the words.

# Words that may stand beside a taken phrase without changing its meaning: "haan ji", "yes please", "done thanks".
_COURTESY = frozenset(
    {"ji", "jee", "please", "thanks", "thank", "you", "already", "maine", "ne", "hai", "hain", "है", "हैं", "जी"}
)


def _tokens(text: str) -> list[str]:
    """Normalised words, edge punctuation stripped, empties dropped."""
    words = (word.strip("-./") for word in normalise(text).split())
    return [word for word in words if word]


def _runs(spoken: list[str], phrases: list[str]) -> list[tuple[int, int]]:
    """Every (start, end) token span of `spoken` that is exactly one of `phrases` (token-run match, no fuzzy matching)."""
    found = []
    for entry in phrases:
        words = _tokens(entry)
        if not words:
            continue
        for start in range(len(spoken) - len(words) + 1):
            if spoken[start : start + len(words)] == words:
                found.append((start, start + len(words)))
    return found


def _has(spoken: list[str], phrases: list[str]) -> bool:
    return bool(_runs(spoken, phrases))


def _intent_phrases(ref: ReferenceData, intent: str) -> list[str]:
    return [phrase_text for intents in (ref.intents or {}).values() for phrase_text in intents.get(intent, ())]


def _later(spoken: list[str], ref: ReferenceData) -> bool:
    """A "not yet" or "later" phrase from the intents or the lexicon."""
    return _has(spoken, _intent_phrases(ref, "not_yet")) or _has(spoken, list(ref.lexicon.get("later", ())))


def dose_meaning(text: str, ref: ReferenceData) -> str:
    """taken, not_yet or unclear. Only a plain "taken" is taken (CALL-10, threat T-03-07).

    Empty is unclear. Any not_yet phrase, any lexicon "later" phrase or any negation word ("no", "nahi", "not") is not_yet:
    a plain no has clearly not taken it, and a re-call is the safe, recoverable result. Taken needs every word to sit
    inside a matched taken phrase or be a courtesy word. "ok", "theek hai", "haan lekin", "okay wait" and noise are
    unclear and are asked again.
    """
    spoken = _tokens(text or "")
    if not spoken:
        return "unclear"
    if _later(spoken, ref) or set(spoken) & set(ref.lexicon.get("negation", ())):
        return "not_yet"
    covered: set[int] = set()
    for start, end in _runs(spoken, _intent_phrases(ref, "taken")):
        covered.update(range(start, end))
    if covered and all(i in covered or word in _COURTESY for i, word in enumerate(spoken)):
        return "taken"
    return "unclear"


def find_warning(text: str, ref: ReferenceData) -> str | None:
    """The warning category (breathing, chest_pain, swelling, bleeding, fainting) named in the words, else None.

    Both languages and scripts, token runs only. There is no negation filter on purpose: "no chest pain" still warns,
    because a false alarm is the safe error (D-04). Only the category is returned; the words are never stored.
    """
    spoken = _tokens(text or "")
    if not spoken:
        return None
    for category, by_lang in ref.warning_words["categories"].items():
        if any(_has(spoken, words) for words in by_lang.values()):
            return str(category)
    return None


def wants_stop(text: str, ref: ReferenceData) -> bool:
    """True only for an exact stop phrase ("stop calling me", "band karo"), never fuzzy, and never when the same reply
    also asks to be called later ("call mat karo, baad mein" is Not yet): a stop is permanent until demo reset (D-05)."""
    spoken = _tokens(text or "")
    if not spoken or not _has(spoken, _intent_phrases(ref, "stop_calls")):
        return False
    return not _later(spoken, ref)


def ask_again(unclear_count: int, lang: str, ref: ReferenceData) -> list[Say]:
    """The medicine question once more; from the second unclear reply the taps are pointed out too (CALL-10)."""
    lines = [_say(ref, lang, "dose_ask_again")]
    if unclear_count >= 2:
        lines.append(_say(ref, lang, "dose_tap_hint"))
    return lines


def safety_lines(warning: bool, stop: bool, lang: str, ref: ReferenceData) -> list[Say]:
    """What Nadi says as a safety reply ends the call: the 108 line when a warning was heard, then, for a stop, the
    existing goodbye (setup_refused). A warning and a stop in one reply say both, the 108 line first."""
    lines = []
    if warning:
        lines.append(_say(ref, lang, "call_warning"))
    if stop:
        lines.append(_say(ref, lang, "setup_refused"))
    return lines
