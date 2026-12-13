"""The deterministic composer: one utterance, several meanings, every one of them answered in one fixed order.

"Oh, I am feeling good. I took my medicines, and I need to order more medicines." carries three meanings. The readers
(app.calls.events for the intents, app.symptoms for symptoms, app.ask for questions, dose.dose_meaning for the dose) have
already read the words once; this module only ORDERS and TRIMS fixed lines. No model, no free text, no second reader.

Order of what is said (the next question of the call always comes last, once):
  0. safety: an urgent word or a stop word, and any symptom, keep the existing flows. Nothing is composed (the callers do
     not call this for them, and `compose` hands the lines back untouched if they do);
  1. the dose outcome line (taken / not yet), when the step is the medicine question;
  2. the order line ("I have asked your family to order more medicines."), ONLY when the refill alert really exists today;
  3. the answer to a question in the same breath (Ask Nadi from her own records; unknown: "I am not sure. I have asked your family.");
  4. the feeling acknowledgement (checkins lines).
When an order or an answer is present the sentences are capped at three before the next question, trimmed in that order
(dose, order, answer, feeling), so the feeling lines are the first to go. Duplicate lines are dropped.
Nothing here commits: the caller owns the transaction.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from app import symptoms
from app.alerts import service as alerts
from app.ask import ask as ask_nadi
from app.ask import router as ask_router
from app.ask.answers import answer as ask_answer
from app.calls import dose
from app.calls import events as call_events
from app.calls.turns import Say
from app.refdata.loader import ReferenceData

MAX_SENTENCES = 3
MILD = frozenset({"tired", "tired_morning", "sleepy"})  # a mild feeling is acknowledged, not an alert (same set as talk.MILD)
_WH = frozenset({
    "when", "what", "why", "how", "which", "who", "where", "kab", "kyun", "kyon", "kaun", "kaise", "kahan", "kitna", "kitne", "kitni",
    "कब", "क्यों", "कौन", "कैसे", "कहाँ", "कहां", "कितना", "कितने", "कितनी",
})
_ORDER_LINES = {"order_request": ("ack_order_request", "refill_request"), "refill_damaged": ("ack_order_damaged", "refill_request_damaged")}
Events = list[tuple[str, dict[str, Any]]]


@dataclass
class Composed:
    says: list[Say]
    events: Events = field(default_factory=list)
    parts: tuple[str, ...] = ()  # which parts were spoken: dose, order, answer, feeling


def _unsafe(text: str, ref: ReferenceData, data_dir: Path | str | None) -> bool:
    return dose.wants_stop(text, ref) or ask_router.is_urgent(text, ref) or symptomatic(text, data_dir)


def symptomatic(text: str | None, data_dir: Path | str | None = None) -> bool:
    """A non-mild symptom (the symptom flow owns the reply). Same rule as talk.has_symptom."""
    found = symptoms.find(text or "", data_dir)
    return any(m.id not in MILD for m in found) and not any(m.tier == "urgent" for m in found)


def order_id(conn: sqlite3.Connection, text: str, ref: ReferenceData, now: datetime, data_dir: Path | str | None = None) -> str | None:
    """The phrase id of the order acknowledgement, only when the words ask for more medicine AND the refill alert really
    exists (created now or already open today). With no card nothing is claimed."""
    names = call_events.matched(text, ref, data_dir)
    for name in ("refill_damaged", "order_request"):
        if name in names:
            phrase_id, subject = _ORDER_LINES[name]
            key = alerts.dedup_key(1, "refill_request", subject, now.isoformat())
            if conn.execute("SELECT 1 FROM alerts WHERE patient_id = 1 AND dedup_key = ? AND status = 'open' LIMIT 1", (key,)).fetchone():
                return phrase_id
            return None
    return None


def _is_question(text: str) -> bool:
    words = dose._tokens(text)
    return "?" in text or any(w in _WH for w in words)


def carries_more(text: str, ref: ReferenceData, data_dir: Path | str | None = None) -> bool:
    """True when the words hold an order request or a question Nadi answers (a lexicon route, or a real unknown question)."""
    if _unsafe(text, ref, data_dir):
        return False
    if any(n in ("order_request", "refill_damaged") for n in call_events.matched(text, ref, data_dir)):
        return True
    routed = ask_router.route(text, ref, data_dir)
    if routed.intent in (ask_router.URGENT, ask_router.GREETING, ask_router.FEELING):
        return False
    if routed.parent in ("small_talk", "reach_family") and routed.intent not in ("small_talk.time", "small_talk.date"):
        return False
    return routed.intent != ask_router.UNKNOWN or _is_question(text)


def answer_line(conn: sqlite3.Connection, patient: dict[str, Any], text: str, ref: ReferenceData, lang: str, now: datetime,
                events_out: Events, *, skip: frozenset[str] = frozenset(), always: bool = False,
                data_dir: Path | str | None = None) -> Say | None:
    """One fixed answer to a question in the utterance, from Ask Nadi's own records; None when there is no question.
    An unknown question is passed to the family ("I am not sure. I have asked your family.") only when it really is a question
    (a question mark or a question word), or when `always` (the inbound call is for questions)."""
    routed = ask_router.route(text, ref, data_dir)
    if routed.intent in (ask_router.URGENT, ask_router.GREETING, ask_router.FEELING) or routed.intent in skip:
        return None
    if routed.parent in ("small_talk", "reach_family") and routed.intent not in ("small_talk.time", "small_talk.date"):
        return None
    if routed.intent == ask_router.UNKNOWN and not (always or _is_question(text)):
        return None
    if routed.intent == ask_router.UNKNOWN:
        reply = ask_answer(conn, patient, text, routed, rows=[], now=now, ref=ref, data_dir=data_dir)
    else:
        reply = ask_nadi(conn, patient, text, now=now, ref=ref, data_dir=data_dir)
    if reply is None or reply.unsure:  # a gentle ask-again belongs to the Ask flow, never inside a composed dose reply
        return None
    events_out += reply.events
    return Say(text=reply.text, lang=lang, phrase_id=None)


def compose(conn: sqlite3.Connection, patient: dict[str, Any], text: str | None, *, ref: ReferenceData, lang: str, now: datetime,
            dose_lines: list[Say] | None = None, feeling: list[Say] | None = None, question: list[Say] | None = None,
            dose_read: str | None = None, always_answer: bool = False, data_dir: Path | str | None = None) -> Composed:
    """The lines of one turn in the fixed order. `dose_lines` is the dose outcome (already read by dose.advance), `feeling` the
    acknowledgement lines (checkins), `question` the next question of the call. `dose_read` is what the dose reader made of the
    words (taken / not_yet): a plain "I took it" is then never also answered as the question "did I take it?"."""
    dose_lines, feeling, question = list(dose_lines or []), list(feeling or []), list(question or [])
    quote = (text or "").strip()
    if not quote or _unsafe(quote, ref, data_dir):
        return Composed(_dedup([*dose_lines, *feeling, *question]))
    events_out: Events = []
    order = None
    pid = order_id(conn, quote, ref, now, data_dir)
    if pid:
        order = dose._say(ref, lang, pid)
    skip = {"her_day.took_today"} if dose_read in ("taken", "not_yet") else set()
    if pid:
        skip.add("her_day.stock")  # the order line covers "I need more medicines"
    answer = answer_line(conn, patient, quote, ref, lang, now, events_out, skip=frozenset(skip), always=always_answer, data_dir=data_dir)
    parts = [("dose", dose_lines), ("order", [order] if order else []), ("answer", [answer] if answer else [])]
    if order or answer:
        room = max(0, MAX_SENTENCES - sum(len(p) for _, p in parts))
        feeling = feeling[:room]
    parts.append(("feeling", feeling))
    says = _dedup([*(s for _, p in parts for s in p), *question])
    return Composed(says, events_out, tuple(name for name, p in parts if p))


def _dedup(lines: list[Say]) -> list[Say]:
    seen: set[str] = set()
    out = []
    for line in lines:
        key = re.sub(r"\s+", " ", line.text).strip()
        if key not in seen:
            seen.add(key)
            out.append(line)
    return out
