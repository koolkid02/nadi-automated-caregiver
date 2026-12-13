"""What the patient said on a call, as rows: call_events (every intent) and activity_events (meal, walk, water, feeling).

Deterministic and keyword-based, English and Hindi (Latin script and Devanagari), read from data/event_phrases.json
(token-run matching, no model). Intents: took_dose, missed_dose, ate, skipped_meal, walked, drank, feeling, order_request,
stop, urgent_symptom, other. Only a skipped meal, an urgent symptom and an order request ever raise an alert (rules.py).
Nothing here commits: the caller owns the transaction.
"""

import json
import sqlite3
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from app import profile_settings, profile_flags
from app.alerts import rules
from app import symptoms
from app.calls import dose
from app.clock import IST  # noqa: F401  (kept for callers that format local times)
from app.config import Settings
from app.refdata.loader import ReferenceData

INTENTS = ("took_dose", "missed_dose", "ate", "skipped_meal", "walked", "feeling", "order_request", "stop", "urgent_symptom", "other")
PHRASE_FILE = "event_phrases.json"
# Phrase-file intent -> (call_events intent, activity kind, activity value)
_MAP = {
    "urgent_symptom": ("urgent_symptom", None, None),
    "order_request": ("order_request", None, None),
    "refill_damaged": ("order_request", None, None),  # same call-event intent; the alert reason differs
    "skipped_meal": ("skipped_meal", "meal", "skipped"),
    "missed_dose": ("missed_dose", None, None),
    "took_dose": ("took_dose", None, None),
    "ate": ("ate", "meal", "ate"),
    "walked": ("walked", "walk", "walked"),
    "drank": ("other", "water", "drank"),
    "feeling_good": ("feeling", "feeling", "good"),
    "feeling_bad": ("feeling", "feeling", "unwell"),
}
_PRIORITY = tuple(_MAP)  # file order is the match order


# Words that may sit between a feeling and its label without changing it: "feeling very / really / a lot of tired", "I have a headache".
_FILLER = frozenset({
    "very", "really", "so", "quite", "too", "a", "an", "lot", "lots", "of", "bit", "little", "though", "just", "also", "again",
    "bahut", "bohot", "boht", "kaafi", "thoda", "thodi", "bilkul", "zyada", "jyada", "bhi",
    "बहुत", "काफी", "काफ़ी", "थोड़ा", "थोड़ी", "ज़्यादा", "ज्यादा", "भी",
})


def _readings_of(text: str) -> list[list[str]]:
    """The word list of a reply, and the same list without the filler words, so a phrase matches either way."""
    spoken = dose._tokens(text or "")
    stripped = [w for w in spoken if w not in _FILLER]
    return [spoken, stripped] if stripped != spoken else [spoken]


@lru_cache(maxsize=4)
def _load(path: str) -> dict[str, dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {k: v for k, v in data["intents"].items() if not k.startswith("_")}


def phrases(data_dir: Path | str | None = None) -> dict[str, dict[str, Any]]:
    return _load(str(Path(data_dir if data_dir is not None else Settings().nadi_data_dir) / PHRASE_FILE))


def matched(text: str, ref: ReferenceData | None = None, data_dir: Path | str | None = None) -> list[str]:
    """Phrase-file intent names the words contain, most important first; a negated pair keeps only the negative one."""
    readings = _readings_of(text)
    spoken = readings[0]
    if not spoken:
        return []
    table = phrases(data_dir)
    found = [
        name
        for name in _PRIORITY
        if name in table and any(dose._has(r, table[name].get(lang, [])) for r in readings for lang in ("en", "hi"))
    ]
    if "order_request" not in found and "refill_damaged" not in found and (_ran_out(spoken) or _wants_order(spoken)):
        found.append("order_request")
    if "urgent_symptom" not in found and ref is not None and dose.find_warning(text, ref) is not None:
        found.insert(0, "urgent_symptom")
    if "urgent_symptom" in found and "refill_damaged" in found and _fall_is_the_box(spoken, table, ref, text):
        found.remove("urgent_symptom")  # "dabba gir gaya": the box fell, not the patient
    if "refill_damaged" in found and "order_request" in found:
        found.remove("order_request")  # one card: the damaged or lost reason is the more specific one
    if "skipped_meal" in found and "ate" in found:
        found.remove("ate")
    if "missed_dose" in found and "took_dose" in found:
        found.remove("took_dose")
    if "feeling_bad" in found and "feeling_good" in found:
        found.remove("feeling_good")
    return found


_STOCK_NOUNS = {
    "medicine", "medicines", "medication", "medications", "prescription", "prescriptions", "rx", "refill", "refills", "tablet", "tablets", "pill", "pills", "capsule", "capsules",
    "stock", "supply", "dawai", "dawaiyan", "dawa", "goli", "goliyan", "दवाई", "दवा", "दवाइयाँ", "दवाईयाँ", "गोली", "गोलियाँ", "गोलियां",
}
_STOCK_NOUNS |= {"दवाइयां", "दवाईयां", "दवाइयाँ", "दवाईयाँ", "गोलियां", "गोलियाँ"}
_STOCK_GONE = {"over", "finished", "finish", "gone", "empty", "exhausted", "ended", "khatam", "khatm", "खत्म"}
_STOCK_AUX = {"are", "is", "were", "was", "got", "get", "have", "has", "been", "ho", "gayi", "gaye", "hai", "hain", "हो", "गई", "गए", "है", "हैं"}
_STOCK_NEG = {"not", "nahi", "nahin", "never", "isnt", "arent", "haven't", "नहीं"}


def _ran_out(spoken: list[str]) -> bool:
    """"my medicines are over", "the tablets got finished", "they are over" after naming the medicine, "no more tablets left".

    A medicine word, then within a few words a word for gone. "over" and the other plain words need a helper word between
    ("are over", "got finished"), so "I took them over dinner" is not a refill request; a "not" in front cancels it."""
    for i, word in enumerate(spoken):
        if word in _STOCK_GONE:
            before = spoken[max(0, i - 6):i]
            if not any(w in _STOCK_NOUNS for w in before):
                continue
            if any(w in _STOCK_NEG for w in spoken[max(0, i - 2):i]):
                continue
            if word in {"empty", "gone", "khatam", "khatm", "खत्म"} or any(w in _STOCK_AUX for w in spoken[max(0, i - 3):i]):
                return True
    joined = " ".join(spoken)
    return any(p in joined for p in (
        "no more tablets", "no more medicine", "no more pills", "none left", "nothing left", "no tablets left", "no medicine left",
        "last medicine", "last tablet", "last pill", "last dose", "last capsule", "last strip", "last one i have", "last one left",
        "last one that i have", "last medicines", "last tablets", "last pills",
        "aakhri dawai", "aakhri dawa", "aakhri goli", "aakhri dose", "akhri dawai", "akhri dawa", "akhri goli", "akhri dose",
        "last dawai", "last goli", "आखिरी दवा", "आखिरी दवाई", "आखिरी गोली", "आखरी दवा", "आखरी दवाई", "आखरी गोली", "आखिरी खुराक",
    ))


_ORDER_VERBS = {
    "order", "reorder", "re-order", "refill", "restock", "buy", "purchase", "mangwa", "mangwao", "mangwana", "mangva", "manga", "mangao",
    "मंगा", "मंगवा", "मँगा", "मँगवा", "मंगाओ", "मंगवाओ", "मंगाना", "मंगवाना", "ख़रीद", "खरीद",
}
_MORE_WORDS = {"more", "extra", "another", "aur", "और", "zyada"}
_ORDER_NEG = {"not", "dont", "don't", "no", "never", "nahi", "nahin", "नहीं", "mat", "मत", "cancel"}
_ORDER_FILLER = {"of", "my", "the", "some", "few", "a", "all", "these", "those", "meri", "mere", "मेरी", "मेरे", "thodi", "thodi"}


def _wants_order(spoken: list[str]) -> bool:
    """"can you reorder my medicines", "order my tablets", "I need more medicines", "refill my prescription", "dawai mangwa do".

    An ordering word near a medicine word, or "more" straight before one. "tell me more about my medicines" is not an order,
    and a "not" or "don't" in front cancels it."""
    for i, word in enumerate(spoken):
        if word in _ORDER_VERBS:
            near = spoken[max(0, i - 3): i + 7]
            if not any(w in _STOCK_NOUNS for w in near):
                continue
            if any(w in _ORDER_NEG for w in spoken[max(0, i - 3): i]):
                continue
            return True
        if word in _MORE_WORDS:
            j = i + 1
            while j < len(spoken) and spoken[j] in _ORDER_FILLER:
                j += 1
            if j < len(spoken) and spoken[j] in _STOCK_NOUNS:
                before = spoken[max(0, i - 4): i]
                if any(w in {"about", "tell", "explain", "know", "have", "has", "got", "left", "still", "enough"} for w in before) or any(w in _ORDER_NEG for w in before):
                    continue
                return True
    return False


def _fall_is_the_box(spoken: list[str], table: dict[str, dict[str, Any]], ref: ReferenceData | None, text: str) -> bool:
    """True when every urgent phrase heard lies inside a damaged-or-lost phrase and no warning word is present."""
    if ref is not None and dose.find_warning(text, ref) is not None:
        return False
    damaged = [span for lang in ("en", "hi") for span in dose._runs(spoken, table["refill_damaged"].get(lang, []))]
    urgent = [span for lang in ("en", "hi") for span in dose._runs(spoken, table["urgent_symptom"].get(lang, []))]
    return bool(urgent) and all(any(d[0] <= u[0] and u[1] <= d[1] for d in damaged) for u in urgent)


def feeling_label(text: str, data_dir: Path | str | None = None) -> str | None:
    """The symptom id (knee_pain, headache, chest_pain, ...) the words carry, first in glossary order, else None.
    One reader for the whole product: data/symptoms.json through app.symptoms."""
    found = symptoms.find(text or "", data_dir)
    return found[0].id if found else None


def feeling_labels(text: str, data_dir: Path | str | None = None) -> list[str]:
    """Every symptom id the words carry (several symptoms in one sentence), same reader as feeling_label."""
    return symptoms.ids(text or "", data_dir)


def classify(text: str, ref: ReferenceData | None = None, data_dir: Path | str | None = None) -> list[str]:
    """The call-event intents the words carry (stop included, 'other' when nothing matched)."""
    names = matched(text, ref, data_dir)
    intents = [_MAP[name][0] for name in names]
    if ref is not None and dose.wants_stop(text, ref):
        intents.append("stop")
    unique = list(dict.fromkeys(intents))
    return unique or ["other"]


def record_call_event(conn: sqlite3.Connection, patient: dict[str, Any], call_id: int | None, intent: str, quote: str | None, now_iso: str) -> int:
    if intent not in INTENTS:
        raise ValueError(f"unknown intent {intent!r}")
    cur = conn.execute(
        "INSERT INTO call_events (patient_id, call_id, intent, quote, at) VALUES (?, ?, ?, ?, ?)",
        (int(patient.get("id") or 1), call_id, intent, quote, now_iso),
    )
    return int(cur.lastrowid)


def record_activity(conn: sqlite3.Connection, patient: dict[str, Any], kind: str, value: str | None, quote: str | None,
                    now_iso: str, call_id: int | None = None, label: str | None = None, quote_en: str | None = None) -> int:
    if kind not in ("meal", "walk", "water", "feeling"):
        raise ValueError(f"unknown activity kind {kind!r}")
    cur = conn.execute(
        "INSERT INTO activity_events (patient_id, kind, value, said_quote, call_id, at, label, quote_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (int(patient.get("id") or 1), kind, value, quote, call_id, now_iso, label, quote_en),
    )
    return int(cur.lastrowid)


def _recorded(kind: str, family: dict[str, Any]) -> bool:
    """Whether the family's rules let this kind of activity be recorded at all."""
    if kind == "meal":
        return bool(family["meals"])
    if kind in ("walk", "water"):
        return bool(family["walk_water"])
    return bool(family["feeling"])


def _gloss(name: str, lang: str, text: str, data_dir: Path | str | None) -> str:
    """English line for the caregiver: the words themselves when English, else the intent's fixed English gloss."""
    return text if lang == "en" else str(phrases(data_dir).get(name, {}).get("gloss") or text)


# What the call itself understood (dose.dose_meaning / meal_meaning) -> the phrase-file intent it stands for. One reader: the
# recorded events never disagree with what the call did with the same words.
_READING = {"taken": "took_dose", "not_yet": "missed_dose", "eaten": "ate", "not_eaten": "skipped_meal"}


def process_transcript(conn: sqlite3.Connection, patient: dict[str, Any], call_id: int | None, text: str, lang: str,
                       now: datetime, ref: ReferenceData | None = None, data_dir: Path | str | None = None,
                       reading: str | None = None) -> list[tuple[str, dict[str, Any]]]:
    """Write the call_events, activity_events and alerts for one spoken reply. Returns alert.created events to publish.

    `reading` is the meaning the call derived for this reply (taken, not_yet, eaten, not_eaten). It is added to what the words
    matched, so the call and the record agree. A not_eaten reading is recorded as a skipped meal but never raises the missed-meal
    alert on its own ("not yet" is a call-back, not a skipped meal): only the patient's own skip words alert."""
    now_iso = now.isoformat(timespec="microseconds")
    quote = (text or "").strip()
    events: list[tuple[str, dict[str, Any]]] = []
    names = matched(quote, ref, data_dir)
    family = profile_settings.get_rules(conn)  # the family's rules (setup step 4) decide what is recorded and alerted
    symptom = None if "feeling_good" in names else feeling_label(quote, data_dir)
    soft: set[str] = set()
    extra = _READING.get(reading or "")
    if extra and extra not in names and not (extra == "ate" and "skipped_meal" in names) and not (extra == "took_dose" and "missed_dose" in names) and not (extra == "skipped_meal" and "ate" in names):
        names.append(extra)
        if extra == "skipped_meal":
            soft.add(extra)
        if extra == "missed_dose" and "took_dose" in names:
            names.remove("took_dose")
    intents = list(dict.fromkeys(_MAP[name][0] for name in names))
    if ref is not None and dose.wants_stop(quote, ref):
        intents.append("stop")
    intents = intents or ["other"]
    if symptom and "feeling" not in intents:
        intents = [i for i in intents if i != "other"] + ["feeling"]
    for intent in intents:
        record_call_event(conn, patient, call_id, intent, quote, now_iso)
    if symptom and "feeling_bad" not in names and family["feeling"]:
        record_activity(conn, patient, "feeling", "unwell", quote, now_iso, call_id, label=symptom,
                        quote_en=_gloss("feeling_bad", lang, quote, data_dir))  # a named symptom is a feeling
    for name in names:
        _, kind, value = _MAP[name]
        if kind is not None and _recorded(kind, family):
            record_activity(conn, patient, kind, value, quote, now_iso, call_id, label=symptom if name == "feeling_bad" else None,
                            quote_en=_gloss(name, lang, quote, data_dir))
        gloss = _gloss(name, lang, quote, data_dir)
        alert_id: int | None = None
        if name == "ate" and family["meals"]:
            events += profile_flags.meal_flag_events(conn, quote, lang, now_iso)  # a food that clashes with the profile
        if name == "skipped_meal" and family["meals"] and name not in soft:
            alert_id = rules.skipped_meal_alert(conn, now_iso, quote, lang, gloss)
        elif name == "urgent_symptom" and family["urgent_words"]:
            alert_id, created = rules.urgent_alert(conn, now_iso, quote, lang, gloss)
            if not created:
                alert_id = None  # the warning path already announced this one
        elif name in ("order_request", "refill_damaged"):
            reason = "damaged or lost" if name == "refill_damaged" else "ran out"
            alert_id = rules.refill_request_alert(conn, patient, now_iso, quote, lang, gloss, reason=reason)
        if alert_id is not None:
            events.append(("alert.created", {"id": alert_id}))
    return events
