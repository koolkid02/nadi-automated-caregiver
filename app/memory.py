"""Recency memory: what Nadi may remember about the last 72 hours, built ONLY from rows that are already stored.

Sources (nothing new is stored about what the patient said; the patient's words are still never kept in call_turns):
  alerts            a symptom family note (type family_message, subject "symptom:<ids>") or an urgent alert, with its status
  activity_events   kind feeling with its symptom label (the label is an id such as headache, not the words)
  call_turns        the patient's meaning at the doctor / hospital / no question after that symptom (an intent id only)
  memory_followups  which items Nadi has already followed up (the one table this module writes)

Recency: up to 24 h an item is "fresh", from 24 h to 72 h "aging", older is ignored. A follow-up is asked at most ONCE per
item (memory_followups.item_key), at most one per call, never for an urgent item the caregiver has not acknowledged, and
only ever from fixed phrases with the symptom's spoken name as a slot (data/memory_words.json). No free-form memory, nothing
crosses patients, nothing older than 72 hours is used.

recent_context() and pick_followup() are pure reads. The only write is mark_asked() (the caller owns the transaction).
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from app import symptoms
from app.calls.turns import Say
from app.clock import IST
from app.config import Settings

FRESH_HOURS = 24
WINDOW_HOURS = 72
WORDS_FILE = "memory_words.json"
# Acknowledged only, never alerted (same set as calls/talk.py MILD): nothing to follow up.
MILD = frozenset({"tired", "tired_morning", "sleepy"})
HANDLED = ("handled", "approved", "skipped")  # the caregiver has acted on the alert
_ESCALATION = {"escalate_doctor": "doctor", "esc_doctor": "doctor", "escalate_hospital": "hospital", "esc_hospital": "hospital",
               "escalate_no": "no", "esc_no": "no"}
_SLOT = re.compile(r"\{(\w+)\}")


# -- spoken words (fixed data) -----------------------------------------------------------------------------------------


@lru_cache(maxsize=4)
def _words(path: str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def words(data_dir: Path | str | None = None) -> dict[str, Any]:
    return _words(str(Path(data_dir if data_dir is not None else Settings().nadi_data_dir) / WORDS_FILE))


def spoken_symptom(symptom_id: str | None, lang: str, data_dir: Path | str | None = None) -> str:
    table = words(data_dir)
    entry = table["symptoms"].get(symptom_id or "") or table["fallback_symptom"]
    return entry["hi" if lang == "hi" else "en"] if isinstance(entry, dict) else str(entry)


def spoken_symptoms(ids: list[str] | tuple[str, ...], lang: str, and_word: str, data_dir: Path | str | None = None) -> str:
    names = [spoken_symptom(i, lang, data_dir) for i in ids]
    if len(names) < 2:
        return "".join(names)
    return ", ".join(names[:-1]) + f" {and_word} " + names[-1]


def when_key(created: datetime, now: datetime) -> str:
    """today_morning | today_afternoon | today_evening | today_night | yesterday | days (relative to the IST calendar day)."""
    c, n = created.astimezone(IST), now.astimezone(IST)
    days = (n.date() - c.date()).days
    if days <= 0:
        hour = c.hour
        return "today_morning" if hour < 12 else "today_afternoon" if hour < 17 else "today_evening" if hour < 21 else "today_night"
    return "yesterday" if days == 1 else "days"


def spoken_when(key: str, lang: str, data_dir: Path | str | None = None) -> str:
    entry = words(data_dir)["when"].get(key) or words(data_dir)["when"]["days"]
    return entry["hi" if lang == "hi" else "en"]


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def fill(template: str, **slots: str) -> str:
    """Fill {slot}s; {When} is {when} with a capital first letter. Unknown slots stay as written (never raises)."""
    values = dict(slots)
    if "when" in values:
        values["When"] = _cap(values["when"])
    return _SLOT.sub(lambda m: str(values.get(m.group(1), m.group(0))), template)


def who_told(patient: dict[str, Any] | None, lang: str, data_dir: Path | str | None = None) -> str:
    """The caregiver's name if it is saved, else the fixed words for "your caregiver"."""
    name = ((patient or {}).get("caregiver_name") or "").strip()
    return name or words(data_dir)["who"]["fallback"]["hi" if lang == "hi" else "en"]


# -- time ------------------------------------------------------------------------------------------------------------


def _parse(stamp: str | None) -> datetime | None:
    if not stamp:
        return None
    try:
        parsed = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return parsed.replace(tzinfo=IST) if parsed.tzinfo is None else parsed


def _age_hours(created: datetime, now: datetime) -> float:
    return max(0.0, (now - created).total_seconds() / 3600)


# -- the remembered items ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Item:
    key: str  # sym:<symptom id>:<IST date of the item> or urgent:<alert id>
    kind: str  # symptom | urgent
    symptom: str | None
    alert_type: str | None
    severity: str | None
    created_at: str
    age_hours: float
    weight: str  # fresh | aging
    status: str | None  # open | handled | approved | skipped (the alert's), None when there is no alert
    caregiver_told: bool  # an alert for it exists, so the caregiver could see it (never true without the consent)
    alert_id: int | None = None
    escalation: str | None = None  # doctor | hospital | no, when the patient answered that question on the call
    call_id: int | None = None
    followed_up: bool = False
    superseded: bool = False  # a newer item for the same symptom exists
    when: str = "days"

    @property
    def handled(self) -> bool:
        return self.status in HANDLED

    def brief(self) -> dict[str, Any]:
        return {"key": self.key, "symptom": self.symptom, "alert": self.alert_type, "severity": self.severity, "age_h": round(self.age_hours, 1),
                "weight": self.weight, "status": self.status, "told": self.caregiver_told, "escalation": self.escalation,
                "followed_up": self.followed_up, "superseded": self.superseded}


@dataclass(frozen=True)
class Context:
    items: tuple[Item, ...] = ()
    ignored_older: int = 0
    now: datetime | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Choice:
    item: Item | None
    reason: str  # why this one, or why none: no_items | already_followed_up | superseded | urgent_not_acknowledged | this_call | chosen


def _symptom_ids_of(dedup_key: str | None) -> list[str]:
    parts = (dedup_key or "").split("|")
    if len(parts) >= 3 and parts[1] == "family_message" and parts[2].startswith("symptom:"):
        return [i for i in parts[2][len("symptom:"):].split("+") if i]
    return []


def _escalation_of(conn: sqlite3.Connection, call_id: int | None) -> str | None:
    if call_id is None:
        return None
    row = conn.execute(
        "SELECT intent FROM call_turns WHERE call_id = ? AND speaker = 'patient' AND intent IN (%s) ORDER BY seq DESC LIMIT 1"
        % ",".join("?" for _ in _ESCALATION),
        (call_id, *_ESCALATION),
    ).fetchone()
    return _ESCALATION.get(row["intent"]) if row else None


def _urgent_label(conn: sqlite3.Connection, pid: int, created: datetime, quote: str | None, tiers: dict[str, str],
                  data_dir: Path | str | None) -> str | None:
    """The urgent symptom an urgent alert was about: the feeling row written within ten minutes of it, else the words in its quote."""
    best: tuple[float, str] | None = None
    for row in conn.execute("SELECT label, at FROM activity_events WHERE patient_id = ? AND kind = 'feeling' AND label IS NOT NULL "
                            "ORDER BY id DESC LIMIT 60", (pid,)):
        if tiers.get(row["label"]) != "urgent":
            continue
        at = _parse(row["at"])
        if at is None:
            continue
        gap = abs((at - created).total_seconds())
        if gap <= 600 and (best is None or gap < best[0]):
            best = (gap, row["label"])
    if best is not None:
        return best[1]
    for match in symptoms.find(quote or "", data_dir):
        if match.tier == "urgent":
            return match.id
    return None


def recent_context(conn: sqlite3.Connection, patient: dict[str, Any] | None, now: datetime,
                   data_dir: Path | str | None = None) -> Context:
    """The health items of the last 72 hours, newest first, each with its recency weight and flags. Reads only."""
    pid = int((patient or {}).get("id") or 1)
    tiers = {e.id: e.tier for e in symptoms.entries(data_dir)}
    ignored = 0
    pending: dict[str, dict[str, Any]] = {}

    def within(created: datetime | None) -> bool:
        nonlocal ignored
        if created is None:
            return False
        if _age_hours(created, now) > WINDOW_HOURS:
            ignored += 1
            return False
        return True

    for row in conn.execute("SELECT id, call_id, label, at FROM activity_events WHERE patient_id = ? AND kind = 'feeling' AND label IS NOT NULL "
                            "ORDER BY id DESC LIMIT 300", (pid,)):
        label, created = row["label"], _parse(row["at"])
        if tiers.get(label) != "notify" or label in MILD or not within(created):
            continue
        key = f"sym:{label}:{created.astimezone(IST).date().isoformat()}"
        slot = pending.setdefault(key, {"kind": "symptom", "symptom": label, "created": created, "call_id": row["call_id"], "alert": None})
        if created > slot["created"]:
            slot["created"], slot["call_id"] = created, row["call_id"]
    for row in conn.execute("SELECT id, type, severity, created_at, status, dedup_key, quote FROM alerts WHERE patient_id = ? "
                            "AND type IN ('family_message', 'urgent') ORDER BY id DESC LIMIT 300", (pid,)):
        created = _parse(row["created_at"])
        if row["type"] == "urgent":
            if within(created):
                pending[f"urgent:{row['id']}"] = {"kind": "urgent", "symptom": _urgent_label(conn, pid, created, row["quote"], tiers, data_dir),
                                                  "created": created, "call_id": None, "alert": row}
            continue
        for label in _symptom_ids_of(row["dedup_key"]):
            if tiers.get(label) != "notify" or label in MILD or not within(created):
                continue
            key = f"sym:{label}:{created.astimezone(IST).date().isoformat()}"
            slot = pending.setdefault(key, {"kind": "symptom", "symptom": label, "created": created, "call_id": None, "alert": None})
            if slot["alert"] is None:  # newest alert of that day wins (rows are newest first)
                slot["alert"] = row
            slot["created"] = max(slot["created"], created)
    asked = {r["item_key"] for r in conn.execute("SELECT item_key FROM memory_followups")}
    built: list[Item] = []
    for key, slot in pending.items():
        alert = slot["alert"]
        age = _age_hours(slot["created"], now)
        built.append(Item(
            key=key, kind=slot["kind"], symptom=slot["symptom"], alert_type=alert["type"] if alert else None,
            severity=alert["severity"] if alert else None, created_at=slot["created"].isoformat(), age_hours=age,
            weight="fresh" if age <= FRESH_HOURS else "aging", status=alert["status"] if alert else None,
            caregiver_told=alert is not None, alert_id=int(alert["id"]) if alert else None,
            escalation=_escalation_of(conn, slot["call_id"]), call_id=slot["call_id"], followed_up=key in asked,
            when=when_key(slot["created"], now),
        ))
    built.sort(key=lambda i: _parse(i.created_at), reverse=True)  # newest first
    newest: dict[str, str] = {}
    for item in built:
        if item.symptom:
            newest.setdefault(item.symptom, item.key)
    final = tuple(replace(item, superseded=bool(item.symptom) and newest[item.symptom] != item.key) for item in built)
    return Context(final, ignored, now)


def pick_followup(ctx: Context, current_call_id: int | None = None) -> Choice:
    """The one item to ask about, newest first, or why none. Pure."""
    if not ctx.items:
        return Choice(None, "no_items")
    reasons: list[str] = []
    for item in ctx.items:
        if item.followed_up:
            reasons.append("already_followed_up")
        elif item.superseded:
            reasons.append("superseded")
        elif item.kind == "urgent" and not item.handled:
            reasons.append("urgent_not_acknowledged")  # the emergency redirect owns it until the caregiver acknowledges
        elif current_call_id is not None and item.call_id == current_call_id:
            reasons.append("this_call")
        else:
            return Choice(item, "chosen")
    return Choice(None, reasons[0])


# -- the one write -----------------------------------------------------------------------------------------------------


def followup_phrase_id(item: Item, call_id: int, table: dict[str, str]) -> str:
    """fu_urgent / fu_handled* / fu_open*: the base by the item, the variant rotating with the call id."""
    base = "fu_urgent" if item.kind == "urgent" else "fu_handled" if item.handled else "fu_open"
    names = [base] + [f"{base}_{n}" for n in range(2, 6) if f"{base}_{n}" in table]
    return names[call_id % len(names)]


def mark_asked(conn: sqlite3.Connection, item: Item, call_id: int, now: datetime, phrase_id: str) -> bool:
    """Record that this item was followed up on this call. False when it already was (nothing changes). Does not commit."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO memory_followups (item_key, asked_at, call_id, symptom, phrase_id, when_key) VALUES (?, ?, ?, ?, ?, ?)",
        (item.key, now.isoformat(timespec="microseconds"), call_id, item.symptom, phrase_id, item.when),
    )
    return cur.rowcount == 1


def followup_for_call(conn: sqlite3.Connection, call_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM memory_followups WHERE call_id = ? ORDER BY asked_at LIMIT 1", (call_id,)).fetchone()


def set_answer(conn: sqlite3.Connection, call_id: int, answer: str) -> None:
    conn.execute("UPDATE memory_followups SET answer = ? WHERE call_id = ? AND answer IS NULL", (answer, call_id))


def plan_followup(conn: sqlite3.Connection, call: sqlite3.Row, patient: dict[str, Any] | None, now: datetime, ref: Any,
                  data_dir: Path | str | None = None) -> Choice:
    """Decide, once per call, whether the opening asks a follow-up. Idempotent: a call that already has one keeps it.

    Guards: the call has no earlier follow-up, calls are not stopped and consent to calls is on, and the item passes
    pick_followup. Records the follow-up (mark_asked) when one is chosen. Does not commit."""
    from app.db.repo import calls_stopped

    existing = followup_for_call(conn, call["id"])
    if existing is not None:
        return Choice(None, "already_planned")
    if not (patient or {}).get("consent_calls") or calls_stopped(conn) is not None:
        return Choice(None, "calls_off")
    ctx = recent_context(conn, patient, now, data_dir)
    choice = pick_followup(ctx, call["id"])
    _trace(ctx, choice)
    if choice.item is not None:
        mark_asked(conn, choice.item, call["id"], now, followup_phrase_id(choice.item, call["id"], ref.phrases[call["language"]]))
    return choice


def _trace(ctx: Context, choice: Choice) -> None:
    try:
        from app import debug_trace

        debug_trace.reading(memory={
            "items": [i.brief() for i in ctx.items], "ignored_older_than_72h": ctx.ignored_older,
            "followup": choice.item.key if choice.item else None, "why": choice.reason,
        })
    except Exception:  # noqa: BLE001  (a trace problem never touches a call)
        pass


def followup_say(ref: Any, lang: str, phrase_id: str, symptom_id: str | None, when: str, data_dir: Path | str | None = None) -> Say:
    template = ref.phrases[lang][phrase_id]
    text = fill(template, symptom=spoken_symptom(symptom_id, lang, data_dir), when=spoken_when(when, lang, data_dir))
    return Say(text=text, lang=lang, phrase_id=phrase_id)


# -- inside one call ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CallFacts:
    symptoms: tuple[str, ...] = ()  # reported on this call (ids)
    told: tuple[str, ...] = ()  # of those, the ones the caregiver really has an alert for today
    escalation: str | None = None
    followup_symptom: str | None = None
    followup_answer: str | None = None


def call_facts(conn: sqlite3.Connection, call_id: int, patient: dict[str, Any] | None, now: datetime,
               data_dir: Path | str | None = None) -> CallFacts:
    """What this call has already established, from rows: symptom labels recorded on it, alerts written since it began,
    the follow-up answer and the escalation choice. `told` is never filled unless an alert row exists (so a caregiver
    who cannot see alerts is never claimed to have been told)."""
    tiers = {e.id: e.tier for e in symptoms.entries(data_dir)}
    call = conn.execute("SELECT created_at FROM calls WHERE id = ?", (call_id,)).fetchone()
    began = _parse(call["created_at"]) if call else None
    labels: list[str] = []

    def add(label: str | None) -> None:
        if label and tiers.get(label) == "notify" and label not in MILD and label not in labels:
            labels.append(label)

    for row in conn.execute("SELECT label FROM activity_events WHERE call_id = ? AND kind = 'feeling' AND label IS NOT NULL ORDER BY id", (call_id,)):
        add(row["label"])
    follow = followup_for_call(conn, call_id)
    if follow is not None and follow["answer"] == "same":
        add(follow["symptom"])
    pid = int((patient or {}).get("id") or 1)
    today = now.astimezone(IST).date()
    alert_labels: set[str] = set()
    for row in conn.execute("SELECT created_at, dedup_key FROM alerts WHERE patient_id = ? AND type = 'family_message' ORDER BY id DESC LIMIT 100", (pid,)):
        created = _parse(row["created_at"])
        ids = _symptom_ids_of(row["dedup_key"])
        if not ids or created is None:
            continue
        if began is not None and created >= began:
            for label in ids:
                add(label)
        if created.astimezone(IST).date() == today:
            alert_labels.update(ids)
    told = tuple(l for l in labels if l in alert_labels) if (patient or {}).get("consent_caregiver_view") else ()
    return CallFacts(tuple(labels), told, _escalation_of(conn, call_id),
                     follow["symptom"] if follow is not None else None, follow["answer"] if follow is not None else None)


def closing_say(ref: Any, lang: str, facts: CallFacts, *, dose: bool = False, data_dir: Path | str | None = None) -> Say | None:
    """"I have told your caregiver about your headache. Take care." when an alert for a symptom of this call exists, else None."""
    if not facts.told:
        return None
    table = ref.phrases[lang]
    phrase_id = "mem_close_dose" if dose else "mem_close"
    return Say(text=fill(table[phrase_id], symptom=spoken_symptoms(facts.told, lang, table.get("rb_and", "and"), data_dir)), lang=lang, phrase_id=phrase_id)


def already_told_say(ref: Any, lang: str, labels: list[str], data_dir: Path | str | None = None) -> Say:
    table = ref.phrases[lang]
    return Say(text=fill(table["mem_already"], symptom=spoken_symptoms(labels, lang, table.get("rb_and", "and"), data_dir)), lang=lang,
               phrase_id="mem_already")


# -- Ask Nadi: answers from the alert rows -----------------------------------------------------------------------------


def doctor_alert_when(conn: sqlite3.Connection, patient: dict[str, Any] | None, now: datetime) -> datetime | None:
    """When Nadi last asked the caregiver to contact the doctor (an alert with subject doctor:<call id>) in the last 72 h."""
    pid = int((patient or {}).get("id") or 1)
    for row in conn.execute("SELECT created_at, dedup_key FROM alerts WHERE patient_id = ? AND type = 'family_message' ORDER BY id DESC LIMIT 200", (pid,)):
        parts = (row["dedup_key"] or "").split("|")
        created = _parse(row["created_at"])
        if len(parts) >= 3 and parts[2].startswith("doctor:") and created is not None and _age_hours(created, now) <= WINDOW_HOURS:
            return created
    return None
