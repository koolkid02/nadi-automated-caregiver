"""The answer of each Ask Nadi intent. Every line is fixed text (data/ask_phrases_*.json) filled from the patient's own
records or from published, sourced data; nothing here is written by a model, and nothing diagnoses or says a food or a
medicine is safe or unsafe.

Sources, named in `Reply.source`:
  record  the saved plan and dose records (medicines, dose_slots, the schedule engine through app.calls.plan_view)
  rules   data/profile_rules.json (a sourced demo list) against the family's saved health notes
  phrase  a fixed line (small talk, feelings, the missed-dose line)
  clock   the app clock, India time
  relay   Nadi did not know; the question went to the family (app.ask.relay)

Nothing here commits. `answer` returns None when the question is not for this module (urgent, a bare greeting, or a plan
question with no saved plan): the caller keeps its own flow for those.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from app import memory, profile_rules, profile_settings
from app.ask import phrases
from app.ask import health, scope
from app.ask.relay import relay_to_family
from app.ask.router import FEELING, GREETING, UNKNOWN, URGENT, Route, _words, skips_scope
from app.calls import ask_plan, events
from app.calls.dose_store import meal_times
from app.clock import IST
from app.refdata.loader import ReferenceData, phrase

MAX_LISTED = 6
_MEAL_WORDS = {
    "breakfast": ("morning", "subah", "breakfast", "nashta", "naashta", "सुबह", "नाश्ता", "नाश्ते"),
    "lunch": ("afternoon", "lunch", "dopahar", "दोपहर"),
    "dinner": ("night", "evening", "dinner", "raat", "shaam", "रात", "शाम"),
    "bedtime": ("bedtime", "night", "सोने"),
}
_STATE = {
    "taken": "taken",
    "calling": "waiting",
    "waiting": "waiting",
    "missed": "missed",
    "no_response": "missed",
    "stopped": "missed",
}


@dataclass
class Reply:
    text: str
    kind: str  # plan | rules | talk | relay (the page shows plan and warning differently; the rest as a plain answer)
    intent: str
    source: str
    relayed: bool = False  # the family was told (a card exists)
    scope: bool = False  # out of scope (chit-chat, a doctor's decision, rude words): a fixed kind redirect, nobody alerted
    unsure: bool = False  # Nadi did not understand and it was not about health: a gentle ask-again line, nobody alerted
    events: list[tuple[str, dict[str, Any]]] = field(default_factory=list)


_rules_cache: list[dict[str, Any]] | None = None


def _rules() -> list[dict[str, Any]]:
    global _rules_cache
    if _rules_cache is None:
        _rules_cache = profile_rules.load_rules()
    return _rules_cache


def _who(conn: sqlite3.Connection, patient: dict[str, Any]) -> str:
    return profile_settings.nickname(conn, patient) or "Patient"


def _relay(
    conn: sqlite3.Connection, patient: dict[str, Any], text: str, lang: str, reason: str, now: datetime
) -> tuple[bool, list[tuple[str, dict[str, Any]]]]:
    result = relay_to_family(conn, patient, text=text, lang=lang, reason=reason, who=_who(conn, patient), now_iso=now.isoformat())
    out = [("alert.created", {"id": result.alert_id, "kind": "family_message"})] if result.created and result.alert_id else []
    return result.sent, out


def _num(value: Any) -> str:
    number = float(value)
    return str(int(number)) if number.is_integer() else f"{number:g}"


def _med_name(row: dict[str, Any]) -> str:
    return row["matched_brand"] or row["brand"]


def _named_rows(text: str, rows: list[dict[str, Any]], facts: ask_plan.PlanFacts) -> list[dict[str, Any]]:
    """The one medicine the question names, else every saved medicine (up to MAX_LISTED)."""
    med = ask_plan.named_medicine(text, facts)
    if med is not None:
        return [row for row in rows if _med_name(row) == med.name][:1]
    return rows[:MAX_LISTED]


# -- her_day -----------------------------------------------------------------------------------------------------


def _wanted_meals(text: str) -> list[str]:
    spoken = set(_words(text))
    return [meal for meal, words in _MEAL_WORDS.items() if spoken & set(words)]


def _took_today(conn: sqlite3.Connection, text: str, lang: str, now: datetime, dd: Any) -> Reply:
    day = now.astimezone(IST).date().isoformat()
    slots = conn.execute("SELECT meal, status FROM dose_slots WHERE patient_id = 1 AND day = ? ORDER BY ring_at, id", (day,)).fetchall()
    by_meal: dict[str, list[str]] = {}
    for slot in slots:
        by_meal.setdefault(slot["meal"], []).append(_STATE.get(slot["status"], "missed"))

    def state_of(states: list[str]) -> str:
        return "waiting" if "waiting" in states else "missed" if "missed" in states else "taken"

    wanted = _wanted_meals(text)
    if wanted:
        found = [m for m in wanted if m in by_meal]
        if not found:
            label = phrases.line(lang, f"meal_{wanted[0]}", dd)
            return Reply(phrases.line(lang, "took_none", dd, meal=label), "plan", "her_day.took_today", "record")
        parts = [
            phrases.line(lang, {"taken": "took_slot_taken", "missed": "took_slot_missed", "waiting": "took_slot_waiting"}[state_of(by_meal[m])], dd, meal=phrases.line(lang, f"meal_{m}", dd))
            for m in found
        ]
        return Reply(" ".join(parts), "plan", "her_day.took_today", "record")
    if not by_meal:
        return Reply(phrases.line(lang, "took_all_none", dd), "plan", "her_day.took_today", "record")
    items = [
        phrases.line(lang, "took_all_item", dd, meal=phrases.line(lang, f"meal_{m}", dd), state=phrases.line(lang, f"state_{state_of(s)}", dd))
        for m, s in by_meal.items()
    ]
    return Reply(phrases.line(lang, "took_all_lead", dd) + " " + ", ".join(items) + ".", "plan", "her_day.took_today", "record")


def _stock(conn, patient, text, rows, facts, lang, now, ref, dd) -> Reply:
    counted = []
    for row in _named_rows(text, rows, facts):
        left, daily = row.get("stock_left"), row.get("daily_qty")
        if left is not None and daily:
            counted.append((_med_name(row), int(float(left) // float(daily))))
    if not counted:
        sent, evs = _relay(conn, patient, text, lang, "stock", now)
        tail = " " + phrases.line(lang, "told_family", dd) if sent else ""
        return Reply(phrases.line(lang, "stock_none", dd) + tail, "relay" if sent else "plan", "her_day.stock", "relay" if sent else "record", sent, evs)
    today = now.astimezone(IST).date()
    names = phrases.names(lang, "months", dd)
    lines = []
    for name, days in counted:
        end = today + timedelta(days=days)
        lines.append(phrases.line(lang, "stock_line", dd, name=name, days=days, date=f"{end.day} {names[end.month - 1]}"))
    return Reply(" ".join(lines), "plan", "her_day.stock", "record")


# -- her_medicines -----------------------------------------------------------------------------------------------


def _what_for(text, rows, facts, lang, ref) -> Reply:
    named = ask_plan.named_medicine(text, facts)
    meds = [named] if named is not None else list(facts.meds)[:MAX_LISTED]
    return Reply(" ".join(ask_plan._what_for(m, lang, ref) for m in meds), "plan", "her_medicines.what_for", "record")


def _food_timing(text, rows, facts, lang, dd) -> Reply:
    named = ask_plan.named_medicine(text, facts)
    meds = [named] if named is not None else list(facts.meds)[:MAX_LISTED]
    lines = [
        phrases.line(lang, {"AC": "food_before", "PC": "food_after"}.get(m.food or "", "food_none"), dd, name=m.name) for m in meds
    ]
    return Reply(" ".join(lines), "plan", "her_medicines.food_timing", "record")


def _how_many(text, rows, facts, lang, dd) -> Reply:
    lines = []
    for row in _named_rows(text, rows, facts):
        slots = json.loads(row["slots_json"] or "[]")
        if row["is_sos"] or row["unsupported_reason"] or not slots:
            lines.append(phrases.line(lang, "dose_special", dd, name=_med_name(row)))
            continue
        parts = [
            phrases.line(lang, "dose_part", dd, count=_num(count), when=phrases.line(lang, f"when_{meal}", dd)) for meal, count in slots
        ]
        lines.append(phrases.line(lang, "dose_line", dd, name=_med_name(row), parts=", ".join(parts)))
    return Reply(" ".join(lines), "plan", "her_medicines.how_many", "record")


def _how_long(text, rows, facts, lang, dd) -> Reply:
    months = phrases.names(lang, "months", dd)
    lines = []
    for row in _named_rows(text, rows, facts):
        name = _med_name(row)
        if row["ongoing"]:
            lines.append(phrases.line(lang, "long_ongoing", dd, name=name))
        elif row["end_date"]:
            try:
                end = datetime.fromisoformat(row["end_date"]).date()
                lines.append(phrases.line(lang, "long_until", dd, name=name, date=f"{end.day} {months[end.month - 1]}"))
            except ValueError:
                lines.append(phrases.line(lang, "long_none", dd, name=name))
        elif row["duration_days"]:
            lines.append(phrases.line(lang, "long_days", dd, name=name, days=row["duration_days"]))
        else:
            lines.append(phrases.line(lang, "long_none", dd, name=name))
    return Reply(" ".join(lines), "plan", "her_medicines.how_long", "record")


# -- food_and_mixing ---------------------------------------------------------------------------------------------


def food_flags(profile: dict[str, list[str]], text: str) -> list[profile_rules.Flag]:
    """The demo rules the question matches against the saved health notes: foods in the words, medicines in the words."""
    rules = _rules()
    flags = profile_rules.check_meal_text(profile, text, rules) + profile_rules.check_medicines(
        profile, [{"brand": "this medicine", "generic_ingredients": [text]}], rules
    )
    seen: set[str] = set()
    out = []
    for flag in flags:
        if flag.rule_id not in seen:
            seen.add(flag.rule_id)
            out.append(flag)
    return out


def _food_timing(text, rows, facts, lang, dd) -> Reply:
    named = ask_plan.named_medicine(text, facts)
    meds = [named] if named is not None else list(facts.meds)[:MAX_LISTED]
    lines = [
        phrases.line(lang, {"AC": "food_before", "PC": "food_after"}.get(m.food or "", "food_none"), dd, name=m.name) for m in meds
    ]
    return Reply(" ".join(lines), "plan", "her_medicines.food_timing", "record")


def _how_many(text, rows, facts, lang, dd) -> Reply:
    lines = []
    for row in _named_rows(text, rows, facts):
        slots = json.loads(row["slots_json"] or "[]")
        if row["is_sos"] or row["unsupported_reason"] or not slots:
            lines.append(phrases.line(lang, "dose_special", dd, name=_med_name(row)))
            continue
        parts = [
            phrases.line(lang, "dose_part", dd, count=_num(count), when=phrases.line(lang, f"when_{meal}", dd)) for meal, count in slots
        ]
        lines.append(phrases.line(lang, "dose_line", dd, name=_med_name(row), parts=", ".join(parts)))
    return Reply(" ".join(lines), "plan", "her_medicines.how_many", "record")


def _how_long(text, rows, facts, lang, dd) -> Reply:
    months = phrases.names(lang, "months", dd)
    lines = []
    for row in _named_rows(text, rows, facts):
        name = _med_name(row)
        if row["ongoing"]:
            lines.append(phrases.line(lang, "long_ongoing", dd, name=name))
        elif row["end_date"]:
            try:
                end = datetime.fromisoformat(row["end_date"]).date()
                lines.append(phrases.line(lang, "long_until", dd, name=name, date=f"{end.day} {months[end.month - 1]}"))
            except ValueError:
                lines.append(phrases.line(lang, "long_none", dd, name=name))
        elif row["duration_days"]:
            lines.append(phrases.line(lang, "long_days", dd, name=name, days=row["duration_days"]))
        else:
            lines.append(phrases.line(lang, "long_none", dd, name=name))
    return Reply(" ".join(lines), "plan", "her_medicines.how_long", "record")


# -- food_and_mixing ---------------------------------------------------------------------------------------------


def food_flags(profile: dict[str, list[str]], text: str) -> list[profile_rules.Flag]:
    """The demo rules the question matches against the saved health notes: foods in the words, medicines in the words."""
    rules = _rules()
    flags = profile_rules.check_meal_text(profile, text, rules) + profile_rules.check_medicines(
        profile, [{"brand": "this medicine", "generic_ingredients": [text]}], rules
    )
    seen: set[str] = set()
    out = []
    for flag in flags:
        if flag.rule_id not in seen:
            seen.add(flag.rule_id)
            out.append(flag)
    return out


def _food_timing(text, rows, facts, lang, dd) -> Reply:
    named = ask_plan.named_medicine(text, facts)
    meds = [named] if named is not None else list(facts.meds)[:MAX_LISTED]
    lines = [
        phrases.line(lang, {"AC": "food_before", "PC": "food_after"}.get(m.food or "", "food_none"), dd, name=m.name) for m in meds
    ]
    return Reply(" ".join(lines), "plan", "her_medicines.food_timing", "record")


def _how_many(text, rows, facts, lang, dd) -> Reply:
    lines = []
    for row in _named_rows(text, rows, facts):
        slots = json.loads(row["slots_json"] or "[]")
        if row["is_sos"] or row["unsupported_reason"] or not slots:
            lines.append(phrases.line(lang, "dose_special", dd, name=_med_name(row)))
            continue
        parts = [
            phrases.line(lang, "dose_part", dd, count=_num(count), when=phrases.line(lang, f"when_{meal}", dd)) for meal, count in slots
        ]
        lines.append(phrases.line(lang, "dose_line", dd, name=_med_name(row), parts=", ".join(parts)))
    return Reply(" ".join(lines), "plan", "her_medicines.how_many", "record")


def _how_long(text, rows, facts, lang, dd) -> Reply:
    months = phrases.names(lang, "months", dd)
    lines = []
    for row in _named_rows(text, rows, facts):
        name = _med_name(row)
        if row["ongoing"]:
            lines.append(phrases.line(lang, "long_ongoing", dd, name=name))
        elif row["end_date"]:
            try:
                end = datetime.fromisoformat(row["end_date"]).date()
                lines.append(phrases.line(lang, "long_until", dd, name=name, date=f"{end.day} {months[end.month - 1]}"))
            except ValueError:
                lines.append(phrases.line(lang, "long_none", dd, name=name))
        elif row["duration_days"]:
            lines.append(phrases.line(lang, "long_days", dd, name=name, days=row["duration_days"]))
        else:
            lines.append(phrases.line(lang, "long_none", dd, name=name))
    return Reply(" ".join(lines), "plan", "her_medicines.how_long", "record")


# -- food_and_mixing ---------------------------------------------------------------------------------------------


def food_flags(profile: dict[str, list[str]], text: str) -> list[profile_rules.Flag]:
    """The demo rules the question matches against the saved health notes: foods in the words, medicines in the words."""
    rules = _rules()
    flags = profile_rules.check_meal_text(profile, text, rules) + profile_rules.check_medicines(
        profile, [{"brand": "this medicine", "generic_ingredients": [text]}], rules
    )
    seen: set[str] = set()
    out = []
    for flag in flags:
        if flag.rule_id not in seen:
            seen.add(flag.rule_id)
            out.append(flag)
    return out


def _food_timing(text, rows, facts, lang, dd) -> Reply:
    named = ask_plan.named_medicine(text, facts)
    meds = [named] if named is not None else list(facts.meds)[:MAX_LISTED]
    lines = [
        phrases.line(lang, {"AC": "food_before", "PC": "food_after"}.get(m.food or "", "food_none"), dd, name=m.name) for m in meds
    ]
    return Reply(" ".join(lines), "plan", "her_medicines.food_timing", "record")


def _how_many(text, rows, facts, lang, dd) -> Reply:
    lines = []
    for row in _named_rows(text, rows, facts):
        slots = json.loads(row["slots_json"] or "[]")
        if row["is_sos"] or row["unsupported_reason"] or not slots:
            lines.append(phrases.line(lang, "dose_special", dd, name=_med_name(row)))
            continue
        parts = [
            phrases.line(lang, "dose_part", dd, count=_num(count), when=phrases.line(lang, f"when_{meal}", dd)) for meal, count in slots
        ]
        lines.append(phrases.line(lang, "dose_line", dd, name=_med_name(row), parts=", ".join(parts)))
    return Reply(" ".join(lines), "plan", "her_medicines.how_many", "record")


def _how_long(text, rows, facts, lang, dd) -> Reply:
    months = phrases.names(lang, "months", dd)
    lines = []
    for row in _named_rows(text, rows, facts):
        name = _med_name(row)
        if row["ongoing"]:
            lines.append(phrases.line(lang, "long_ongoing", dd, name=name))
        elif row["end_date"]:
            try:
                end = datetime.fromisoformat(row["end_date"]).date()
                lines.append(phrases.line(lang, "long_until", dd, name=name, date=f"{end.day} {months[end.month - 1]}"))
            except ValueError:
                lines.append(phrases.line(lang, "long_none", dd, name=name))
        elif row["duration_days"]:
            lines.append(phrases.line(lang, "long_days", dd, name=name, days=row["duration_days"]))
        else:
            lines.append(phrases.line(lang, "long_none", dd, name=name))
    return Reply(" ".join(lines), "plan", "her_medicines.how_long", "record")


# -- food_and_mixing ---------------------------------------------------------------------------------------------


def food_flags(profile: dict[str, list[str]], text: str) -> list[profile_rules.Flag]:
    """The demo rules the question matches against the saved health notes: foods in the words, medicines in the words."""
    rules = _rules()
    flags = profile_rules.check_meal_text(profile, text, rules) + profile_rules.check_medicines(
        profile, [{"brand": "this medicine", "generic_ingredients": [text]}], rules
    )
    seen: set[str] = set()
    out = []
    for flag in flags:
        if flag.rule_id not in seen:
            seen.add(flag.rule_id)
            out.append(flag)
    return out


def _stem(message: str) -> str:
    """A rule message without its closing 'please check with ...' sentence (the fixed tail is added once)."""
    return _CHECK_SENTENCE.sub("", message).strip()


def _food(conn, patient, text, lang, now, dd) -> Reply:
    flags = food_flags(profile_settings.health_profile(conn), text)
    if flags:
        subjects = list(dict.fromkeys(("इस दवा" if lang == "hi" else "this medicine") if f.subject == "this medicine" else f.subject for f in flags))[:3]
        lead = phrases.line(lang, "food_flag", dd, subject=", ".join(subjects))
        return Reply(f"{lead} {phrases.line(lang, 'food_tail', dd)}", "rules", "food_and_mixing", "rules")
    sent, evs = _relay(conn, patient, text, lang, "no_info", now)
    return Reply(phrases.line(lang, "no_info_relay" if sent else "no_info_no_family", dd), "relay", "food_and_mixing", "relay", sent, evs)


# -- small talk and feelings -------------------------------------------------------------------------------------


def _feeling(text: str, lang: str, dd) -> Reply:
    try:
        bad = events.feeling_label(text) is not None or "feeling_bad" in events.matched(text)
    except Exception:
        bad = True
    return Reply(phrases.line(lang, "feeling_bad" if bad else "feeling_good", dd), "talk", FEELING, "phrase")


def _small_talk(conn, patient, route: Route, text, lang, now, dd) -> Reply:
    sub = route.sub
    local = now.astimezone(IST)
    if sub == "time":
        hour12 = local.hour % 12 or 12
        label = f"{hour12}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'}"
        return Reply(phrases.line(lang, "time_now", dd, time=label), "talk", route.intent, "clock")
    if sub == "date":
        weekday = phrases.names(lang, "weekdays", dd)[local.weekday()]
        month = phrases.names(lang, "months", dd)[local.month - 1]
        return Reply(phrases.line(lang, "date_today", dd, weekday=weekday, day=local.day, month=month), "talk", route.intent, "clock")
    if sub == "lonely":
        told, evs = False, []
        if profile_settings.rule_on(conn, "feeling"):  # the family's "feeling" switch: off -> nothing is passed on
            told, evs = _relay(conn, patient, text, lang, "lonely", now)
        return Reply(phrases.line(lang, "lonely_told" if told else "lonely", dd), "talk", route.intent, "phrase", told, evs)
    second = "_2" if len(text or "") % 2 else ""  # two honest variants, never a model
    if sub in ("age", "name"):
        return Reply(phrases.line(lang, f"ident_{sub}{second}", dd), "talk", route.intent, "phrase")
    if sub == "eat":
        return Reply(phrases.line(lang, "ident_eat", dd), "talk", route.intent, "phrase")
    if sub == "my_name":
        said = _name_said(text)
        known = {w for full in (patient.get("name") or "", profile_settings.nickname(conn, patient) or "") for w in _words(full)}
        if said and said in known:
            return Reply(phrases.line(lang, f"nice_to_meet_name{second}", dd, name=said.capitalize() if lang == "en" else said), "talk", route.intent, "phrase")
        return Reply(phrases.line(lang, f"nice_to_meet{second}", dd), "talk", route.intent, "phrase")
    key = {"thanks": "thanks", "who": "who", "how_are_you": "how_are_you", "bye": "bye"}[sub]
    return Reply(phrases.line(lang, key + (second if key == "who" else ""), dd), "talk", route.intent, "phrase")


_NAME_MARKERS = {"name", "naam", "nam", "नाम", "called", "me"}
_NAME_SKIP = {"is", "hai", "है", "mera", "मेरा", "my", "s", "the", "just", "you", "can", "call", "a", "hain", "हैं"}


def _name_said(text: str) -> str:
    """The first name word after "my name is" / "mera naam" / "call me" (lower case), else ''."""
    words = _words(text)
    for i, word in enumerate(words):
        if word in _NAME_MARKERS:
            for after in words[i + 1:]:
                if after not in _NAME_SKIP:
                    return after
            return ""
    return ""


def _memory(conn: sqlite3.Connection, patient: dict[str, Any], route: Route, lang: str, now: datetime, dd) -> Reply:
    """"Did you tell my son?", "what did I tell you?", "have you informed the doctor?": answered from the alert rows of the last
    72 hours (app/memory.py). Never claims a caregiver was told without an alert row, and never says a doctor was contacted."""
    ctx = memory.recent_context(conn, patient, now, dd)
    symptom_items = [i for i in ctx.items if i.kind in ("symptom", "urgent")]  # newest first: a chest pain just now beats an older knee pain
    who = memory.who_told(patient, lang, dd)

    def slots(item: memory.Item) -> dict[str, str]:
        return {"who": who, "when": memory.spoken_when(item.when, lang, dd), "symptom": memory.spoken_symptom(item.symptom, lang, dd)}

    if route.sub == "told_family":
        told = next((i for i in symptom_items if i.caregiver_told), None) if patient.get("consent_caregiver_view") else None
        if told is None:
            return Reply(phrases.line(lang, "mem_told_none", dd), "talk", route.intent, "record")
        return Reply(phrases.line(lang, "mem_told_seen" if told.handled else "mem_told_yes", dd, **slots(told)), "talk", route.intent, "record")
    if route.sub == "what_told":
        if not symptom_items:
            return Reply(phrases.line(lang, "mem_what_none", dd), "talk", route.intent, "record")
        return Reply(phrases.line(lang, "mem_what_one", dd, **slots(symptom_items[0])), "talk", route.intent, "record")
    stamp = memory.doctor_alert_when(conn, patient, now) if patient.get("consent_caregiver_view") else None  # told_doctor
    if stamp is None:
        return Reply(phrases.line(lang, "mem_doctor_no", dd), "talk", route.intent, "record")
    return Reply(phrases.line(lang, "mem_doctor_yes", dd, who=who, when=memory.spoken_when(memory.when_key(stamp, now), lang, dd)), "talk", route.intent, "record")


def _variant(ref: ReferenceData, lang: str, base: str, n: int) -> str:
    table = ref.phrases[lang]
    names = [base] + [f"{base}_{k}" for k in (2, 3) if f"{base}_{k}" in table]
    return table[names[n % len(names)]]


def scope_reply(conn, patient, text: str, kind: str, *, now: datetime, ref: ReferenceData, unclear: int = 0) -> Reply:
    """The fixed kind redirect for an out-of-scope utterance; the kind closer after three in a row. A request for a doctor's
    decision (kind "diagnosis") says the doctor is the right person and, only when the family may see notes, writes an
    info-level family note (never a health alert). General and rude words write nothing at all."""
    lang = patient["language"]
    if unclear >= 3:
        return Reply(phrases.line(lang, "unsure_closer"), "talk", "out_of_scope", "phrase", unsure=True, scope=True)
    if kind != "diagnosis":
        return Reply(_variant(ref, lang, "scope_redirect", unclear), "talk", "out_of_scope", "phrase", unsure=True, scope=True)
    sent, evs = _relay(conn, patient, text, lang, "doctor_question", now)
    line = ref.phrases[lang]["scope_doctor_noted"] if sent else _variant(ref, lang, "scope_doctor", unclear)
    return Reply(line, "talk", "out_of_scope", "phrase", relayed=sent, events=evs, unsure=True, scope=True)


# -- entry -------------------------------------------------------------------------------------------------------


def answer(
    conn: sqlite3.Connection,
    patient: dict[str, Any],
    text: str,
    route: Route,
    *,
    rows: list[dict[str, Any]],
    now: datetime,
    ref: ReferenceData,
    due: Any = None,
    data_dir: Path | str | None = None,
    unclear: int = 0,
) -> Reply | None:
    """The reply for a routed question, or None when the caller keeps its own flow (urgent, greeting, no plan for a plan question)."""
    dd = data_dir
    lang = patient["language"]
    if route.intent in (URGENT, GREETING):
        return None
    if not skips_scope(route):
        kind = scope.classify(text, dd)
        if kind is not None:
            return scope_reply(conn, patient, text, kind, now=now, ref=ref, unclear=unclear)
    if route.intent == UNKNOWN:
        if not health.is_health(text, dd):  # not understood and not about health: ask again, tell nobody
            key = "unsure_closer" if unclear >= 2 else ("unsure_reask", "unsure_reask_2", "unsure_reask_3")[unclear % 3]
            return Reply(phrases.line(lang, key, dd), "talk", UNKNOWN, "phrase", unsure=True)
        sent, evs = _relay(conn, patient, text, lang, "unknown", now)
        return Reply(phrases.line(lang, "unknown_relay" if sent else "unknown_no_family", dd), "relay", UNKNOWN, "relay", sent, evs)
    if route.intent == FEELING:
        return _feeling(text, lang, dd)
    if route.parent == "small_talk":
        return _small_talk(conn, patient, route, text, lang, now, dd)
    if route.parent == "memory":
        return _memory(conn, patient, route, lang, now, dd)
    if route.parent == "reach_family":
        sent, evs = _relay(conn, patient, text, lang, "reach_family", now)
        return Reply(phrases.line(lang, "told_family" if sent else "told_family_no_family", dd), "relay", route.intent, "relay", sent, evs)
    if route.parent == "food_and_mixing":
        return _food(conn, patient, text, lang, now, dd)
    if not rows:
        return None  # a plan question with no saved plan: the caller's no-plan flow
    facts = ask_plan.build_facts(rows, meal_times(patient), now, due, lang, ref)
    if route.intent in ("her_day.which_now", "her_day.next"):
        chip = "chat_ui_ask_now" if route.intent == "her_day.which_now" else "chat_ui_ask_next"
        found = ask_plan.answer_intent(phrase(ref, lang, chip), facts, ref)
        return Reply(found.text, "plan", route.intent, "record") if found else None
    if route.intent == "her_day.took_today":
        return _took_today(conn, text, lang, now, dd)
    if route.intent == "her_day.stock":
        return _stock(conn, patient, text, rows, facts, lang, now, ref, dd)
    if route.intent == "her_medicines.what_for":
        return _what_for(text, rows, facts, lang, ref)
    if route.intent == "her_medicines.food_timing":
        return _food_timing(text, rows, facts, lang, dd)
    if route.intent == "her_medicines.how_many":
        return _how_many(text, rows, facts, lang, dd)
    if route.intent == "her_medicines.how_long":
        return _how_long(text, rows, facts, lang, dd)
    if route.intent == "her_medicines.missed_dose":
        return Reply(phrases.line(lang, "missed_dose", dd), "talk", route.intent, "phrase")
    return None
