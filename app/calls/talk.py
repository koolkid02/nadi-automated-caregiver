"""The two open conversations on the SIMULATED phone: the welcome check-in and the inbound call (the patient calls Nadi).

Every line Nadi says is a fixed phrase (data/phrases_*.json, data/ask_phrases_*.json); the readers are the deterministic ones
the dose call already uses (calls/checkins.py, calls/events.py, app/ask). Nothing here diagnoses, advises treatment or calls a
real doctor or hospital: "contact the doctor" means an alert on the caregiver's phone. No state lives in memory: the stage of
the conversation is read back from call_turns (the phrase ids Nadi has said), so a reload or restart changes nothing.

Welcome check-in (kind 'test', slot_label 'welcome', after the OK consent tap), at most MAX_PATIENT_TURNS patient turns
(about 4): feeling (only if the check-in system has not got it today and the family's switch is on) -> a reflect-back line
chosen from her answer -> what happens next (from her saved schedule and meal times) -> "anything to tell your family?"
(yes -> what -> relayed) -> the control line (stop any time, call me any time) -> a warm goodbye with a promise.
  A reply Nadi cannot read is asked once more softly, then the conversation moves on.
Inbound (kind 'inbound'): listen first (the phone waits ~2.5 s); silence -> "Hello, this is Nadi. How can I help you?".
  An issue is acknowledged, the caregiver is told (family_message alert), then a closed question: doctor / hospital / no.
  Anything else goes to Ask Nadi; unknown goes to the family.
Urgent words (either call) skip everything: the call ends with the emergency redirect, as on every other call.
Nothing here commits: the caller owns the transaction and publishes the returned events after it.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from app import emergency, memory, symptoms
from app.alerts.service import create_alert
from app.ask import ask as ask_nadi
from app.ask import phrases as ask_phrases
from app.ask import router as ask_router
from app.ask.answers import answer as ask_answer
from app.ask.answers import scope_reply
from app.ask import scope
from app.ask.relay import _quote, relay_to_family
from app.calls import small_talk
from app.calls import checkins, compose, dose
from app.calls import events as call_events
from app.calls.orchestrator import end_call
from app.calls.safety import raise_warning_once, stop_all
from app.calls.turns import OptionOut, Say
from app.clock import IST
from app.profile_settings import get_rules, nickname, read_profile
from app.refdata.loader import ReferenceData, phrase

MAX_PATIENT_TURNS = 10
INBOUND_KIND = "inbound"
LISTEN_FIRST_MS = 2500  # how long the phone listens before Nadi greets (the page reads it from /api/phone/home)
Events = list[tuple[str, dict[str, Any]]]

STAGE_ORDER = ("w_feeling", "w_family")  # walk, water and "ask about medicines" are not part of the short welcome call
KIND = {"w_feeling": "feeling", "w_walk": "walk", "w_water": "water"}
FU_STAGES = frozenset({"fu_open", "fu_handled", "fu_urgent"})  # the memory follow-up question (app/memory.py)
STAGES = frozenset({*STAGE_ORDER, "w_family_what", "w_ask_go", "in_hello", "in_escalate", "in_still", *FU_STAGES})

_FAREWELL = frozenset({"bye", "goodbye", "alvida", "namaste", "अलविदा", "नमस्ते"})
_FAREWELL_RUNS = (("thank", "you"), ("that", "is", "all"), ("that's", "all"), ("bas",), ("बस",), ("धन्यवाद",), ("शुक्रिया",), ("dhanyavaad",), ("shukriya",))
_DOCTOR = frozenset({"doctor", "dr", "daktar", "doktar", "डॉक्टर", "डाक्टर"})
_HOSPITAL = frozenset({"hospital", "ambulance", "haspatal", "aspatal", "अस्पताल", "हॉस्पिटल", "एम्बुलेंस"})
_NO = frozenset({"no", "nahi", "nahin", "fine", "okay", "ok", "theek", "thik", "नहीं", "नही", "ठीक", "बिल्कुल"})


@dataclass
class Out:
    say: list[Say] = field(default_factory=list)
    options: list[OptionOut] = field(default_factory=list)
    ended: bool = False
    outcome: str | None = None
    events: Events = field(default_factory=list)
    intent: str = "other"
    already: list[str] = field(default_factory=list)  # symptom ids whose family note already existed today (not made twice)


# -- small helpers -----------------------------------------------------------------------------------------------


def _base(phrase_id: str | None) -> str:
    return re.sub(r"_\d$", "", phrase_id or "")


def _history(conn: sqlite3.Connection, call_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT speaker, phrase_id, intent FROM call_turns WHERE call_id = ? ORDER BY seq", (call_id,)).fetchall()


def _stage(history: list[sqlite3.Row]) -> str | None:
    for row in reversed(history):
        if row["speaker"] == "nadi" and _base(row["phrase_id"]) in STAGES:
            return _base(row["phrase_id"])
    return None


def _said(history: list[sqlite3.Row]) -> set[str]:
    return {_base(r["phrase_id"]) for r in history if r["speaker"] == "nadi"}


def _patient_turns(history: list[sqlite3.Row]) -> int:
    return sum(1 for r in history if r["speaker"] == "patient")


def _trailing(history: list[sqlite3.Row], intent: str) -> int:
    count = 0
    for row in reversed([r for r in history if r["speaker"] == "patient"]):
        if row["intent"] != intent:
            break
        count += 1
    return count


UNSURE_INTENTS = ("unclear", "out_of_scope")


def _trailing_unsure(history: list[sqlite3.Row]) -> int:
    """Patient turns in a row that Nadi could not use: asked again (unclear) or kindly redirected (out of scope)."""
    count = 0
    for row in reversed([r for r in history if r["speaker"] == "patient"]):
        if row["intent"] not in UNSURE_INTENTS:
            break
        count += 1
    return count


def scope_turn(conn, patient, text: str, kind: str, now: datetime, ref: ReferenceData, lang: str, history, out: Out) -> Out:
    """An out-of-scope utterance: a fixed kind redirect (nothing alerted); the family note only for a doctor's-decision request."""
    reply = scope_reply(conn, patient, text, kind, now=now, ref=ref, unclear=_trailing_unsure(history))
    out.events += reply.events
    out.intent = "out_of_scope"
    out.say = [Say(text=reply.text, lang=lang, phrase_id=None)]
    return out


def _pick(history: list[sqlite3.Row], ref: ReferenceData, lang: str, base: str) -> Say:
    """The next variant of `base` (base, base_2, ...): rotates per call, so the same line is never said twice in a row."""
    table = ref.phrases[lang]
    names = [base] + [f"{base}_{n}" for n in range(2, 6) if f"{base}_{n}" in table]
    used = sum(1 for r in history if r["speaker"] == "nadi" and _base(r["phrase_id"]) == base)
    pid = names[used % len(names)]
    return Say(text=phrase(ref, lang, pid), lang=lang, phrase_id=pid)


def _fixed(ref: ReferenceData, lang: str, pid: str) -> Say:
    return Say(text=phrase(ref, lang, pid), lang=lang, phrase_id=pid)


def _ask_line(lang: str, key: str, data_dir: Path | str | None = None) -> Say:
    return Say(text=ask_phrases.line(lang, key, data_dir), lang=lang, phrase_id=None)


def _urgent(text: str, ref: ReferenceData) -> bool:
    return bool(text) and (dose.find_warning(text, ref) is not None or ask_router.is_urgent(text, ref))


def _farewell(text: str) -> bool:
    words = dose._flat(text)
    if not words or len(words) > 4:
        return False
    if all(w in _FAREWELL for w in words):
        return True
    return any(tuple(words[i:i + len(run)]) == run for run in _FAREWELL_RUNS for i in range(len(words)))


def log_turn(conn: sqlite3.Connection, call_id: int, now_iso: str, speaker: str, *, phrase_id: str | None = None,
             text: str | None = None, intent: str | None = None, source: str | None = None) -> None:
    seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM call_turns WHERE call_id = ?", (call_id,)).fetchone()[0]
    conn.execute(
        "INSERT INTO call_turns (call_id, seq, speaker, phrase_id, intent, intent_source, text, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (call_id, seq, speaker, phrase_id, intent, source, text, now_iso),
    )


def write_out(conn: sqlite3.Connection, call_id: int, now: datetime, out: Out, heard_source: str | None) -> None:
    """The patient's turn (its meaning only: the words are never stored) and every line Nadi said, one row each."""
    now_iso = now.isoformat(timespec="microseconds")
    if heard_source is not None:
        log_turn(conn, call_id, now_iso, "patient", intent=out.intent, source=heard_source)
    for line in out.say:
        log_turn(conn, call_id, now_iso, "nadi", phrase_id=line.phrase_id, text=line.text)


def current_turn(conn: sqlite3.Connection, call: sqlite3.Row, ref: ReferenceData) -> tuple[list[Say], list[OptionOut]]:
    """What the open call last asked, for a reload: the last question again (welcome), the escalation taps, or nothing."""
    lang = call["language"]
    history = _history(conn, call["id"])
    stage = _stage(history)
    if stage is None:
        return [], []
    base_id = next((r["phrase_id"] for r in reversed(history) if r["speaker"] == "nadi" and _base(r["phrase_id"]) == stage), None)
    say = [_fixed(ref, lang, base_id)] if base_id else []
    return say, (escalation_options(ref, lang) if stage == "in_escalate" else [])


def escalation_options(ref: ReferenceData, lang: str) -> list[OptionOut]:
    return [OptionOut(id=i, label=phrase(ref, lang, f"in_opt_{i}")) for i in ("doctor", "hospital", "no")]


# -- symptoms: acknowledge, tell the caregiver for real, offer the closed doctor / hospital / no question ----------------


MILD = frozenset({"tired", "tired_morning", "sleepy"})  # acknowledged with the feeling lines only: no caregiver alert


def has_symptom(text: str | None, data_dir: Path | str | None = None) -> bool:
    """True when the words name a symptom or physical complaint that is not an urgent one (urgent words go to the
    emergency redirect first, everywhere). One reader: app.symptoms."""
    found = [m for m in symptoms.find(text or "", data_dir) if m.id not in MILD]
    return bool(found) and not any(m.tier == "urgent" for m in symptoms.find(text or "", data_dir))


def report_symptom(conn: sqlite3.Connection, patient: dict[str, Any], call_id: int, lang: str, text: str, now: datetime,
                   ref: ReferenceData, data_dir: Path | str | None, out: Out, *, record: bool = True,
                   labels: list[str] | None = None) -> bool:
    """Tell the caregiver (one family_message alert listing every symptom, with the patient's own words) and, when `record`,
    write the call events and the activity log. True when the caregiver can see it (the caregiver-view consent is on)."""
    if record:
        out.events += call_events.process_transcript(conn, patient, call_id, text, lang, now, ref, data_dir)
    if not patient.get("consent_caregiver_view"):
        return False
    labels = list(labels) if labels else symptoms.ids(text, data_dir)
    who = nickname(conn, patient) or "Patient"
    names = ", ".join(i.replace("_", " ") for i in labels)
    quote = _quote(text, patient, lang)
    alert = create_alert(
        conn, type="family_message", severity="warning", now_iso=now.isoformat(), patient_id=1,
        subject="symptom:" + "+".join(sorted(labels)), title=f"{who} is not feeling well",
        body=f"{who} reported: {names}. Please check in.", title_hi=f"{who} की तबीयत ठीक नहीं है",
        body_hi=f"{who} ने बताया: {names}। कृपया हाल पूछ लें।", quote=quote, quote_lang=lang,
        quote_en=f"Reported: {names}." if lang != "en" else quote, kind="family_message",
    )
    if alert.created:
        out.events.append(("alert.created", {"id": alert.id, "kind": "family_message"}))
    else:
        out.already = list(labels)  # the same note is already open today: say so honestly instead of "I am letting them know"
    return True


def told_line(conn, call, ref: ReferenceData, out: Out, data_dir) -> Say:
    """"I am letting your caregiver know" for a new note, "I have already told your caregiver about your headache" for one that exists."""
    if out.already:
        return memory.already_told_say(ref, call["language"], out.already, data_dir)
    return _fixed(ref, call["language"], "sym_alert")


def symptom_turn(conn, call, patient, text: str, now: datetime, ref: ReferenceData, data_dir, out: Out) -> Out:
    """The spoken side of a symptom: the alert line (or, when the family cannot see alerts, the honest one), then the choice."""
    lang = call["language"]
    sent = report_symptom(conn, patient, call["id"], lang, text, now, ref, data_dir, out)
    out.intent = "symptom"
    out.say = [told_line(conn, call, ref, out, data_dir) if sent else _ask_line(lang, "told_family_no_family", data_dir), _fixed(ref, lang, "in_escalate")]
    out.options = escalation_options(ref, lang)
    return out


def _greeting(conn, call, patient, ref: ReferenceData) -> Say:
    name = (nickname(conn, patient) or "").split()
    return Say(text=phrase(ref, call["language"], "dose_greet").format(name=name[0] if name else "").replace(" ,", ","),
               lang=call["language"], phrase_id="dose_greet")


def _followup_open(conn, call, patient, now: datetime, ref: ReferenceData, data_dir) -> Say | None:
    """The memory follow-up line for the opening of this call (decided once per call, app/memory.py), or None."""
    if memory.plan_followup(conn, call, patient, now, ref, data_dir).item is None:
        return None
    row = memory.followup_for_call(conn, call["id"])
    return memory.followup_say(ref, call["language"], row["phrase_id"], row["symptom"], row["when_key"], data_dir)


def same_turn(conn, call, patient, text: str, now: datetime, ref: ReferenceData, data_dir, out: Out) -> Out:
    """The follow-up answer was "same or worse": the existing symptom flow (alert, or the honest 'already told', then doctor / hospital / no)."""
    lang = call["language"]
    row = memory.followup_for_call(conn, call["id"])
    labels = [(row["symptom"] if row is not None and row["symptom"] else "unwell")]
    sent = report_symptom(conn, patient, call["id"], lang, text or "", now, ref, data_dir, out, record=False, labels=labels)
    out.intent = "symptom"
    out.say = [told_line(conn, call, ref, out, data_dir) if sent else _ask_line(lang, "told_family_no_family", data_dir), _fixed(ref, lang, "in_escalate")]
    out.options = escalation_options(ref, lang)
    return out


# -- ending ------------------------------------------------------------------------------------------------------


def _finish(conn: sqlite3.Connection, call: sqlite3.Row, now: datetime, out: Out, outcome: str) -> Out:
    out.ended = True
    out.outcome = outcome
    end_call(conn, call["id"], outcome, now, ("active",))
    return out


def _stop(conn, call, patient, now, ref, out: Out) -> Out:
    lang = call["language"]
    out.intent = "stop"
    out.say = [_fixed(ref, lang, "setup_refused")]
    out.events += stop_all(conn, ref, patient, now.isoformat(timespec="microseconds"))
    return _finish(conn, call, now, out, "stopped")


def _redirect(conn, call, patient, now, ref, text: str, source: str, out: Out) -> Out:
    """An urgent word: the call ends first, then the same fixed redirect the other calls use (alert + emergency ladder)."""
    lang = call["language"]
    out.intent = "warning"
    _finish(conn, call, now, out, "replied")
    out.events += raise_warning_once(conn, ref, patient, now)
    out.events += emergency.start(conn, patient, now, call_id=call["id"], source=source, alert_events=out.events, quote=text, quote_lang=lang)
    lead = emergency.warning_line(conn, patient, lang)
    out.say = [lead or _fixed(ref, lang, "call_warning")]
    return out


def _bye(conn, call, now, ref, history, out: Out, base: str) -> Out:
    """The goodbye. When a symptom was reported on this call and the caregiver really has the note, the memory closing line
    replaces the plain one ("I have told your caregiver about your headache. Take care.")."""
    from app.db.repo import get_patient

    closing = memory.closing_say(ref, call["language"], memory.call_facts(conn, call["id"], get_patient(conn), now))
    out.say = [*out.say, closing or _pick(history, ref, call["language"], base)]
    return _finish(conn, call, now, out, "replied")


# -- welcome check-in --------------------------------------------------------------------------------------------


def _eligible(conn: sqlite3.Connection, stage: str, now: datetime) -> bool:
    kind = KIND.get(stage)
    if kind is None:
        return True
    rules = get_rules(conn)
    if not rules["feeling" if kind == "feeling" else "walk_water"]:
        return False
    day = checkins._day(now)
    return kind not in checkins._asked(conn, day) and not checkins._said_today(conn, kind, day)


def _next_stage(conn: sqlite3.Connection, done: set[str], now: datetime) -> str | None:
    for stage in STAGE_ORDER:
        if stage not in done and _eligible(conn, stage, now):
            return stage
    return None


def _join(parts: list[str], ref: ReferenceData, lang: str) -> str:
    if len(parts) < 2:
        return "".join(parts)
    return ", ".join(parts[:-1]) + f" {phrase(ref, lang, 'rb_and')} " + parts[-1]


def schedule_summary(conn: sqlite3.Connection, patient: dict[str, Any], history: list[sqlite3.Row], ref: ReferenceData, lang: str) -> Say:
    """"You have 3 medicines. I will call you around 8:00, 13:00 and 20:30 to remind you." from her saved schedule and her own
    meal times; with no saved schedule, the honest "your family is still setting up your medicines" line. SOS and
    unsupported medicines are not rung for, so they are not counted."""
    from app.rx.store import active_medicines

    rows = [r for r in active_medicines(conn, 1)
            if not r["is_sos"] and r["unsupported_reason"] is None and json.loads(r["slots_json"] or "[]")]
    if not rows:
        return _pick(history, ref, lang, "w_next_none")
    meals = {str(m) for r in rows for m, _count in json.loads(r["slots_json"])}
    stamps = sorted({str(patient[m])[:5] for m in meals if patient.get(m)})
    times = [f"{int(t[:2])}:{t[3:]}" for t in stamps]
    line = _pick(history, ref, lang, "w_next")
    if not times:
        return _pick(history, ref, lang, "w_next_none")
    return Say(text=line.text.format(n=len(rows), times=_join(times, ref, lang)), lang=lang, phrase_id=line.phrase_id)


def _wrap_up(conn, call, patient, now, ref, history, out: Out, done: set[str]) -> Out:
    """The natural end: (what happens next, if not yet said), the control line, then the warm goodbye with its promise."""
    lang = call["language"]
    if "w_next" not in done and "w_next_none" not in done:
        out.say.append(schedule_summary(conn, patient, history, ref, lang))
    out.say.append(_pick(history, ref, lang, "w_control"))
    return _bye(conn, call, now, ref, history, out, "w_bye")


def _yes_no(text: str, ref: ReferenceData, data_dir) -> str:
    return checkins.meaning(text, "family", ref, data_dir)


def _relay(conn, patient, call, text: str, now: datetime, out: Out) -> bool:
    lang = call["language"]
    who = nickname(conn, patient) or "Patient"
    result = relay_to_family(conn, patient, text=text, lang=lang, reason="reach_family", who=who, now_iso=now.isoformat())
    if result.created and result.alert_id:
        out.events.append(("alert.created", {"id": result.alert_id, "kind": "family_message"}))
    return result.sent


def welcome_step(conn: sqlite3.Connection, call: sqlite3.Row, patient: dict[str, Any], text: str | None, source: str,
                 now: datetime, ref: ReferenceData, data_dir: Path | str | None = None) -> Out:
    """One patient turn of the welcome check-in. `source` is tap, voice or text; `text` None is silence. The first
    call (after the consent tap, stage None) only asks the first question."""
    lang, call_id = call["language"], call["id"]
    history = _history(conn, call_id)
    stage = _stage(history)
    text = (text or "").strip()
    out = Out()
    if stage is not None:
        if _urgent(text, ref):
            return _redirect(conn, call, patient, now, ref, text, "test_call", out)
        if text and dose.wants_stop(text, ref):
            return _stop(conn, call, patient, now, ref, out)
        if text and _farewell(text):
            out.intent = "farewell"
            return _bye(conn, call, now, ref, history, out, "w_bye")
    if stage is None:  # the first question: a memory follow-up first, when something recent is worth asking about
        asked = _followup_open(conn, call, patient, now, ref, data_dir)
        if asked is not None:
            out.say = [asked]
            out.intent = "followup_ask"
            return out
    if stage == "in_escalate":
        choice = _escalation(text)
        if choice == "doctor":
            out.intent = "escalate_doctor"
            sent = _doctor_alert(conn, patient, call, now, out)
            out.say = [_fixed(ref, lang, "in_doctor") if sent else _ask_line(lang, "told_family_no_family", data_dir)]
            return out
        if choice == "hospital":
            out.intent = "escalate_hospital"
            return _redirect(conn, call, patient, now, ref, _issue_quote(conn, call) or "", "test_call", out)
        before = next((_base(r["phrase_id"]) for r in reversed(history) if r["speaker"] == "nadi"
                       and _base(r["phrase_id"]) in STAGES and _base(r["phrase_id"]) not in ("in_escalate",)), None)
        question = next((r["phrase_id"] for r in reversed(history) if r["speaker"] == "nadi" and _base(r["phrase_id"]) == before), None)
        if before in FU_STAGES:  # the follow-up is done: on to the check-in, never the follow-up again
            out.intent = "escalate_no" if choice == "no" else "escalate_back"
            out.say = [_fixed(ref, lang, "in_no")] if choice == "no" else []
            return _go_next(conn, call, patient, now, ref, history, out, _said(history) | {"w_feeling"})
        out.intent = "escalate_no" if choice == "no" else "escalate_back"
        out.say = ([_fixed(ref, lang, "in_no")] if choice == "no" else []) + ([_fixed(ref, lang, question)] if question else [])
        return out
    if text and stage not in (None, "w_family_what"):
        found = scope.classify(text, data_dir)
        if found is not None:
            scope_turn(conn, patient, text, found, now, ref, lang, history, out)
            asked = next((r["phrase_id"] for r in reversed(history) if r["speaker"] == "nadi" and _base(r["phrase_id"]) == stage), None)
            if asked and _trailing_unsure(history) < 2:  # the pending question once more, kindly
                out.say.append(_fixed(ref, lang, asked))
            return out
    if text and stage not in (None, "w_family_what", "w_ask_go") and has_symptom(text, data_dir):
        return symptom_turn(conn, call, patient, text, now, ref, data_dir, out)
    done = _said(history)
    forced: str | None = None
    understood = True
    now_iso = now.isoformat(timespec="microseconds")
    if stage in KIND:
        kind = KIND[stage]
        meaning = checkins.meaning(text, kind, ref, data_dir) if text else "unclear"
        acks = checkins.ack_ids(conn, text, ref, lang, len(history), data_dir) if kind == "feeling" and text else []
        more = kind == "feeling" and bool(text) and compose.carries_more(text, ref, data_dir)  # an order or a question in the same breath
        if meaning == "unclear" and not acks and not more:
            understood = False
        else:
            out.events += call_events.process_transcript(conn, patient, call_id, text, lang, now, ref, data_dir)
            if not checkins.topic_in(text, kind, ref, data_dir):
                checkins.record_answer(conn, patient, call_id, kind, meaning, now, lang)
            acks = acks or checkins.ack_for_answer(conn, kind, meaning, ref, lang, len(history))
            composed = compose.compose(conn, patient, text, ref=ref, lang=lang, now=now, feeling=[_fixed(ref, lang, a) for a in acks], data_dir=data_dir)
            out.say += composed.says
            out.events += composed.events
            out.intent = f"checkin_{kind}"
    elif stage in FU_STAGES:
        answer = checkins.followup_meaning(text, ref, data_dir) if text else "unclear"
        memory.set_answer(conn, call_id, answer)
        out.intent = f"followup_{answer}"
        if answer == "same":
            return same_turn(conn, call, patient, text, now, ref, data_dir, out)
        if answer == "better":
            out.events += call_events.process_transcript(conn, patient, call_id, text, lang, now, ref, data_dir)
            out.say.append(_fixed(ref, lang, "ack_feeling_good"))
            done.add("w_feeling")  # she just told us how she feels
    elif stage == "w_family":
        meaning = _yes_no(text, ref, data_dir) if text else "unclear"
        if meaning == "ci_yes":
            forced = "w_family_what"
        elif meaning == "ci_no":
            out.say.append(_fixed(ref, lang, "ack_got_it"))
        else:
            understood = False
        out.intent = "family_offer"
    elif stage == "w_family_what":
        if text:
            sent = _relay(conn, patient, call, text, now, out)
            out.say.append(_ask_line(lang, "told_family" if sent else "told_family_no_family", data_dir))
            out.intent = "family_message"
        else:
            understood = False
    elif stage == "w_ask":
        meaning = _yes_no(text, ref, data_dir) if text else "unclear"
        if meaning == "ci_yes":
            forced = "w_ask_go"
        elif meaning == "ci_no":
            out.say.append(_fixed(ref, lang, "ack_got_it"))
        else:
            understood = False
        out.intent = "ask_offer"
    elif stage == "w_ask_go":
        if text:
            out.say.append(_answer_question(conn, patient, text, now, ref, lang, out, data_dir, _trailing_unsure(history)))
            if out.intent == "unclear":
                if _trailing(history, "unclear") < 2:
                    return out  # ask again in place: nobody is alerted
            else:
                out.intent = "ask"
        else:
            understood = False

    if _patient_turns(history) + 1 >= MAX_PATIENT_TURNS:  # the 10th patient turn is the last: warm goodbye
        if not understood:
            out.intent = "unclear_skip"
        return _bye(conn, call, now, ref, history, out, "w_bye")
    if not understood:
        out.intent = "unclear"
        if _trailing(history, "unclear") == 0:  # one soft re-ask, then move on
            question = next(r["phrase_id"] for r in reversed(history) if r["speaker"] == "nadi" and _base(r["phrase_id"]) == stage)
            out.say = [_pick(history, ref, lang, "w_reask"), _fixed(ref, lang, question)]
            return out
        out.intent = "unclear_skip"
    done.add(stage or "")
    return _go_next(conn, call, patient, now, ref, history, out, done, forced)


def _go_next(conn, call, patient, now: datetime, ref: ReferenceData, history, out: Out, done: set[str], forced: str | None = None) -> Out:
    """The next question of the welcome call (or the wrap-up when nothing is left)."""
    lang, call_id = call["language"], call["id"]
    nxt = forced or _next_stage(conn, done, now)
    if nxt is None:
        return _wrap_up(conn, call, patient, now, ref, history, out, done)
    if nxt in KIND:
        conn.execute(
            "INSERT OR IGNORE INTO checkin_asked (day, kind, call_id, asked_at) VALUES (?, ?, ?, ?)",
            (checkins._day(now).isoformat(), KIND[nxt], call_id, now.isoformat(timespec="microseconds")),
        )
    if nxt == "w_family" and "w_next" not in done and "w_next_none" not in done:
        out.say.append(schedule_summary(conn, patient, history, ref, lang))
    out.say.append(_pick(history, ref, lang, nxt))
    return out


def _answer_question(conn, patient, text: str, now: datetime, ref: ReferenceData, lang: str, out: Out, data_dir,
                     unclear: int = 0) -> Say:
    """Ask Nadi's fixed answer. Not understood and not about health: a gentle ask-again line (a kind closer on the third
    time in a row), nobody alerted. Health-related and not understood: the honest "I'm not sure, I've asked your family"."""
    reply = ask_nadi(conn, patient, text, now=now, ref=ref, data_dir=data_dir, unclear=unclear)
    if reply is None and small_talk.is_greeting(text):  # a bare "hello" is a greeting to answer, never "I did not catch that"
        who = (nickname(conn, patient) or "").split()
        line = phrase(ref, lang, small_talk.GREETING_ID).format(name=who[0] if who else "").replace(" !", "!").replace("  ", " ")
        return Say(text=line, lang=lang, phrase_id=small_talk.GREETING_ID)
    if reply is None:
        reply = ask_answer(conn, patient, text, ask_router.Route(ask_router.UNKNOWN, "none"), rows=[], now=now, ref=ref, data_dir=data_dir,
                           unclear=unclear)
    if reply.unsure:
        out.intent = "out_of_scope" if reply.scope else "unclear"
    out.events += reply.events
    return Say(text=reply.text, lang=lang, phrase_id=None)


# -- inbound call ------------------------------------------------------------------------------------------------


_LEAD_FILLER = frozenset({"um", "uh", "umm", "hmm", "well", "oh", "so", "ah", "haan", "हाँ", "अच्छा"})
_RELAY_WHO = frozenset({"son", "daughter", "family", "caregiver", "wife", "husband", "beta", "beti", "bete", "parivar", "बेटे", "बेटा", "बेटी", "परिवार"})
_RELAY_DO = frozenset({"know", "tell", "inform", "told", "bata", "batao", "bol", "bolo", "बता", "बताओ", "बोलो", "बोल"})


def _escalation(text: str) -> str | None:
    words = set(dose._flat(text))
    if words & _HOSPITAL:
        return "hospital"
    if words & _DOCTOR:
        return "doctor"
    ordered = [w for w in dose._flat(text) if w not in _LEAD_FILLER]
    if ordered and ordered[0] in {"no", "nahi", "nahin", "नहीं", "नही"}:
        return "no"  # "No, just let my son know": a no to the doctor or hospital, whatever follows
    if words & _RELAY_WHO and words & _RELAY_DO:
        return "no"  # "just let my son know": the caregiver already knows, nobody else is needed
    if words and words <= (_NO | {"i", "am", "m", "i'm", "main", "mai", "hoon", "hun", "हूँ", "मैं", "ठीक"}) and words & _NO:
        return "no"
    return None


def _issue_quote(conn: sqlite3.Connection, call: sqlite3.Row) -> str | None:
    row = conn.execute(
        "SELECT quote FROM alerts WHERE type = 'family_message' AND quote IS NOT NULL ORDER BY id DESC LIMIT 1",
    ).fetchone()
    return row["quote"] if row else None


def _doctor_alert(conn, patient, call, now: datetime, out: Out) -> bool:
    """The caregiver is told the patient asked for the doctor, with the doctor's name and number from the setup profile.
    No doctor saved: that is said to the caregiver only. SIMULATED: no doctor is contacted by Nadi."""
    if not patient.get("consent_caregiver_view"):
        return False
    prof = read_profile(conn)
    doctor = (prof or {}).get("health", {}).get("doctor", {}) if prof else {}
    name, phone = (doctor.get("name") or "").strip(), (doctor.get("phone") or "").strip()
    who = nickname(conn, patient) or "Patient"
    quote = _issue_quote(conn, call)
    if name or phone:
        detail_en = f"Doctor on file: {name} {phone}".strip()
        detail_hi = f"प्रोफ़ाइल में डॉक्टर: {name} {phone}".strip()
    else:
        detail_en = "No doctor is saved in the profile. Please add one in the setup."
        detail_hi = "प्रोफ़ाइल में कोई डॉक्टर नहीं है। कृपया सेटअप में जोड़ें।"
    alert = create_alert(
        conn, type="family_message", severity="warning", now_iso=now.isoformat(), patient_id=1, subject=f"doctor:{call['id']}",
        title=f"{who} asked for the doctor", body=f"{who} asked Nadi to contact the doctor. {detail_en}",
        title_hi=f"{who} ने डॉक्टर को बुलाने के लिए कहा", body_hi=f"{who} ने Nadi से डॉक्टर से संपर्क करने को कहा। {detail_hi}",
        quote=quote, quote_lang=call["language"], quote_en=quote if call["language"] == "en" else "Asked for the doctor.",
        kind="family_message",
    )
    if alert.created:
        out.events.append(("alert.created", {"id": alert.id, "kind": "family_message"}))
    return True


def inbound_step(conn: sqlite3.Connection, call: sqlite3.Row, patient: dict[str, Any], text: str | None, option: str | None,
                 source: str, now: datetime, ref: ReferenceData, data_dir: Path | str | None = None) -> Out:
    """One patient turn of an inbound call. text None and no option is silence (the listen-first window ended)."""
    lang = call["language"]
    history = _history(conn, call["id"])
    stage = _stage(history)
    text = (text or "").strip()
    out = Out()
    if not text and not option:
        out.intent = "silence"
        if stage is None:
            asked = _followup_open(conn, call, patient, now, ref, data_dir)
            if asked is not None:  # a recent symptom is worth one question first; "how can I help" follows her answer
                out.say = [_greeting(conn, call, patient, ref), asked]
                out.intent = "followup_ask"
                return out
            out.say = [_pick(history, ref, lang, "in_hello")]
            return out
        if _trailing(history, "silence") >= 2:
            return _bye(conn, call, now, ref, history, out, "in_bye")
        out.say = [_fixed(ref, lang, "in_still")]
        return out
    if _urgent(text, ref):
        return _redirect(conn, call, patient, now, ref, text, "inbound", out)
    if text and dose.wants_stop(text, ref):
        return _stop(conn, call, patient, now, ref, out)
    if text and _farewell(text):
        out.intent = "farewell"
        return _bye(conn, call, now, ref, history, out, "in_bye")

    if stage == "in_escalate":
        choice = option if option in ("doctor", "hospital", "no") else _escalation(text)
        if choice == "doctor":
            out.intent = "escalate_doctor"
            sent = _doctor_alert(conn, patient, call, now, out)
            out.say = [_fixed(ref, lang, "in_doctor") if sent else _ask_line(lang, "told_family_no_family", data_dir)]
            return out
        if choice == "hospital":
            out.intent = "escalate_hospital"
            return _redirect(conn, call, patient, now, ref, _issue_quote(conn, call) or "", "inbound", out)
        if choice == "no":
            out.intent = "escalate_no"
            out.say = [_fixed(ref, lang, "in_no")]
            return out
    if not text:
        out.say = [_fixed(ref, lang, "in_still")]
        return out

    mem_question = ask_router.route(text, ref, data_dir).parent == "memory"  # "did you tell my son?": answered from the alert rows below
    if stage in FU_STAGES and not mem_question and not has_symptom(text, data_dir):
        answer = checkins.followup_meaning(text, ref, data_dir)
        if answer in ("better", "same"):
            memory.set_answer(conn, call["id"], answer)
            if answer == "same":
                return same_turn(conn, call, patient, text, now, ref, data_dir, out)
            out.events += call_events.process_transcript(conn, patient, call["id"], text, lang, now, ref, data_dir)
            out.intent = "followup_better"
            out.say = [_fixed(ref, lang, "ack_feeling_good"), _fixed(ref, lang, "in_still")]
            return out
        memory.set_answer(conn, call["id"], "unclear")  # not an answer: nothing more is asked, the words go on as a normal question

    found = scope.classify(text, data_dir)  # chit-chat, a doctor's decision, rude words: a kind redirect, nobody alerted
    if found is not None and not ask_router.skips_scope(ask_router.route(text, ref, data_dir)):
        return scope_turn(conn, patient, text, found, now, ref, lang, history, out)
    if has_symptom(text, data_dir) and not mem_question:  # an issue: acknowledge it, tell the caregiver for real, offer the next step
        return symptom_turn(conn, call, patient, text, now, ref, data_dir, out)
    category = checkins._category(conn, text, ref, data_dir)
    asks_order = any(n in ("order_request", "refill_damaged") for n in call_events.matched(text, ref, data_dir))
    if category == "good" or asks_order:  # every meaning of the sentence is recorded and answered (calls/compose.py)
        out.events += call_events.process_transcript(conn, patient, call["id"], text, lang, now, ref, data_dir)
        good = [_fixed(ref, lang, checkins.lines_for(conn, "good", ref, lang, len(history))[0])] if category == "good" else []
        composed = compose.compose(conn, patient, text, ref=ref, lang=lang, now=now, feeling=good, data_dir=data_dir)
        if composed.says:
            out.intent = "feeling_good" if good else "order_request"
            out.say = composed.says
            out.events += composed.events
            return out
    out.intent = "ask"
    out.say = [_answer_question(conn, patient, text, now, ref, lang, out, data_dir, _trailing_unsure(history))]
    return out


def inbound_gate(conn: sqlite3.Connection, patient: dict[str, Any] | None, lang: str, ref: ReferenceData) -> Say | None:
    """None when the patient may call Nadi, else the fixed line that says why (busy, or calls switched off)."""
    from app.db.repo import calls_stopped

    if patient is None:
        return None
    if conn.execute("SELECT 1 FROM calls WHERE state IN ('ringing', 'active') LIMIT 1").fetchone():
        return _fixed(ref, lang, "in_busy")
    if not patient.get("consent_calls") or calls_stopped(conn) is not None:
        return _fixed(ref, lang, "in_off")
    return None
