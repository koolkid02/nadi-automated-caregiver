"""What Nadi says back about how the patient feels, and the proactive check-in questions on a dose call.

Acknowledgements (Task A): after a spoken reply that names a feeling or a symptom, one fixed line is said before the dose
reply flow carries on ("I'm sorry you're feeling tired."). The line is chosen by the symptom label only: Nadi never diagnoses,
never advises treatment and never calls anything normal or safe. "I'll let your family know" (the *_family variants) is said
only when the family's rule "feeling" is on, because only then is the note really recorded. An urgent symptom (chest pain, a
warning word) never gets one of these lines: it keeps the 108 line and the urgent alert.

Check-ins (Task B): at most two proactive questions a day, riding on a dose call that is already happening (no extra calls).
  feeling  the first dose call that ends "taken" at or after the patient's lunch time.
  walk     the last dose call of the day (the last group of today's schedule).
  water    after the walk question on that call, only when fewer than two questions were asked today and water was not
           asked yesterday or today (so at most every other day).
A question is skipped when the family switch is off (rules.feeling for feeling, rules.walk_water for walk and water), when
calls are stopped or consent is off, when the patient already said something on that topic today (activity_events) or in the
very reply that ended the dose, and when it was already asked today (table checkin_asked, UNIQUE(day, kind), so a restart
never asks twice). A dose call that ends "not yet" never gets one. Answers are recorded like volunteered ones.
Nothing here commits: the caller owns the transaction.
"""

import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from app import profile_settings, symptoms
from app.calls import dose, dose_store
from app.calls import events as call_events
from app.clock import IST
from app.db.repo import calls_stopped
from app.refdata.loader import ReferenceData

ENABLED = True  # the product default; the test suite switches it off except in the check-in tests
KINDS = ("feeling", "walk", "water")
MAX_PER_DAY = 2
_LABEL_CATEGORY = {
    "tired": "tired",
    "tired_morning": "tired",
    "knee_pain": "pain",
    "back_pain": "pain",
    "headache": "headache",
    "dizzy": "dizzy",
    "weak": "weak",
}
_PAIN_IDS = ("neck_pain", "shoulder_pain", "joint_pain", "hand_pain", "leg_pain", "foot_pain", "hip_pain", "stomach_pain", "body_ache", "cramps")
_LABEL_CATEGORY.update({i: "pain" for i in _PAIN_IDS})
_GOOD_WORDS = frozenset({"good", "fine", "better", "great", "theek", "achha", "accha", "badhiya", "अच्छा", "ठीक"})


# -- acknowledgements --------------------------------------------------------------------------------------------


def _category(conn: sqlite3.Connection, text: str | None, ref: ReferenceData | None, data_dir: Path | str | None) -> str | None:
    """good, tired, pain, headache, dizzy, weak or other for a spoken feeling; None for nothing about a feeling or an urgent symptom."""
    quote = (text or "").strip()
    if not quote:
        return None
    names = call_events.matched(quote, ref, data_dir)
    label = None if "feeling_good" in names else call_events.feeling_label(quote, data_dir)
    if "urgent_symptom" in names or symptoms.tier(quote, data_dir) == "urgent":
        return None  # the urgent path (108 line and alert) speaks for this one
    if "feeling_good" in names:
        return "good"
    if label is None and "feeling_bad" not in names:
        return None
    return _LABEL_CATEGORY.get(label or "", "other")


def lines_for(conn: sqlite3.Connection, category: str, ref: ReferenceData, lang: str, seed: int) -> list[str]:
    """The phrase ids of one caregiver-like acknowledgement, in the order they are said:
    sympathy, (noted: only when the family's feeling rule is on and the note is really recorded), (see a doctor: pain, dizzy,
    weak, headache), (a gentle nicety). A good mood gets the warm line only. Variants rotate with `seed`."""
    ids = [dose.variant(ref, lang, f"ack_feeling_{category}", seed)]
    if category == "good":
        return ids
    if profile_settings.get_rules(conn)["feeling"]:
        ids.append(dose.variant(ref, lang, "ack_noted", seed))
    if category in ("pain", "dizzy", "weak", "headache"):
        ids.append(dose.variant(ref, lang, "ack_see_doctor", seed))
    ids.append(dose.variant(ref, lang, "ack_nicety", seed + 1))
    return ids


def ack_ids(conn: sqlite3.Connection, text: str | None, ref: ReferenceData, lang: str, seed: int,
            data_dir: Path | str | None = None) -> list[str]:
    """The acknowledgement lines for what was said, [] when it holds nothing about a feeling (or is urgent)."""
    category = _category(conn, text, ref, data_dir)
    return lines_for(conn, category, ref, lang, seed) if category else []


def ack_for_answer(conn: sqlite3.Connection, kind: str, intent: str, ref: ReferenceData, lang: str, seed: int) -> list[str]:
    """The acknowledgement of a plain yes / no to a check-in question (a tap, or a spoken answer with no topic words)."""
    if intent not in ("ci_yes", "ci_no"):
        return []
    if kind == "feeling":
        return lines_for(conn, "good" if intent == "ci_yes" else "other", ref, lang, seed)
    return [f"ack_{kind}_{'yes' if intent == 'ci_yes' else 'no'}"]


def meaning(text: str | None, kind: str, ref: ReferenceData | None, data_dir: Path | str | None = None) -> str:
    """ci_yes, ci_no or unclear: what a spoken answer to a check-in question meant. Deterministic word lists only."""
    quote = (text or "").strip()
    if not quote:
        return "unclear"
    names = call_events.matched(quote, ref, data_dir)
    if kind == "feeling":
        if "feeling_good" in names:
            return "ci_yes"
        if "feeling_bad" in names or call_events.feeling_label(quote, data_dir):
            return "ci_no"
    if kind == "walk" and "walked" in names:
        return "ci_yes"
    if kind == "water" and "drank" in names:
        return "ci_yes"
    flat = dose._flat(quote)
    if ref is not None and dose._soft_no(flat, ref):
        return "ci_no"
    if dose._plain_yes(flat) or (kind == "feeling" and any(w in _GOOD_WORDS for w in flat)):
        return "ci_yes"
    return "unclear"


_SAME_PHRASES = [
    "same", "still", "worse", "worst", "not better", "no better", "not good", "not well", "not fine", "no change", "wahi", "waisa hi",
    "vaisa hi", "abhi bhi", "zyada", "jyada", "theek nahi", "thik nahi", "aram nahi", "aaram nahi", "kam nahi",
    "वही", "वैसा ही", "वैसी ही", "अभी भी", "ज़्यादा", "ज्यादा", "बदतर", "ठीक नहीं", "आराम नहीं", "कम नहीं",
]
_BETTER_PHRASES = ["better", "gone", "no pain", "much better", "all good", "recovered", "bahut accha", "aram hai", "aaram hai", "kam hai",
                   "bilkul theek", "theek hai", "thik hai", "बेहतर", "आराम है", "कम है", "ठीक हो गया", "ठीक हो गई", "ठीक है", "बिल्कुल ठीक"]


def followup_meaning(text: str | None, ref: ReferenceData | None, data_dir: Path | str | None = None) -> str:
    """better, same or unclear: what a spoken (or typed) answer to the memory follow-up ("how is your headache now?") meant.
    "Same / still / worse / not better" wins over a good word, so "not better" is never read as better. Word lists only."""
    quote = (text or "").strip()
    if not quote:
        return "unclear"
    spoken = dose._tokens(quote)
    if dose._has(spoken, _SAME_PHRASES):
        return "same"
    if dose._has(spoken, _BETTER_PHRASES):
        return "better"
    meant = meaning(quote, "feeling", ref, data_dir)
    return "better" if meant == "ci_yes" else "same" if meant == "ci_no" else "unclear"


def topic_in(text: str | None, kind: str, ref: ReferenceData | None, data_dir: Path | str | None = None) -> bool:
    """True when the words themselves name the topic (so process_transcript records them and no plain note is added)."""
    quote = (text or "").strip()
    if not quote:
        return False
    names = call_events.matched(quote, ref, data_dir)
    if kind == "feeling":
        return "feeling_good" in names or "feeling_bad" in names or call_events.feeling_label(quote, data_dir) is not None
    return ("walked" if kind == "walk" else "drank") in names


def record_answer(conn: sqlite3.Connection, patient: dict[str, Any], call_id: int | None, kind: str, intent: str,
                  now: datetime, lang: str) -> None:
    """Record a plain yes / no (a tap, or words with no topic) like a volunteered one. A no to walk or water is a plain
    note ('not_today'), never an alert. Nothing is written when the family's switch for the topic is off."""
    if intent not in ("ci_yes", "ci_no"):
        return
    if not call_events._recorded("feeling" if kind == "feeling" else kind, profile_settings.get_rules(conn)):
        return
    yes = intent == "ci_yes"
    value = {"feeling": ("good", "unwell"), "walk": ("walked", "not_today"), "water": ("drank", "not_today")}[kind][0 if yes else 1]
    english = {
        ("feeling", "good"): "Answered the check-in: feeling good.",
        ("feeling", "unwell"): "Answered the check-in: not feeling well.",
        ("walk", "walked"): "Answered the check-in: got a walk or exercises in today.",
        ("walk", "not_today"): "Answered the check-in: no walk or exercises today.",
        ("water", "drank"): "Answered the check-in: had enough water today.",
        ("water", "not_today"): "Answered the check-in: not enough water today.",
    }[(kind, value)]
    call_events.record_activity(conn, patient, kind, value, None, now.isoformat(timespec="microseconds"), call_id, quote_en=english)


# -- planning ----------------------------------------------------------------------------------------------------


def _day(now: datetime) -> date:
    return now.astimezone(IST).date()


def _asked(conn: sqlite3.Connection, day: date) -> set[str]:
    return {r["kind"] for r in conn.execute("SELECT kind FROM checkin_asked WHERE day = ?", (day.isoformat(),))}


def _said_today(conn: sqlite3.Connection, kind: str, day: date) -> bool:
    for row in conn.execute("SELECT at FROM activity_events WHERE kind = ? AND patient_id = 1", (kind,)):
        stamp = datetime.fromisoformat(row["at"])
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=IST)
        if stamp.astimezone(IST).date() == day:
            return True
    return False


def _last_of_day(conn: sqlite3.Connection, call_row: sqlite3.Row, now: datetime) -> bool:
    slot = conn.execute("SELECT group_key FROM dose_slots WHERE id = ?", (call_row["group_id"],)).fetchone()
    doses = dose_store.today_view(conn, now)["doses"]
    return bool(slot and doses and doses[-1]["group_key"] == slot["group_key"])


def plan(conn: sqlite3.Connection, call_row: sqlite3.Row, patient: dict[str, Any], now: datetime, heard: str | None = None,
         ref: ReferenceData | None = None) -> tuple[str, ...]:
    """The questions to ask at the end of this dose call ("taken" just happened), recorded as asked. Usually empty."""
    if not ENABLED or not patient.get("consent_calls") or calls_stopped(conn) is not None:
        return ()
    rules = profile_settings.get_rules(conn)
    day = _day(now)
    asked = _asked(conn, day)
    room = MAX_PER_DAY - len(asked)
    if room <= 0:
        return ()

    def free(kind: str) -> bool:
        return kind not in asked and not _said_today(conn, kind, day) and not topic_in(heard, kind, ref)

    chosen: list[str] = []
    lunch = str(patient.get("lunch") or "13:30")
    if rules["feeling"] and free("feeling") and now.astimezone(IST).strftime("%H:%M") >= lunch:
        chosen.append("feeling")
    if rules["walk_water"] and _last_of_day(conn, call_row, now):
        if free("walk"):
            chosen.append("walk")
        yesterday = _asked(conn, day - timedelta(days=1))
        if free("water") and "water" not in yesterday and len(chosen) < room and len(asked) + len(chosen) < MAX_PER_DAY:
            chosen.append("water")
    chosen = chosen[:room]
    out = []
    for kind in chosen:
        cur = conn.execute(
            "INSERT OR IGNORE INTO checkin_asked (day, kind, call_id, asked_at) VALUES (?, ?, ?, ?)",
            (day.isoformat(), kind, call_row["id"], now.isoformat(timespec="microseconds")),
        )
        if cur.rowcount == 1:
            out.append(kind)
    return tuple(out)


def asked_today(conn: sqlite3.Connection, now: datetime) -> list[str]:
    return sorted(_asked(conn, _day(now)))
