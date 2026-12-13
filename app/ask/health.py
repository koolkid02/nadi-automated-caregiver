"""Is an utterance Nadi could not understand still about health? (word lists only; never a model, never a diagnosis)

Health-related means: a symptom glossary match (either tier), a medicine reaction, side effect, swallowing trouble or
running out, a mention of a doctor, hospital, pain or injury, or words for feeling bad. Only those keep the "tell the
caregiver" flow. Anything else Nadi cannot read is asked again gently and nobody is alerted. A merely question-shaped
utterance is NOT health-related.
"""

from __future__ import annotations

import re
from pathlib import Path

from app import symptoms

# Latin words are matched as whole words; Devanagari words as substrings (Hindi inflects heavily).
_LATIN = {
    "doctor", "dr", "hospital", "clinic", "pain", "painful", "ache", "aching", "hurt", "hurts", "hurting", "injury", "injured",
    "wound", "bleeding", "blood", "swelling", "swollen", "fever", "vomit", "vomiting", "nausea", "dizzy", "rash", "itching",
    "allergy", "allergic", "reaction", "unwell", "sick", "ill", "weak", "weakness", "swallow", "choking", "sleepless",
    "dard", "dukh", "chot", "ulti", "bukhar", "chakkar", "kamzori", "bimar", "bimari", "tabiyat", "tabiyat", "nigal", "nigalna",
    "davai", "dawai", "dawa", "khatam",
}
_LATIN_PHRASES = (
    "side effect", "side effects", "not well", "not feeling well", "feel bad", "feeling bad", "feel sick", "feeling sick",
    "feel weak", "cannot swallow", "can't swallow", "ran out", "run out", "running out", "medicine is over", "medicines are over",
    "ठीक नहीं", "thik nahi", "theek nahi", "accha nahi", "acha nahi", "achha nahi", "tabiyat kharab", "tabiyat theek",
    "dawai khatam", "dawa khatam", "davai khatam", "nigal nahi",
)
_DEVANAGARI = (
    "डॉक्टर", "अस्पताल", "हॉस्पिटल", "दर्द", "चोट", "खून", "सूजन", "बुखार", "उल्टी", "चक्कर", "घबराहट", "कमज़ोरी", "कमजोरी",
    "बीमार", "तबीयत", "तबियत", "एलर्जी", "खुजली", "निगल", "दवा खत्म", "दवाई खत्म", "दवा ख़त्म", "दवाई ख़त्म", "साइड इफ", "ठीक नहीं",
    "अच्छा नहीं", "अच्छी नहीं", "खराब", "ख़राब",
)
_WORD = re.compile(r"[\w']+", re.UNICODE)


def is_health(text: str, data_dir: Path | str | None = None) -> bool:
    low = (text or "").lower()
    if not low.strip():
        return False
    if any(w in low for w in _DEVANAGARI):
        return True
    words = set(_WORD.findall(low))
    if words & _LATIN:
        return True
    if any(p in low for p in _LATIN_PHRASES):
        return True
    try:
        return bool(symptoms.find(text, data_dir))
    except Exception:  # noqa: BLE001
        return False
