"""Small talk before a prescription exists (quick task quick-chat-home).

Pure: no I/O, no clock, nothing from the database. The patient opens Nadi and types or says "Hi"; that must be answered
like a person would, never read as a medicine name. Every reply is a fixed template in data/phrases_{en,hi}.json (the
Hindi lines are not native-reviewed); nothing here is written by a model.

`route_text` decides what a message is, in this order (the caller has already checked the warning words):

1. the typed-medicine parser finds a drugs.csv brand with an exact match: it is a medicine line ("medicines");
2. a greeting (hi, hello, hey, namaste, namaskar, good morning, ...): the greeting reply;
3. a mention of the doctor, the prescription or medicines (including "dawai"): the get-well reply;
4. a near (fuzzy) drugs.csv match: a medicine line, which the existing typed flow will ask about;
5. anything else: the fixed "send a photo or type the names" reply.

The near match comes after the greeting and the mention checks so a short greeting that happens to sound like a brand
can never become a medicine doubt; an exact match comes first so "I took Dolo 650 after the doctor" is still a medicine.
"""

import unicodedata

from app.refdata.loader import ReferenceData, phrase
from app.rx.model import Ctx
from app.rx.readback import fill
from app.rx.typed import parse_medicine, split_medicines

MEDICINES = "medicines"
GREETING = "greeting"
HEALTH = "health"
OTHER = "other"

GREETING_ID = "smalltalk_greeting"
HEALTH_ID = "smalltalk_health"
OTHER_ID = "smalltalk_other"

# One greeting is a run of these words ("good morning", "hi", "namaste"); the rest of the message may only be
# politeness words, so "hi, I took Dolo" is not a greeting and "hello nadi" is.
_GREETING_WORDS = {
    ("hi",), ("hii",), ("hiii",), ("hello",), ("hey",), ("hallo",), ("helo",), ("hola",), ("namaste",), ("namaskar",),
    ("namaskaram",), ("namastey",), ("pranam",), ("salaam",), ("sat", "sri", "akal"), ("good", "morning"),
    ("good", "afternoon"), ("good", "evening"), ("good", "night"), ("suprabhat",),
    ("नमस्ते",), ("नमस्कार",), ("हेलो",), ("हैलो",), ("हाय",), ("हे",), ("प्रणाम",), ("सुप्रभात",), ("शुभ", "प्रभात"),
    ("शुभ", "संध्या"), ("शुभ", "रात्रि"),
}  # fmt: skip
_POLITE_WORDS = frozenset(
    {"nadi", "there", "ji", "sir", "madam", "maam", "everyone", "friend", "again", "नादी", "जी", "सब", "दोस्त", "फिर"}
)
# A mention of the doctor, the prescription or medicines, in English, Hinglish and Hindi.
_HEALTH_WORDS = frozenset(
    {
        "doctor", "doctors", "dr", "prescription", "prescriptions", "medicine", "medicines", "medication", "medications",
        "dawai", "dawa", "dawaai", "dawaiyan", "dawayein", "davai", "davaai", "dava", "davaiyan",
        "डॉक्टर", "डाक्टर", "दवाई", "दवा", "दवाइयाँ", "दवाइयां", "दवाईयां", "पर्ची",
    }
)  # fmt: skip


def _words(text: str) -> list[str]:
    """Lower-case words of a message: punctuation and symbols split words, Devanagari marks stay inside a word."""
    folded = unicodedata.normalize("NFKC", text or "").casefold()
    kept = "".join(" " if unicodedata.category(ch)[0] in "PSZC" else ch for ch in folded)
    return kept.split()


_SAID_LEAD = (("i", "said"), ("i", "just", "said"), ("i", "was", "saying"), ("मैंने", "कहा"), ("maine", "kaha"), ("maine", "bola"))


def is_greeting(text: str) -> bool:
    """True when the whole message is a greeting, optionally followed by politeness words only ("I said hello" counts)."""
    words = _words(text)
    for lead in _SAID_LEAD:  # "I said hello": the patient repeating the greeting they were not answered
        if tuple(words[: len(lead)]) == lead and len(words) > len(lead):
            words = words[len(lead):]
            break
    for phrase_words in sorted(_GREETING_WORDS, key=len, reverse=True):
        size = len(phrase_words)
        if tuple(words[:size]) == phrase_words:
            return all(word in _POLITE_WORDS or (word,) in _GREETING_WORDS for word in words[size:])
    return False


def mentions_health(text: str) -> bool:
    """True when the message names the doctor, the prescription or medicines."""
    return any(word in _HEALTH_WORDS for word in _words(text))


def medicine_match(text: str, ctx: Ctx) -> str | None:
    """"exact" when a typed chunk names a drugs.csv brand, "near" when one is only close to a brand, else None."""
    best: str | None = None
    for chunk in split_medicines(text, ctx):
        brand = parse_medicine(chunk, ctx).get("brand")
        if brand is None:
            continue
        tier = ctx.matcher.match(brand).tier
        if tier == "exact":
            return "exact"
        if tier == "near":
            best = "near"
    return best


def route_text(text: str, ctx: Ctx) -> str:
    """MEDICINES, GREETING, HEALTH or OTHER for a message with no warning word in it (order in the module docstring)."""
    found = medicine_match(text, ctx)
    if found == "exact":
        return MEDICINES
    if is_greeting(text):
        return GREETING
    if mentions_health(text):
        return HEALTH
    if found == "near":
        return MEDICINES
    return OTHER


def first_name(name: str) -> str:
    """The patient's first name as saved ("Asha Devi" is "Asha"); an empty name is a plain "there"."""
    parts = (name or "").split()
    return parts[0] if parts else "there"


def reply(kind: str, lang: str, patient_name: str, ref: ReferenceData) -> str:
    """The fixed line for GREETING, HEALTH or OTHER."""
    if kind == GREETING:
        return fill(phrase(ref, lang, GREETING_ID), name=first_name(patient_name))
    return phrase(ref, lang, HEALTH_ID if kind == HEALTH else OTHER_ID)
