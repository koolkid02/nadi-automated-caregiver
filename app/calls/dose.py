"""The dose call's script (plan 03-01): what Nadi says at a dose time and which taps it offers. Pure: no clock, DB or network.

Mirror of app/calls/setup.py. Every line is a fixed template from data/phrases_{en,hi}.json filled with slot values only
(D-01): a medicine name is a slot value, never part of a template (threat T-03-06), and the LLM never writes what the
patient hears. The Hindi tap labels and lines are authored by Claude and not native-reviewed.
"""

import re
from dataclasses import dataclass, replace
from typing import Any, Literal

from pydantic import BaseModel

from app import memory
from app.calls.turns import OptionOut, Say
from app.calls.yes_reading import says_yes
from app.refdata.loader import ReferenceData, phrase
from app.rx import readback
from app.rx.utterance import normalise
from app.schedule.engine import RingGroup

DOSE_KIND = "dose"
DOSE_OPTIONS = ("taken", "not_yet")

# The conversation steps of D-P5 (plan 03-05): the meal question, then the medicine question (the "What did you have?" step was dropped).
Step = Literal["meal", "meds", "checkin_feeling", "checkin_walk", "checkin_water", "escalate", "followup"]
STEP_OPTIONS: dict[str, tuple[str, ...]] = {
    "meal": ("eaten", "not_eaten"),
    "meds": ("taken", "not_yet"),
    "escalate": ("esc_doctor", "esc_hospital", "esc_no"),  # after a symptom: tell the caregiver to contact the doctor / the hospital / neither
    "followup": ("fu_better", "fu_same"),  # the memory follow-up ("how is your headache now?", app/memory.py)
}
# A reply that means "nothing was said" (D-P7: sent by the phone's hands-free loop after its no-speech timeout). It is
# accepted at every step, never shown as a tap, and is never Taken.
NO_SPEECH = "no_speech"
# What a model's "taken" becomes: a question ("Just to check ..."), never a recorded dose (D-P7 within CALL-10).
TAKEN_CHECK = "taken_check"
MEAL_QUESTION_MEALS = ("breakfast", "lunch", "dinner")

# Tap labels as a code constant, like SETUP_LABELS. Hindi is not native-reviewed.
DOSE_LABELS = {
    "en": {"taken": "Taken", "not_yet": "Not yet", "eaten": "Eaten", "not_eaten": "Not yet", "skip": "Skip",
           "esc_doctor": "Doctor", "esc_hospital": "Hospital", "esc_no": "No, I'm fine",
           "fu_better": "Better", "fu_same": "Same or worse"},
    "hi": {"taken": "ले ली", "not_yet": "अभी नहीं", "eaten": "खा लिया", "not_eaten": "अभी नहीं", "skip": "आगे बढ़ें",
           "esc_doctor": "डॉक्टर", "esc_hospital": "अस्पताल", "esc_no": "नहीं, मैं ठीक हूँ",
           "fu_better": "बेहतर", "fu_same": "वैसा ही या ज़्यादा"},
}


# Check-in tap labels as a code constant (the phrases_* copies checkin_yes_* / checkin_no_* say the same). Hindi not native-reviewed.
_CHECKIN_LABELS = {
    "en": {"feeling": ("Good", "Not so well"), "walk": ("Yes", "Not today"), "water": ("Yes", "Not today")},
    "hi": {"feeling": ("अच्छा", "ठीक नहीं"), "walk": ("हाँ", "आज नहीं"), "water": ("हाँ", "आज नहीं")},
}


class DoseItem(BaseModel):
    """One medicine of a ring group as it was said at the first ring (snapshot, so a later edit cannot change it)."""

    name: str
    count: float
    form: str | None = None
    food: str | None = None  # AC | PC | None, snapshotted for plan 03-05 (whether an after-food group asks about a meal)
    matched_brand: str | None = None  # snapshotted for plan 03-05 ("which one?" names the brand, generic and purpose)
    medicine_id: int | None = None  # the medicines row, so dose_events and stock find it (older snapshots lack it: matched by name)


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
                medicine_id=int(med_id),
            )
        )
    return items


CHECKIN_STEPS = ("checkin_feeling", "checkin_walk", "checkin_water")
CHECKIN_TAPS = ("ci_yes", "ci_no", "skip")


def step_options(step: str, lang: str) -> list[OptionOut]:
    """The taps of the current question (D-P5): Eaten / Not yet, Skip, or Taken / Not yet; a check-in has its own two and Skip."""
    if step in CHECKIN_STEPS:
        kind = step.removeprefix("checkin_")
        skip = DOSE_LABELS.get(lang, DOSE_LABELS["en"])["skip"]
        yes_no = _CHECKIN_LABELS.get(lang, _CHECKIN_LABELS["en"])[kind]
        return [OptionOut(id="ci_yes", label=yes_no[0]), OptionOut(id="ci_no", label=yes_no[1]), OptionOut(id="skip", label=skip)]
    labels = DOSE_LABELS.get(lang, DOSE_LABELS["en"])
    return [OptionOut(id=option_id, label=labels[option_id]) for option_id in STEP_OPTIONS[step]]


def options(lang: str) -> list[OptionOut]:
    """The medicine question's taps (Taken / Not yet)."""
    return step_options("meds", lang)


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
    phrase_id = "dose_recall_open" if attempt != 1 else "dose_open_morning" if _morning(meal) else "dose_open"
    return [
        _say(
            ref,
            lang,
            phrase_id,
            items=items_text(items, lang, ref),
            when=_when(meal, phase, lang, ref),
        )
    ]


def _morning(meal: str) -> bool:
    """Calls about breakfast are before noon: they open with Good morning (a fixed template, never a clock reading)."""
    return meal == "breakfast"


def _last_of_day(meal: str, phase: str) -> bool:
    """The bedtime call and the after-dinner call are the last of the day: Taken ends with Good night."""
    return meal == "bedtime" or (meal == "dinner" and phase == "after")


def closing(
    option_id: str, attempt: int, lang: str, ref: ReferenceData, meal: str = "", phase: str = ""
) -> list[Say]:
    """What Nadi says as the call ends: Thank you after Taken (Thank you, good night on the day's last call), the
    re-call promise or the final goodbye after Not yet."""
    if option_id == "taken":
        return [_say(ref, lang, "dose_taken_night" if _last_of_day(meal, phase) else "dose_taken")]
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


# -- natural-speech reading (fix(quick-natural), fix(quick-confident)) -----------------------------------------------------
#
# People answer "yeah, I feel much better, I did", not a bare "taken". A positive, confident reply is a yes whatever else is
# said around it: Taken (eaten) is at least one positive signal and NO HARD VETO. Filler, praise, "but", "lekin", "after",
# "abhi", "baad" alone, "maybe", "wait", "only", "except" and a medicine name never block. Only a negation, a "later", a plan, a
# miss or a doubt blocks, and then the reply is never taken (CALL-10, T-03-07). A hedge alone ("ok", "theek hai", "hmm",
# "maybe", "I think so") holds no positive signal, so it stays unclear. Silence and an empty transcript are never read here:
# the route sends no_speech, and an empty text is unclear.


def _norm_set(words: tuple[str, ...]) -> frozenset[str]:
    return frozenset(normalise(word) for word in words)


# "not sure", "don't remember", "pata nahi": the patient does not know. Checked before the vetoes, which these hold.
_UNSURE_PHRASES = (
    "not sure", "not certain", "do not remember", "dont remember", "can not remember", "do not know", "dont know", "dunno",
    "no idea", "pata nahi", "pata nahin", "nahi pata", "yaad nahi", "yaad nahin", "pata hi nahi", "yaad hi nahi", "पता नहीं",
    "नहीं पता", "याद नहीं", "पता ही नहीं", "याद ही नहीं",
)
# The HARD VETOES: any one of these makes the reply not a yes, whatever else was said ("not", "nahi", "haven't", "didn't",
# "don't", "never", "yet", "later", "will", "going to", "about to", "soon", "forgot", "bhool", "skip", "nope"). The negated
# contractions are listed without their apostrophe too, as STT writes them ("didnt"). Hindi "I will take / eat" (lunga,
# khaunga ...) is the same "will": without it "haan, khane ke baad lunga" would be a yes. "no", "mat" and "wrong" are not
# hard vetoes ("no, I took them"): they only make a reply with no positive signal not_yet (see _SOFT_NO).
_VETO_WORDS = _norm_set(
    (
        "not", "nahi", "nahin", "nhi", "नहीं", "नही", "na", "ना", "nope", "never",
        "isnt", "arent", "wasnt", "werent", "dont", "doesnt", "didnt", "cant", "wont", "couldnt", "shouldnt", "wouldnt",
        "havent", "hasnt", "hadnt", "neednt", "aint",
        "yet", "later", "will", "ll", "shall", "gonna", "soon",
        "forgot", "forget", "forgotten", "bhool", "bhul", "bhoola", "bhooli", "भूल", "भूला", "भूली",
        "skip", "skipped", "skipping",
        "lunga", "lungi", "loonga", "loongi", "lenge", "khaunga", "khaungi", "khaoonga", "khaoongi", "karunga", "karungi",
        "लूंगा", "लूंगी", "लेंगे", "खाऊंगा", "खाऊंगी", "करूंगा", "करूंगी",
    )
)
_VETO_PHRASES = ("going to", "about to", "baad mein", "baad me", "बाद में", "phir kabhi", "फिर कभी")
# Weaker negations: with a positive signal they are filler ("no, I took them", "no problem, le li"); alone they mean not yet.
_SOFT_NO = _norm_set(("no", "mat", "मत", "galat", "गलत", "wrong", "incorrect"))
# A question is not an answer: "did I take them?", "have you called?" is asked again, never taken.
_QUESTION_OPENERS = (
    "did i", "have i", "should i", "do i", "am i", "did you", "do you", "have you", "are you", "can you", "could you",
    "did he", "did she", "did they", "did we", "kya maine", "kya main", "क्या मैंने", "क्या मैं",
)
_WH_WORDS = _norm_set(("what", "why", "how", "when", "where", "who", "which", "you", "he", "she", "they", "we", "doctor"))
_AFTER_DID = _norm_set(("the", "my", "doctor"))

# A taken-signal: "took", "taken", "done", "le li", "kha liya", "dawai le li". A plain yes, "had" and "did" are read below.
_TAKEN_PHRASES = (
    "took", "taken", "have taken", "i did", "yes i did", "done", "had them",
    "le li", "le liya", "le lia", "le liye", "kha li", "kha liya", "kha lia", "le chuka", "le chuki", "dawai li", "dawa li",
    "dawai le li",
    "ले ली", "ले लीं", "ले लिया", "खा ली", "खा लीं", "खा लिया", "ले चुका", "ले चुकी", "दवाई ले ली", "दवा ले ली",
)
# "had my medicines", "had the tablets", "had all of my pills", "had the dose".
_MEDICINE_NOUNS = _norm_set(
    (
        "medicine", "medicines", "medication", "medications", "tablet", "tablets", "pill", "pills", "capsule", "capsules",
        "dose", "doses", "meds", "dawai", "dawa", "dawaiyan", "dawayein", "दवा", "दवाई", "दवाइयां", "गोली", "गोलियां", "them", "it",
    )
)
_MEAL_NOUNS = _norm_set(
    (
        "breakfast", "lunch", "dinner", "supper", "meal", "meals", "food", "tiffin", "nashta", "nasta", "naashta", "khana",
        "खाना", "नाश्ता", "it",
    )
)
_DETERMINERS = _norm_set(
    ("my", "the", "all", "both", "these", "those", "your", "our", "a", "an", "one", "two", "three", "some", "of", "just", "already", "mine")
)
# Yes words that are a positive signal on their own. "ok", "theek hai", "sure" and a bare "ji" are acknowledgements, not an
# answer, so they are never a positive signal on the medicine question; "you can" and "please do" are not an answer either.
_PLAIN_YES_WORDS = _norm_set(
    (
        "yes", "yeah", "yep", "yup", "haan", "haa", "han", "ha", "hanji", "haanji", "हाँ", "हां", "हा", "हांजी", "यस", "येस",
        "bilkul", "बिलकुल", "बिल्कुल", "zaroor", "zarur", "jarur", "ज़रूर", "जरूर",
    )
)
# Meal signals: "I ate", "just ate", "already had", "finished", "khana kha liya", "kha chuka", "ho gaya".
_EATEN_PHRASES = (
    "ate", "eaten", "i ate", "just ate", "already ate", "already had", "just had", "finished", "had it", "i have eaten",
    "kha liya", "kha li", "kha lia", "khana kha liya", "kha chuka", "kha chuki", "kar liya", "ho gaya", "nashta kar liya",
    "खा लिया", "खा ली", "खाना खा लिया", "खा चुका", "खा चुकी", "कर लिया", "हो गया", "नाश्ता कर लिया",
)


def _flat(text: str) -> list[str]:
    """Normalised words with the inner dots and dashes split off: "haan-ji" is two words, "medicines." is "medicines"."""
    return [word for token in _tokens(text or "") for word in re.split(r"[-./]+", token) if word]


# A "not" that belongs to how the patient FEELS ("I have taken them but I'm not feeling really well") is not a refusal.
_WELLBEING = (
    "not feeling really well", "not feeling very well", "not feeling so well", "not feeling that well", "not feeling too well",
    "not feeling well", "not feeling good", "not feeling great", "not feeling right", "not feeling really good", "not feeling so good",
    "not really well", "not very well", "not that well", "not so well", "not too well", "not well", "not really good", "not very good",
    "not that good", "not so good", "not too good", "not good", "not that bad", "not so bad", "not too bad", "not bad", "not fine",
    "theek nahi lag raha", "theek nahi lag rahi", "thik nahi lag raha", "thik nahi lag rahi", "achha nahi lag raha", "achha nahi lag rahi",
    "accha nahi lag raha", "accha nahi lag rahi", "acha nahi lag raha", "tabiyat theek nahi", "tabiyat thik nahi", "tabiyat achhi nahi",
    "ठीक नहीं लग रहा", "ठीक नहीं लग रही", "अच्छा नहीं लग रहा", "अच्छा नहीं लग रही", "तबीयत ठीक नहीं", "तबीयत अच्छी नहीं",
)


def _strip_wellbeing(flat: list[str]) -> list[str]:
    """The words without the wellbeing phrases ("not feeling well", "theek nahi lag raha"), longest first. "I have not taken it" stays."""
    kept = list(flat)
    for entry in sorted(_WELLBEING, key=lambda e: -len(e.split())):
        words = _tokens(entry)
        i = 0
        while words and i <= len(kept) - len(words):
            if kept[i : i + len(words)] == words:
                del kept[i : i + len(words)]
            else:
                i += 1
    return kept


def _veto(flat: list[str], ref: ReferenceData) -> str | None:
    """not_yet when a HARD VETO was said (a negation, "later", "will", a miss ...); unclear for a doubt or a question; else None.

    A doubt ("not sure", "pata nahi") is checked first because it holds a negation word. Everything else in the reply
    (filler, "I'm feeling better", "but", "after", "maybe", a medicine name) is ignored.
    """
    if _has(flat, list(_UNSURE_PHRASES)):
        return "unclear"
    flat = _strip_wellbeing(flat)
    if _later(flat, ref) or set(flat) & _VETO_WORDS or _has(flat, list(_VETO_PHRASES)):
        return "not_yet"
    if _question(flat):
        return "unclear"
    return None


def _question(flat: list[str]) -> bool:
    """A question opener ("did I take them", "have you called") that starts the reply or a new clause, not "yes I did, I took them"."""
    return any(start == 0 or flat[start - 1] != "i" for start, _ in _runs(flat, list(_QUESTION_OPENERS)))


def _soft_no(flat: list[str], ref: ReferenceData) -> bool:
    """A weaker negation ("no", "mat", "galat", "wrong") was said: not_yet when nothing positive was said beside it."""
    negation = {normalise(word) for word in ref.lexicon.get("negation", ())}
    return bool(set(flat) & (negation | _SOFT_NO))


def _had(flat: list[str], nouns: frozenset[str], verbs: frozenset[str] = frozenset({"had"})) -> bool:
    """A verb in `verbs` followed, past up to four determiners, by one of `nouns` ("had my medicines", "had all of the pills")."""
    for i, word in enumerate(flat):
        if word not in verbs:
            continue
        j = i + 1
        while j < len(flat) and j <= i + 4 and flat[j] in _DETERMINERS:
            j += 1
        if j < len(flat) and flat[j] in nouns:
            return True
    return False


def _ends_had(flat: list[str]) -> bool:
    """"yes I had", "I have had": "had" is the last word, so it stands for "had them"."""
    return flat[-1:] == ["had"]


def _did(flat: list[str]) -> bool:
    """"I did", "yes I did", "did it": not "what did the doctor say" (the questions "did you ..." are _question's)."""
    for i, word in enumerate(flat):
        if word != "did":
            continue
        before = flat[i - 1] if i else ""
        after = flat[i + 1] if i + 1 < len(flat) else ""
        if before not in _WH_WORDS and after not in _AFTER_DID:
            return True
    return False


def _plain_yes(flat: list[str]) -> bool:
    """A real yes word ("yes", "yeah", "haan", "haan ji bilkul"); never a bare "ok", "theek hai" or "ji"."""
    return bool(set(flat) & _PLAIN_YES_WORDS)


def _taken_signal(flat: list[str], ref: ReferenceData) -> bool:
    """A positive signal at the medicine question: a yes word, "took", "taken", "had my medicines", "I did", "le li", "kha liya"."""
    medicine_words = _MEDICINE_NOUNS - {"it", "them"}
    return (
        _has(flat, list(_TAKEN_PHRASES) + _intent_phrases(ref, "taken"))
        or _had(flat, _MEDICINE_NOUNS)
        or _had(flat, medicine_words, frozenset({"ate", "eaten"}))
        or _ends_had(flat)
        or _did(flat)
        or _plain_yes(flat)
    )


def _eaten_signal(flat: list[str], ref: ReferenceData) -> bool:
    """A positive signal at the meal question: the taken signals (a wrong "yes" here is harmless) and "ate", "finished", "kha liya"."""
    return (
        _has(flat, list(_EATEN_PHRASES) + _intent_phrases(ref, "eaten") + list(_TAKEN_PHRASES) + _intent_phrases(ref, "taken"))
        or _had(flat, _MEAL_NOUNS | _MEDICINE_NOUNS)
        or _ends_had(flat)
        or _did(flat)
        or _plain_yes(flat)
    )


_WEAK_TAKEN = ("i did", "yes i did", "had them")


def _meal_only(flat: list[str], ref: ReferenceData) -> bool:
    """The reply names a meal and no medicine word and no prescribed brand."""
    words = set(flat)
    if not words & (_MEAL_NOUNS - {"it"}):
        return False
    if words & (_MEDICINE_NOUNS - {"it", "them"}):
        return False
    brands = {b.split()[0] for b in ref.drugs_by_brand if b}
    return not words & brands


_EATING_WORDS = _norm_set(("kha", "khaya", "khaye", "खा", "खाया", "खाये"))


def _taken_strict(flat: list[str], ref: ReferenceData) -> bool:
    return _has(flat, [p for p in list(_TAKEN_PHRASES) + _intent_phrases(ref, "taken") if p not in _WEAK_TAKEN])


def dose_meaning(text: str, ref: ReferenceData) -> str:
    """taken, not_yet or unclear: at least one positive signal and no HARD VETO is taken (CALL-10, threat T-03-07).

    Positive signals: a yes ("yes", "yeah", "yep", "haan"), "took", "taken", "had my medicines/tablets/pills/dose", "had them",
    "I did", "le li", "kha liya" and their Devanagari forms. "I had my dinner" is not a medicine signal. Hard vetoes: "not",
    "nahi", "na", "haven't", "didn't", "don't", "never", "yet", "later", "will", "going to", "about to", "soon", "forgot",
    "bhool", "skip", "nope", "नहीं", "अभी नहीं", "बाद में", "भूल": they give not_yet and never taken. Everything else (filler,
    "I'm feeling better", "but", "lekin", "after", "abhi", "maybe", "wait") never blocks. A doubt ("not sure", "pata nahi") or
    a question ("did I take them?") is unclear. A hedge alone ("ok", "theek hai", "hmm", "maybe", "I think so"), noise and
    an empty reply hold no positive signal, so they are unclear and asked again; a bare "no" is not_yet.
    """
    flat = _flat(text)
    if not flat:
        return "unclear"
    veto = _veto(flat, ref)
    if veto:
        return veto
    if _meal_only(flat, ref):  # "Hi, I did have my breakfast.": a meal, no medicine word: only an explicit "took / taken / le li" counts
        no_eating = [w for w in flat if w not in _EATING_WORDS]  # "khana kha liya" is eating, not the medicine
        return "taken" if _taken_strict(no_eating, ref) else "unclear"
    if _taken_signal(flat, ref):
        return "taken"
    return "not_yet" if _soft_no(flat, ref) else "unclear"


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
    from app import symptoms  # the glossary's urgent tier (no negation filter: a false alarm is the safe error)

    urgent = [m for m in symptoms.find(text, negation=False) if m.tier == "urgent"]
    return urgent[0].id if urgent else None


def wants_stop(text: str, ref: ReferenceData) -> bool:
    """True only for an exact stop phrase ("stop calling me", "band karo"), never fuzzy, and never when the same reply
    also asks to be called later ("call mat karo, baad mein" is Not yet): a stop is permanent until demo reset (D-05)."""
    spoken = _tokens(text or "")
    if not spoken or not _has(spoken, _intent_phrases(ref, "stop_calls")):
        return False
    return not _later(spoken, ref)


def meal_meaning(text: str, ref: ReferenceData) -> str:
    """eaten, not_eaten or unclear at the meal question (D-P5): the same positive-signal-and-hard-veto reading as dose_meaning.

    Eaten-signals: "I had my dinner/lunch/breakfast", "I ate", "just ate", "already had", "finished", "khana kha liya",
    "kha liya", "I took them", "le li", "I did", a yes word, or a bare "ok" / "theek hai" (a yes-signal and no hedge word, see
    yes_reading). A hard veto ("not", "nahi", "yet", "later", "will", "soon", "forgot", "skip") gives not_eaten (a call-back is
    the safe result); "but", "lekin", "after", "abhi" and "maybe" are filler. A doubt ("not sure", "pata nahi"), a question
    ("did I have dinner?"), noise, "okay wait" and empty are unclear and asked once more. Nothing here records a dose.
    """
    flat = _flat(text)
    if not flat:
        return "unclear"
    veto = _veto(flat, ref)
    if veto == "unclear":
        return "unclear"
    if veto == "not_yet":
        return "not_eaten"
    if _eaten_signal(flat, ref):
        return "eaten"
    if _soft_no(flat, ref):
        return "not_eaten"
    # A yes-signal and no hedge ("Yes, you can.", "ok", "theek hai"): a wrong answer here is harmless. Never for "taken".
    if says_yes(flat, ref.lexicon, ref.intents):
        return "eaten"
    return "unclear"


def wants_repeat(text: str, ref: ReferenceData) -> bool:
    """A repeat phrase from either language ("repeat", "phir se", "dobara", "kya bola"), unless the reply also asks to be
    called later or says not yet ("call me again later" is not a repeat)."""
    spoken = _tokens(text or "")
    if not spoken or not _has(spoken, _intent_phrases(ref, "repeat")):
        return False
    return not _later(spoken, ref)


# Words that may surround a medicine's name in a question: "what is Pan", "Dolo kya hai".
_QUESTION_WORDS = frozenset(
    {"what", "is", "this", "it", "for", "the", "tablet", "medicine", "which", "one", "kya", "hai", "kaun", "si", "sa", "dawai", "ye", "kis", "liye", "है", "क्या"}
)


def which_one(text: str, items: list[DoseItem], ref: ReferenceData) -> int | str | None:
    """"all", an item's index, or None for a reply that is not a "which one?" question (CALL-09).

    A which_one phrase with an item's first name word also spoken names that item ("Dolo kya hai"); a which_one phrase alone
    asks about every item; a reply made only of one item's name words plus question or courtesy words ("Dolo?", "what is
    Pan") names that item. A name inside any other reply ("Dolo le li") is not a question.
    """
    spoken = _tokens(text or "")
    if not spoken:
        return None
    firsts = [(_tokens(item.name) or [""])[0] for item in items]
    named = [i for i, first in enumerate(firsts) if first and first in spoken]
    if _has(spoken, _intent_phrases(ref, "which_one")):
        return named[0] if named else "all"
    if named:
        allowed = set(_tokens(items[named[0]].name)) | _COURTESY | _QUESTION_WORDS
        if all(word in allowed for word in spoken):
            return named[0]
    return None


def variant(ref: ReferenceData, lang: str, base: str, seed: int) -> str:
    """One of base, base_2, base_3 ... (those the phrase file has), chosen by seed: consecutive seeds never repeat a line."""
    table = ref.phrases[lang]
    names = [base] + [f"{base}_{n}" for n in range(2, 6) if f"{base}_{n}" in table]
    return names[seed % len(names)]


def ask_again(unclear_count: int, lang: str, ref: ReferenceData) -> list[Say]:
    """The medicine question once more, kindly; from the second unclear reply the line is a different one and the taps are
    pointed out too (CALL-10)."""
    if unclear_count >= 2:
        return [_say(ref, lang, "dose_ask_again_2"), _say(ref, lang, "dose_tap_hint")]
    return [_say(ref, lang, "dose_ask_again")]


def safety_lines(warning: bool, stop: bool, lang: str, ref: ReferenceData, redirect: Say | None = None) -> list[Say]:
    """What Nadi says as a safety reply ends the call: the 108 line when a warning was heard, then, for a stop, the
    existing goodbye (setup_refused). A warning and a stop in one reply say both, the 108 line first. `redirect` is the
    emergency line (app/emergency: "I'm alerting {caregiver} right now ... call 108") that replaces the plain 108 line when
    the family's rules let Nadi contact the caregiver."""
    lines = []
    if warning:
        lines.append(redirect or _say(ref, lang, "call_warning"))
    if stop:
        lines.append(_say(ref, lang, "setup_refused"))
    return lines


# -- the scripted conversation (plan 03-05, D-P5, CALL-04..06, CALL-09) ----------------------------------------------
#
# A dose call is a small state machine over what the patient meant: the after-food meal call asks about the meal first,
# then the after-meal medicine question. Nothing is stored but the meaning of each turn
# (call_turns.intent), so the conversation is rebuilt by replaying those meanings (replay). Pure: no clock, DB or network.


@dataclass(frozen=True)
class Script:
    """Everything the lines of one dose call are built from (the slot's snapshot and the patient's name)."""

    items: tuple[DoseItem, ...]
    meal: str
    phase: str
    attempt: int
    lang: str
    name: str
    checkin: tuple[str, ...] = ()  # the check-in questions planned for this call (feeling, walk, water), in order; usually empty
    followup: tuple[str, ...] = ()  # (phrase id, symptom id, when key) of the memory follow-up that opens this call; usually empty


@dataclass(frozen=True)
class Conv:
    """Where the conversation stands: the question being asked, how often it came back unclear, and Nadi's last lines."""

    step: Step
    unclear: int
    last: tuple[Say, ...]
    back: str = "meds"  # the question to come back to after a symptom (step "escalate" only)


@dataclass(frozen=True)
class Advance:
    """What one patient meaning does: the new state, what Nadi says, and the call outcome when the call ends."""

    conv: Conv
    say: list[Say]
    outcome: str | None = None
    dose_outcome: str | None = None  # "taken" while the call stays open for a check-in: the dose is settled, the call is not ended


# Patient rows that end a call by the safety path (03-02); replaying them changes nothing.
_SAFETY_INTENTS = frozenset({"stop", "warning"})


def first_step(script: Script) -> Step:
    """"meal" for an after-food first call of breakfast, lunch or dinner that holds an after-food medicine; else "meds"."""
    asks = (
        script.attempt == 1
        and script.phase == "after"
        and script.meal in MEAL_QUESTION_MEALS
        and any(item.food == "PC" for item in script.items)
    )
    return "meal" if asks else "meds"


def _meal_noun(script: Script, ref: ReferenceData) -> str:
    return _ph(ref, script.lang, f"meal_plain_{script.meal}")


def _meal_ask(script: Script, ref: ReferenceData) -> Say:
    return _say(ref, script.lang, "dose_meal_ask", meal=_meal_noun(script, ref))


def _meds_line(script: Script, ref: ReferenceData) -> Say:
    """The medicine line that follows the meal chat: "It's time for your medicines: ..., after dinner. Have you taken them?"."""
    return _say(
        ref,
        script.lang,
        "dose_meds",
        items=items_text(list(script.items), script.lang, ref),
        when=_when(script.meal, script.phase, script.lang, ref),
    )


def _meal_meds_line(script: Script, ref: ReferenceData) -> Say:
    """After "yes, I ate": "Did you take your after-lunch medicines? Dolo 650, one tablet"."""
    return _say(
        ref,
        script.lang,
        "dose_meal_meds",
        meal=_ph(ref, script.lang, f"meal_{script.meal}"),  # the form that reads before "के बाद" in Hindi
        items=items_text(list(script.items), script.lang, ref),
    )


def _before_open(script: Script, ref: ReferenceData) -> Say:
    return _say(
        ref,
        script.lang,
        "dose_before_open_morning" if _morning(script.meal) else "dose_before_open",
        meal=_ph(ref, script.lang, f"meal_{script.meal}"),
        items=items_text(list(script.items), script.lang, ref),
    )


def _after_followup(script: Script, ref: ReferenceData) -> tuple[Step, list[Say]]:
    """The first routine question once the memory follow-up is done (the greeting was already said): meal chat, else the medicines."""
    step = first_step(script)
    return step, [_meal_ask(script, ref) if step == "meal" else _meds_line(script, ref)]


def start(script: Script, ref: ReferenceData) -> Conv:
    """The call as it opens: greeting and meal question, or straight to the medicines (before-food, bedtime, re-call).
    With a memory follow-up planned: the greeting, then the one follow-up line, before any routine question."""
    if script.followup:
        phrase_id, symptom, when = script.followup
        greet = "dose_greet_morning" if _morning(script.meal) else "dose_greet"
        last = [_say(ref, script.lang, greet, name=(script.name.split() or [""])[0]),
                memory.followup_say(ref, script.lang, phrase_id, symptom or None, when)]
        return Conv(step="followup", unclear=0, last=tuple(last))
    step = first_step(script)
    if step == "meal":
        greet = "dose_greet_morning" if _morning(script.meal) else "dose_greet"
        last = [_say(ref, script.lang, greet, name=(script.name.split() or [""])[0]), _meal_ask(script, ref)]
    elif script.attempt == 1 and script.phase == "before":
        last = [_before_open(script, ref)]
    else:
        last = opening(list(script.items), script.meal, script.phase, script.attempt, script.lang, ref)
    return Conv(step=step, unclear=0, last=tuple(last))


def _purpose_line(item: DoseItem, lang: str, ref: ReferenceData) -> Say:
    """A safe purpose from drugs.csv or "as advised by your doctor": the rule of setup._purpose (copied, not imported).

    The purpose is told only for a medicine whose sensitivity is none; Hindi uses data/purposes_hi.json wording, and a
    purpose with no Hindi wording is told as advised by the doctor. No tablet appearance is ever said (T-03-29).
    """
    row = ref.drugs_by_brand.get((item.matched_brand or "").lower())
    if row is not None and row.sensitivity == "none" and row.patient_purpose:
        wording = row.patient_purpose if lang == "en" else ref.purposes.get(row.patient_purpose)
        if wording:
            return _say(ref, lang, "setup_purpose", purpose=wording)
    return _say(ref, lang, "setup_advised")


def about_lines(items: list[DoseItem], lang: str, ref: ReferenceData) -> list[Say]:
    """For each item: brand and generic, then the safe purpose; an unmatched medicine only gets "no more details"."""
    lines: list[Say] = []
    for item in items:
        row = ref.drugs_by_brand.get((item.matched_brand or "").lower())
        if row is None or not row.generic_ingredients:
            lines.append(_say(ref, lang, "dose_about_unknown", name=item.name))
            lines.append(_say(ref, lang, "setup_advised"))
        else:
            lines.append(_say(ref, lang, "dose_about", name=item.name, generic=row.generic_ingredients))
            lines.append(_purpose_line(item, lang, ref))
    return lines


def _short_question(conv: Conv, script: Script, ref: ReferenceData) -> Say:
    """The current question again, short: after an explanation Nadi asks what it was asking."""
    if conv.step == "meal":
        return _meal_ask(script, ref)
    return _say(ref, script.lang, "dose_ask_again")


def _which_items(intent: str, script: Script) -> list[DoseItem]:
    """which_one:<index> names that item, which_one:all (or anything out of range) names every item of the call."""
    _, _, which = intent.partition(":")
    if which.isdigit() and int(which) < len(script.items):
        return [script.items[int(which)]]
    return list(script.items)


def advance(conv: Conv, intent: str, script: Script, ref: ReferenceData, soft: int | None = None) -> Advance:
    """The whole conversation table (D-P5). `intent` is what the patient meant: eaten, not_eaten, taken,
    not_yet, taken_check, unclear, no_speech, repeat or which_one:<index|all>. An intent the current question does not
    offer counts as unclear, so no path can record a dose by accident (T-03-25, T-03-27)."""
    lang = script.lang
    if intent in _SAFETY_INTENTS or intent == "repeat":
        return Advance(conv, list(conv.last))
    if intent.startswith("which_one"):
        say = [*about_lines(_which_items(intent, script), lang, ref), _short_question(conv, script, ref)]
        return Advance(replace(conv, last=tuple(say)), say)

    if intent in ("symptom", "fu_same", "symptom_not_yet"):  # a symptom was mentioned (or the follow-up answer was "same or worse"): acknowledge, tell the caregiver (the caller), offer the closed choice
        back = conv.back if conv.step == "escalate" else conv.step
        if intent == "symptom_not_yet":
            back = "not_yet"  # she already answered the medicine question ("not yet"): never ask it again after the symptom flow
        say = [_say(ref, lang, "sym_alert"), _say(ref, lang, "in_escalate")]
        return Advance(Conv("escalate", conv.unclear, tuple(say), back), say)  # type: ignore[arg-type]
    if conv.step == "escalate":
        if intent == "esc_doctor":  # the caller alerts the caregiver; the choice stays open and nothing else is asked yet
            say = [_say(ref, lang, "in_doctor")]
            return Advance(replace(conv, last=tuple(say)), say)
        back = conv.back
        if back == "not_yet":  # the medicine answer was given with the symptom: close as a normal not yet (the caller adds the memory line)
            say = ([_say(ref, lang, "in_no")] if intent == "esc_no" else []) + closing("not_yet", script.attempt, lang, ref, script.meal, script.phase)
            return Advance(replace(conv, last=tuple(say)), say, "not_yet")
        if back == "followup":  # the follow-up is done: on to the first routine question
            back, questions = _after_followup(script, ref)
        elif back == "meal":
            questions = [_meal_ask(script, ref)]
        elif back in CHECKIN_STEPS:
            questions = [_say(ref, lang, back)]
        else:
            questions = [_say(ref, lang, "dose_ask_again")]
        say = ([_say(ref, lang, "in_no")] if intent == "esc_no" else []) + questions
        return Advance(Conv(back, 0, tuple(say)), say)  # type: ignore[arg-type]

    if conv.step == "followup":  # better: a glad line; unclear, silence or a tap to skip: just move on. Either way the first question follows
        step, questions = _after_followup(script, ref)
        say = ([_say(ref, lang, "ack_feeling_good")] if intent == "fu_better" else []) + questions
        return Advance(Conv(step, 0, tuple(say)), say)

    if conv.step == "meal":
        if intent == "eaten":
            say = [_meal_meds_line(script, ref)]
            return Advance(Conv("meds", 0, tuple(say)), say)
        if intent == "not_eaten":
            say = [_say(ref, lang, "dose_not_eaten", meal=_meal_noun(script, ref))]
            return Advance(replace(conv, last=tuple(say)), say, "not_eaten")
        unclear = conv.unclear + 1
        if unclear >= 2:  # the meal chat never blocks a dose: a second unclear reply goes on to the medicines, said plainly
            say = [_say(ref, lang, "dose_bridge_meds"), _meds_line(script, ref)]
            return Advance(Conv("meds", 0, tuple(say)), say)
        say = [_say(ref, lang, "dose_meal_ask_again", meal=_meal_noun(script, ref))]
        return Advance(Conv("meal", unclear, tuple(say)), say)

    if soft is not None and intent == "unclear" and conv.step in ("meal", "meds"):
        # The patient told how they feel instead of answering: the same question again, gently, and not counted as a failure.
        if conv.step == "meal":
            say = [_say(ref, lang, variant(ref, lang, "dose_meal_ask_soft", soft), meal=_meal_noun(script, ref))]
        else:
            say = [_say(ref, lang, variant(ref, lang, "dose_ask_soft", soft))]
        return Advance(replace(conv, last=tuple(say)), say)

    if conv.step in CHECKIN_STEPS:
        kinds = [f"checkin_{kind}" for kind in script.checkin]
        at = kinds.index(conv.step) if conv.step in kinds else len(kinds)
        if at + 1 < len(kinds):  # the next planned question; the answer to this one is acknowledged by the caller
            say = [_say(ref, lang, kinds[at + 1])]
            return Advance(Conv(kinds[at + 1], 0, tuple(say)), say)  # type: ignore[arg-type]
        say = [_say(ref, lang, "checkin_end")]
        return Advance(replace(conv, last=tuple(say)), say, "taken")

    if intent == "taken" and conv.step == "meds" and script.checkin:
        say = [_say(ref, lang, "dose_taken"), _say(ref, lang, f"checkin_{script.checkin[0]}")]
        return Advance(Conv(f"checkin_{script.checkin[0]}", 0, tuple(say)), say, None, "taken")  # type: ignore[arg-type]

    if intent in ("taken", "not_yet"):
        say = closing(intent, script.attempt, lang, ref, script.meal, script.phase)
        return Advance(replace(conv, last=tuple(say)), say, intent)
    unclear = conv.unclear + 1
    if intent == NO_SPEECH and conv.unclear >= 2:  # the third silence: end politely, call again later (a missed answer, no alert)
        say = [_say(ref, lang, "dose_silence_end")]
        return Advance(replace(conv, last=tuple(say)), say, "not_yet")
    if intent == TAKEN_CHECK:  # a model's "taken" is only ever a question: it never ends the call (T-03-25)
        say = [_say(ref, lang, "dose_confirm_taken")]
        if unclear >= 2:
            say.append(_say(ref, lang, "dose_tap_hint"))
        return Advance(Conv("meds", unclear, tuple(say)), say)
    say = ask_again(unclear, lang, ref)
    return Advance(Conv("meds", unclear, tuple(say)), say)


def replay(script: Script, intents: list[str], ref: ReferenceData) -> Conv:
    """The conversation as it stands after the call's earlier patient meanings, in order (the stored call_turns)."""
    conv = start(script, ref)
    for intent in intents:
        conv = advance(conv, intent, script, ref).conv
    return conv


# -- understanding an unclear reply with a model (plan 03-05, D-P7) -----------------------------------------------------
#
# Only when the deterministic reading is unclear at the meal or medicine question and a live key exists, sarvam-105b is
# asked to choose ONE meaning from a closed list. It never writes what the patient hears, is never asked about warning
# words or stops (those stay deterministic, D-04), and a "taken" from it is never recorded (T-03-25). The system prompt is
# a fixed constant with no user data and no medicine name; the text sent holds the question and the reply only.

UNDERSTAND_SYSTEM = (
    "You read one short reply to a question in a medicine-reminder phone call. "
    "Answer only with JSON of the form {\"meaning\": <one value from the allowed list>}. "
    "Choose the single meaning that the reply clearly expresses. "
    "Answer \"unclear\" whenever you are unsure; never guess. "
    "Personal details in the reply are replaced by placeholders such as <NAME>; ignore them."
)

_UNDERSTAND_MEANINGS = {
    "meal": ("eaten", "not_eaten", "repeat", "which_one", "unclear"),
    "meds": ("taken", "not_yet", "repeat", "which_one", "unclear"),
}


def understand_schema(step: str) -> dict[str, Any]:
    """The JSON schema of the model's answer: one meaning from the step's closed list (no warning, no stop)."""
    return {
        "type": "object",
        "properties": {"meaning": {"type": "string", "enum": list(_UNDERSTAND_MEANINGS[step])}},
        "required": ["meaning"],
        "additionalProperties": False,
    }


def understand_question(step: str, script: Script, ref: ReferenceData) -> str:
    """The question the patient was just asked, in English, for the model: the meal question or the medicine question.
    It holds a meal word and no medicine name."""
    if step == "meal":
        return readback.fill(_ph(ref, "en", "dose_meal_ask"), meal=_ph(ref, "en", f"meal_plain_{script.meal}"))
    return _ph(ref, "en", "dose_ask_again")


def from_model(step: str, answer: object) -> str | None:
    """The intent a model answer stands for, or None. The answer must be a dict with exactly the key "meaning" and a value
    in the step's list. "taken" becomes taken_check (a question, never a dose), "which_one" asks about every medicine,
    "unclear" and anything invalid are None (the ordinary unclear path)."""
    if step not in _UNDERSTAND_MEANINGS or not isinstance(answer, dict) or set(answer) != {"meaning"}:
        return None
    meaning = answer["meaning"]
    if not isinstance(meaning, str) or meaning not in _UNDERSTAND_MEANINGS[step] or meaning == "unclear":
        return None
    if meaning == "taken":
        return TAKEN_CHECK
    if meaning == "which_one":
        return "which_one:all"
    return meaning
