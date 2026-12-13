"""Dose slots: the SQL behind the reminder calls (plan 03-01, D-01, D-03, D-06).

One dose_slots row per ring group per day is the adherence record; one calls row (kind 'dose', group_id = the slot,
attempt_no 1 or 2) is one ring. Ring groups come only from the pure engine (group_rings over rings_between), never from
new offset code. Nothing here commits: the caller owns the transaction and publishes the returned events after its
commit, and nothing is remembered in memory, so a restart or a time jump can neither lose nor repeat a ring.

Slot status moves calling -> taken | stopped (the call ended with that outcome), or calling -> waiting (one re-call
RECALL_AFTER after the first call ended, CALLBACK_AFTER when it ended "not eaten yet") -> calling -> taken | missed | no_response | stopped. settle() is the only code
that changes a slot's status after placement, and _finish() the only place a slot reaches a final status.
"""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from typing import Any

from app import profile_settings
from app.calls import dose
from app.calls.slots import ACTIVE_TIMEOUT, DEFAULT_MEAL_TIMES, MEAL_LABELS, RING_TIMEOUT, SLOT_GRACE, Slot
from app.calls.turns import TurnOut
from app.clock import IST
from app.alerts.service import create_alert
from app.db.repo import calls_stopped, get_patient
from app.refdata.loader import ReferenceData, phrase
from app.rx import store
from app.rx.readback import fill, short_date, when_label
from app.schedule.engine import RingGroup, group_rings, rings_between

RECALL_AFTER = timedelta(minutes=15)
CALLBACK_AFTER = timedelta(minutes=30)  # D-P5: a call that ended "not eaten yet" is called back once, after 30 minutes

# app_state key of the open missed-dose incident: {"alert_id", "at"}. Present from the alert until the next Taken (D-03).
MISSED_INCIDENT_KEY = "missed_incident"
MISSED_STREAK = 2

# Events are (type, data) pairs for the caller to publish after its commit.
Event = tuple[str, dict[str, Any]]


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _parse(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class DueItem:
    """The next thing to ring: a ring group's first call, or a waiting slot's re-call."""

    attempt: int
    at: datetime  # the instant it became due: the group's ring time, or the slot's recall_at
    group: RingGroup | None = None  # attempt 1
    items: tuple[dose.DoseItem, ...] = ()  # attempt 1: the snapshot to store
    slot_id: int | None = None  # attempt 2


def group_key(group: RingGroup) -> str:
    """Patient, ring group and slot time (D-06): "2026-11-28|dinner|after|2026-11-28T15:30:00.000000+00:00"."""
    return f"{group.day.isoformat()}|{group.meal}|{group.phase}|{_iso(group.at)}"


def schedule_start(rows: list[dict[str, Any]]) -> datetime | None:
    """When the saved schedule came into being: the earliest created_at among the active medicines (Pitfall 8).

    A group that rang before this was never part of what the patient agreed to, so it is neither rung nor listed.
    """
    stamps = [_parse(row["created_at"]) for row in rows if row.get("created_at")]
    return min(stamps) if stamps else None


def _known_keys(conn: sqlite3.Connection) -> set[str]:
    return {row["group_key"] for row in conn.execute("SELECT group_key FROM dose_slots")}


def _new_groups(conn, now_from, now_to, rows, specs, meals) -> list[RingGroup]:
    """Ring groups in [now_from, now_to) that are part of the saved schedule and have no dose_slots row yet."""
    start = schedule_start(rows)
    if start is None:
        return []
    known = _known_keys(conn)
    groups = group_rings(rings_between(specs, meals, now_from, now_to))
    return [g for g in groups if g.at >= start and group_key(g) not in known]


def due(conn: sqlite3.Connection, now: datetime, rows: list[dict[str, Any]], specs, meals: dict[str, str]) -> DueItem | None:
    """The earliest due item, or None.

    A new group is due for SLOT_GRACE after its ring time (so a restart never rings an old one), and a waiting slot's
    re-call for SLOT_GRACE after recall_at. The earliest due instant wins; a re-call wins a tie.
    """
    candidates: list[DueItem] = []
    # A waiting slot is due for its re-call from recall_at for SLOT_GRACE; after that settle() finishes it (never rung late).
    for waiting in conn.execute("SELECT id, recall_at FROM dose_slots WHERE status = 'waiting'").fetchall():
        recall_at = _parse(waiting["recall_at"])
        if recall_at <= now and now - recall_at <= SLOT_GRACE:
            candidates.append(DueItem(2, recall_at, slot_id=waiting["id"]))
    rows_by_id = {str(row["id"]): row for row in rows}
    for group in _new_groups(conn, now - SLOT_GRACE, now + timedelta(microseconds=1), rows, specs, meals):
        candidates.append(DueItem(1, group.at, group=group, items=tuple(dose.items_for_group(group, rows_by_id))))
    candidates.sort(key=lambda item: item.at)
    return candidates[0] if candidates else None


def place(conn: sqlite3.Connection, item: DueItem, patient: dict[str, Any], now: datetime) -> int | None:
    """Create the slot and its call row in the caller's transaction. The call id, or None if another tick already owns it.

    INSERT OR IGNORE on dose_slots.group_key and on the partial unique index (group_id, attempt_no) is what lets a repeated
    tick, time travel or a restart never ring the same attempt twice. Dose calls store slot_at NULL so two groups at the
    same instant never collide on ux_calls_slot.
    """
    if item.attempt == 2:
        # Guarded UPDATE: rowcount 1 means this tick owns the re-call (a second writer finds the slot already 'calling').
        cur = conn.execute("UPDATE dose_slots SET status = 'calling' WHERE id = ? AND status = 'waiting'", (item.slot_id,))
        if cur.rowcount != 1:
            return None
        slot = conn.execute("SELECT meal, phase FROM dose_slots WHERE id = ?", (item.slot_id,)).fetchone()
        return _insert_call(conn, item.slot_id, 2, dose.slot_label(slot["meal"], slot["phase"]), patient, now)
    assert item.group is not None
    group = item.group
    cur = conn.execute(
        "INSERT OR IGNORE INTO dose_slots (patient_id, group_key, day, meal, phase, ring_at, items_json, status, created_at) "
        "VALUES (1, ?, ?, ?, ?, ?, ?, 'calling', ?)",
        (
            group_key(group),
            group.day.isoformat(),
            group.meal,
            group.phase,
            _iso(group.at),
            json.dumps([i.model_dump() for i in item.items]),
            _iso(now),
        ),
    )
    if cur.rowcount != 1:
        return None
    slot_id = cur.lastrowid
    return _insert_call(conn, slot_id, item.attempt, dose.slot_label(group.meal, group.phase), patient, now)


def _insert_call(conn: sqlite3.Connection, slot_id: int, attempt: int, label: str, patient: dict[str, Any], now: datetime) -> int | None:
    cur = conn.execute(
        "INSERT OR IGNORE INTO calls "
        "(patient_id, kind, slot_label, slot_at, group_id, attempt_no, language, state, created_at) "
        "VALUES (1, ?, ?, NULL, ?, ?, ?, 'ringing', ?)",
        (dose.DOSE_KIND, label, slot_id, attempt, patient["language"], _iso(now)),
    )
    return cur.lastrowid if cur.rowcount == 1 else None


def _finish(conn: sqlite3.Connection, slot: sqlite3.Row, status: str, now: datetime, ref: ReferenceData) -> list[Event]:
    """The single place a slot reaches a final status: a guarded UPDATE that only one writer can win.

    Returns the events only when this call made the change (rowcount 1), so a repeated settle changes nothing and
    emits nothing. Only the winner of that guarded UPDATE closes or escalates the missed-dose incident (D-03, ESC-02).
    """
    cur = conn.execute(
        "UPDATE dose_slots SET status = ?, settled_at = ? WHERE id = ? AND status IN ('calling', 'waiting')",
        (status, _iso(now), slot["id"]),
    )
    if cur.rowcount != 1:
        return []
    events: list[Event] = [("dose.changed", {"slot_id": slot["id"], "status": status})]
    record_dose_events(conn, slot, "taken" if status == "taken" else "missed" if status in ("missed", "no_response") else None)
    if status == "taken":
        conn.execute("DELETE FROM app_state WHERE key = ?", (MISSED_INCIDENT_KEY,))  # the incident resets after a Taken
    elif status in ("missed", "no_response"):
        events += _escalate(conn, now, ref)
    return events


def _slot_medicines(conn: sqlite3.Connection, slot: sqlite3.Row) -> list[tuple[int, float]]:
    """(medicine id, dose count) of each item the slot snapshot names; a snapshot without ids is matched to active medicines by name."""
    found: list[tuple[int, float]] = []
    for entry in json.loads(slot["items_json"] or "[]"):
        med_id = entry.get("medicine_id")
        if med_id is None:
            row = conn.execute(
                "SELECT id FROM medicines WHERE patient_id = 1 AND active = 1 AND (matched_brand = ? OR brand = ?) LIMIT 1",
                (entry.get("name"), entry.get("name")),
            ).fetchone()
            med_id = row["id"] if row else None
        if med_id is not None:
            found.append((int(med_id), float(entry.get("count") or 0)))
    return found


def record_dose_events(conn: sqlite3.Connection, slot: sqlite3.Row, status: str | None) -> None:
    """One dose_events row per medicine of the slot (taken | missed | pending); a pending row is updated when the slot finishes.

    A taken dose also takes its count off medicines.stock_left (never below 0). Called only by the writer that won the
    slot's guarded UPDATE, so a repeat settle adds nothing. Never raises into the call flow's own writes.
    """
    if status is None:
        return
    call = _newest_call(conn, slot["id"])
    call_id = call["id"] if call is not None else None
    for med_id, count in _slot_medicines(conn, slot):
        existing = conn.execute(
            "SELECT id FROM dose_events WHERE medicine_id = ? AND scheduled_at = ?", (med_id, slot["ring_at"])
        ).fetchone()
        if existing:
            conn.execute("UPDATE dose_events SET status = ?, call_id = ? WHERE id = ?", (status, call_id, existing["id"]))
        else:
            conn.execute(
                "INSERT INTO dose_events (medicine_id, scheduled_at, status, call_id) VALUES (?, ?, ?, ?)",
                (med_id, slot["ring_at"], status, call_id),
            )
        if status == "taken":
            conn.execute(
                "UPDATE medicines SET stock_left = MAX(0, stock_left - ?) WHERE id = ? AND stock_left IS NOT NULL",
                (count, med_id),
            )


def caregiver_took_dose(conn: sqlite3.Connection, alert_created_at: str) -> int:
    """The caregiver says the patient took the dose a missed-dose alert is about: record it as taken. Returns how many
    medicines were recorded.

    The slot is the latest one with a missed dose_event at or before the alert, on the alert's IST day. A real slot goes
    through record_dose_events (so stock goes down by the slot's counts and the slot reads taken); a dose_event with no slot
    row (seeded history) is set taken and loses one slot count from stock. Nothing commits.
    """
    created = _parse(alert_created_at)
    day = created.astimezone(IST).date()
    missed = [
        row["scheduled_at"]
        for row in conn.execute("SELECT scheduled_at FROM dose_events WHERE status = 'missed'")
        if _parse(row["scheduled_at"]) <= created and _parse(row["scheduled_at"]).astimezone(IST).date() == day
    ]
    if not missed:
        return 0
    at = max(missed, key=_parse)
    slot = conn.execute(
        "SELECT * FROM dose_slots WHERE ring_at = ? AND status IN ('missed', 'no_response', 'waiting', 'calling') ORDER BY id DESC LIMIT 1", (at,)
    ).fetchone()
    count = conn.execute("SELECT COUNT(*) FROM dose_events WHERE status = 'missed' AND scheduled_at = ?", (at,)).fetchone()[0]
    if slot is not None:
        conn.execute("UPDATE dose_slots SET status = 'taken', settled_at = COALESCE(settled_at, ?) WHERE id = ?", (_iso(created), slot["id"]))
        record_dose_events(conn, slot, "taken")
    else:
        for event in conn.execute("SELECT id, medicine_id FROM dose_events WHERE status = 'missed' AND scheduled_at = ?", (at,)).fetchall():
            conn.execute("UPDATE dose_events SET status = 'taken' WHERE id = ?", (event["id"],))
            med = conn.execute("SELECT slots_json FROM medicines WHERE id = ?", (event["medicine_id"],)).fetchone()
            try:
                per_dose = float(json.loads(med["slots_json"] or "[]")[0][1]) if med else 1.0
            except (ValueError, TypeError, IndexError):
                per_dose = 1.0
            conn.execute("UPDATE medicines SET stock_left = MAX(0, stock_left - ?) WHERE id = ? AND stock_left IS NOT NULL", (per_dose, event["medicine_id"]))
    conn.execute("DELETE FROM app_state WHERE key = ?", (MISSED_INCIDENT_KEY,))  # the incident resets after a Taken
    return count


def _escalate(conn: sqlite3.Connection, now: datetime, ref: ReferenceData) -> list[Event]:
    """Two consecutive misses raise ONE caregiver alert per incident (ESC-02, D-03).

    The streak counts finished slots that were called, newest ring first, up to the first Taken. A stopped slot is
    ignored, and a ring group that was never called has no dose_slots row, so it never enters the streak (03-CONTEXT,
    uncalled ring groups). The incident key is claimed with INSERT OR IGNORE, so a re-run, a third miss or a restart
    adds nothing; acknowledging an alert never touches it.
    """
    streak = 0
    for row in conn.execute(
        "SELECT status FROM dose_slots WHERE status IN ('taken', 'missed', 'no_response') ORDER BY ring_at DESC, id DESC"
    ):
        if row["status"] == "taken":
            break
        streak += 1
    if streak < MISSED_STREAK:
        return []
    patient = get_patient(conn)
    if patient is None:
        return []
    claimed = conn.execute(
        "INSERT OR IGNORE INTO app_state (key, value) VALUES (?, ?)",
        (MISSED_INCIDENT_KEY, json.dumps({"alert_id": None, "at": _iso(now)})),
    )
    if claimed.rowcount != 1:
        return []
    message = fill(phrase(ref, patient["language"], "alert_missed_doses"), patient=patient["name"])
    prior = conn.execute("SELECT COUNT(*) FROM alerts WHERE kind = 'missed_doses'").fetchone()[0]
    alert_id = create_alert(conn, type="missed_dose", severity="warning", title="Missed doses", body=message, title_hi="दवाइयाँ छूटीं",
                            body_hi="लगातार दो खुराकें छूट गईं। कृपया उनका हाल पूछें।",
                            now_iso=_iso(now), subject=f"incident-{prior}", kind="missed_doses").id
    conn.execute(
        "UPDATE app_state SET value = ? WHERE key = ?",
        (json.dumps({"alert_id": alert_id, "at": _iso(now)}), MISSED_INCIDENT_KEY),
    )
    data: dict[str, Any] = {"id": alert_id, "kind": "missed_doses"}
    if patient["consent_caregiver_view"]:
        data["message"] = message  # without the caregiver-view consent the toast carries no text (T-03-15)
    return [("alert.created", data)]


def _recall_delay(call: sqlite3.Row) -> timedelta:
    """How long after an attempt-1 call ended its one re-call rings: 30 minutes after "not eaten yet", else 15 (D-P5, D-03)."""
    return CALLBACK_AFTER if call["outcome"] == "not_eaten" else RECALL_AFTER


def _newest_call(conn: sqlite3.Connection, slot_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM calls WHERE kind = 'dose' AND group_id = ? ORDER BY attempt_no DESC LIMIT 1", (slot_id,)
    ).fetchone()


def _miss_kind(conn: sqlite3.Connection, slot_id: int) -> str:
    """no_response when nobody ever replied on either call (no answer, declined, abandoned), else missed."""
    spoke = conn.execute(
        "SELECT 1 FROM call_turns t JOIN calls c ON c.id = t.call_id "
        "WHERE c.kind = 'dose' AND c.group_id = ? AND t.speaker = 'patient' LIMIT 1",
        (slot_id,),
    ).fetchone()
    return "missed" if spoke else "no_response"


def settle(conn: sqlite3.Connection, now: datetime, ref: ReferenceData) -> list[Event]:
    """Move slots forward from what the calls table says. Idempotent; returns events to publish AFTER the caller commits.

    (a) A slot whose newest dose call ended: taken -> taken, stopped -> stopped; any other outcome (not_yet, declined,
    no_answer, abandoned, a future warning) -> waiting with the one re-call RECALL_AFTER after that call ended, or
    missed / no_response when it was the re-call (D-03, D-P2).
    (b) A waiting slot whose re-call window passed is finished, never rung late.
    (c) While calls are stopped, a waiting slot becomes stopped.
    """
    events: list[Event] = []
    retry = profile_settings.rule_on(conn, "missed_dose_retry")  # the family may turn the one re-call off
    for slot in conn.execute("SELECT * FROM dose_slots WHERE status = 'calling'").fetchall():
        call = _newest_call(conn, slot["id"])
        # A call held open for a check-in question has its dose settled already: outcome taken, state still active.
        if call is None or not (call["state"] == "ended" or (call["state"] == "active" and call["outcome"] == "taken")):
            continue
        if call["outcome"] == "taken":
            events += _finish(conn, slot, "taken", now, ref)
        elif call["outcome"] == "stopped":
            events += _finish(conn, slot, "stopped", now, ref)
        elif call["attempt_no"] == 1 and (retry or call["outcome"] == "not_eaten"):  # "not eaten yet" is the meal call-back, not a retry
            recall_at = _parse(call["ended_at"]) + _recall_delay(call)
            cur = conn.execute(
                "UPDATE dose_slots SET status = 'waiting', recall_at = ? WHERE id = ? AND status = 'calling'",
                (_iso(recall_at), slot["id"]),
            )
            if cur.rowcount == 1:
                record_dose_events(conn, slot, "pending")
                events.append(("dose.changed", {"slot_id": slot["id"], "status": "waiting"}))
        else:
            events += _finish(conn, slot, _miss_kind(conn, slot["id"]), now, ref)
    for slot in conn.execute("SELECT * FROM dose_slots WHERE status = 'waiting'").fetchall():
        if _parse(slot["recall_at"]) + SLOT_GRACE < now:
            events += _finish(conn, slot, _miss_kind(conn, slot["id"]), now, ref)
    if calls_stopped(conn) is not None:
        for slot in conn.execute("SELECT * FROM dose_slots WHERE status = 'waiting'").fetchall():
            events += _finish(conn, slot, "stopped", now, ref)
    return events


def patient_turns(conn: sqlite3.Connection, call_id: int) -> int:
    """How many times the patient has answered on this call: the version a reply must quote."""
    row = conn.execute("SELECT COUNT(*) AS n FROM call_turns WHERE call_id = ? AND speaker = 'patient'", (call_id,)).fetchone()
    return int(row["n"])


def script_for(conn: sqlite3.Connection, call_row: sqlite3.Row) -> dose.Script:
    """The call's script from its slot snapshot (items, meal, phase), the attempt and the patient's name (D-P5)."""
    slot = conn.execute("SELECT * FROM dose_slots WHERE id = ?", (call_row["group_id"],)).fetchone()
    patient = get_patient(conn) or {}
    follow = conn.execute("SELECT phrase_id, symptom, when_key FROM memory_followups WHERE call_id = ? ORDER BY asked_at LIMIT 1", (call_row["id"],)).fetchone()
    return dose.Script(
        items=tuple(dose.DoseItem(**entry) for entry in json.loads(slot["items_json"])),
        meal=slot["meal"],
        phase=slot["phase"],
        attempt=call_row["attempt_no"],
        lang=call_row["language"],
        name=patient.get("name") or "",
        checkin=tuple(
            row["kind"] for row in conn.execute("SELECT kind FROM checkin_asked WHERE call_id = ? ORDER BY id", (call_row["id"],))
        ),
        followup=(follow["phrase_id"], follow["symptom"] or "", follow["when_key"] or "days") if follow is not None else (),
    )


def patient_intents(conn: sqlite3.Connection, call_id: int) -> list[str]:
    """What the patient meant at each of this call's turns, in order (call_turns.intent; the words are never stored)."""
    return [
        row["intent"]
        for row in conn.execute(
            "SELECT intent FROM call_turns WHERE call_id = ? AND speaker = 'patient' ORDER BY seq", (call_id,)
        )
        if row["intent"]
    ]


def conversation(conn: sqlite3.Connection, call_row: sqlite3.Row, ref: ReferenceData) -> tuple[dose.Script, dose.Conv]:
    """The script and where its conversation stands: the call's earlier patient meanings replayed from the start."""
    script = script_for(conn, call_row)
    return script, dose.replay(script, patient_intents(conn, call_row["id"]), ref)


def current_turn(conn: sqlite3.Connection, call_row: sqlite3.Row, ref: ReferenceData) -> TurnOut:
    """What the dose call says now: Nadi's last lines of the replayed conversation, with the current question's taps."""
    _, conv = conversation(conn, call_row, ref)
    ended = call_row["state"] == "ended"
    return TurnOut(
        call_id=call_row["id"],
        state="ended" if ended else "active",
        say=list(conv.last),
        expects="none" if ended else "reply",
        quick_replies=[],
        ended=ended,
        options=[] if ended else dose.step_options(conv.step, call_row["language"]),
        version=patient_turns(conn, call_row["id"]),
    )


def meal_times(patient: dict[str, Any] | None) -> dict[str, str]:
    if not patient:
        return dict(DEFAULT_MEAL_TIMES)
    return {label: patient[label] for label in MEAL_LABELS}


def next_event(conn: sqlite3.Connection, now: datetime) -> Slot | None:
    """The earliest dose event strictly after `now`, for the Next slot button; None means fall back to the meal slots.

    (a) the next ring group of the saved schedule, (b) a waiting slot's re-call (also a slot whose first call has ended but
    that settle has not moved yet), (c) the timeout of a dose call that is ringing or active. Without (b) and (c) pressing
    Next slot would jump hours ahead and the re-call would be lost to its window (Pitfall 2).
    """
    found: list[Slot] = []
    rows = store.active_medicines(conn, 1)
    specs = store.med_specs(rows)
    if specs:
        meals = meal_times(get_patient(conn))
        groups = _new_groups(conn, now + timedelta(microseconds=1), now + timedelta(days=3), rows, specs, meals)
        if groups:
            found.append(Slot(dose.slot_label(groups[0].meal, groups[0].phase), groups[0].at))
    for waiting in conn.execute("SELECT id, recall_at FROM dose_slots WHERE status = 'waiting'").fetchall():
        first = conn.execute(
            "SELECT outcome FROM calls WHERE kind = 'dose' AND group_id = ? AND attempt_no = 1", (waiting["id"],)
        ).fetchone()
        label = "call-back" if first is not None and first["outcome"] == "not_eaten" else "re-call"
        found.append(Slot(label, _parse(waiting["recall_at"])))
    for calling in conn.execute("SELECT id FROM dose_slots WHERE status = 'calling'").fetchall():
        call = _newest_call(conn, calling["id"])
        if call is not None and call["state"] == "ended" and call["attempt_no"] == 1 and call["outcome"] not in ("taken", "stopped"):
            label = "call-back" if call["outcome"] == "not_eaten" else "re-call"
            found.append(Slot(label, _parse(call["ended_at"]) + _recall_delay(call)))
    for call in conn.execute(
        "SELECT state, created_at, "
        "COALESCE((SELECT MAX(created_at) FROM call_turns WHERE call_id = calls.id), answered_at) AS last_activity "
        "FROM calls WHERE kind = 'dose' AND state IN ('ringing', 'active')"
    ).fetchall():
        if call["state"] == "ringing":
            found.append(Slot("missed call", _parse(call["created_at"]) + RING_TIMEOUT))
        else:
            found.append(Slot("call timeout", _parse(call["last_activity"]) + ACTIVE_TIMEOUT))
    later = [slot for slot in found if slot.at > now]
    return min(later, key=lambda slot: slot.at) if later else None


def clear(conn: sqlite3.Connection) -> None:
    """Demo reset: forget every dose slot and the open missed-dose incident (the profile and the saved medicines stay)."""
    conn.execute("DELETE FROM dose_slots")
    conn.execute("DELETE FROM app_state WHERE key = ?", (MISSED_INCIDENT_KEY,))


# -- Today's doses (DASH-01, D-08) ------------------------------------------------------------------

NO_DOSES_TODAY = "No doses are due today"
CONFIRMED_LABEL = "Confirmed by patient on call"  # the only positive wording: the patient said Taken; nothing was checked
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_STATUS_LABELS = {
    "taken": CONFIRMED_LABEL,
    "pending": "Pending",
    "missed": "Missed",
    "no_response": "No response",
    "stopped": "Calls stopped",
    "not_called": "Not called",
}


def _count_label(count: float, form: str | None) -> str:
    """"1 tablet", "½ tablet", "2 tablets", "1½ tablets" (the same four lines as /api/schedule/upcoming)."""
    unit = form if form in ("tablet", "capsule") else "dose"
    whole, half = divmod(count, 1)
    number = (str(int(whole)) if whole else "") + ("½" if half else "") or "0"
    return f"{number} {unit}" if count <= 1 else f"{number} {unit}s"


def _today_entry(key: str, at: datetime, meal: str, phase: str, items: list[dose.DoseItem], status: str) -> dict[str, Any]:
    return {
        "group_key": key,
        "time_label": f"{at.astimezone(IST):%H:%M}",
        "when_label": when_label(meal, phase),
        "medicines": [{"name": item.name, "count_label": _count_label(item.count, item.form)} for item in items],
        "status": status,
        "status_label": _STATUS_LABELS[status],
    }


def today_view(conn: sqlite3.Connection, now: datetime) -> dict[str, Any]:
    """Each of today's (IST) ring groups with an honest status; the server does all the time maths.

    A group with a dose_slots row reads that row (calling and waiting are Pending). A group without one is Calls stopped
    while calls are stopped, Pending until SLOT_GRACE after its ring time (the tick may still ring it), then Not called.
    A group before the saved schedule came into being is never listed (Pitfall 8). Read-only.
    """
    today = now.astimezone(IST).date()
    day_start = datetime.combine(today, time(0, 0), tzinfo=IST)
    day_end = day_start + timedelta(days=1)
    stopped = calls_stopped(conn) is not None
    entries: list[tuple[datetime, dict[str, Any]]] = []
    known: set[str] = set()
    for slot in conn.execute("SELECT * FROM dose_slots ORDER BY ring_at, id").fetchall():
        known.add(slot["group_key"])
        at = _parse(slot["ring_at"])
        if not day_start <= at < day_end:
            continue
        status = "pending" if slot["status"] in ("calling", "waiting") else slot["status"]
        items = [dose.DoseItem(**entry) for entry in json.loads(slot["items_json"])]
        entries.append((at, _today_entry(slot["group_key"], at, slot["meal"], slot["phase"], items, status)))
    rows = store.active_medicines(conn, 1)
    specs = store.med_specs(rows)
    start = schedule_start(rows)
    if specs and start is not None:
        rows_by_id = {str(row["id"]): row for row in rows}
        meals = meal_times(get_patient(conn))
        for group in group_rings(rings_between(specs, meals, day_start, day_end)):
            key = group_key(group)
            if group.at < start or key in known:
                continue
            if stopped:
                status = "stopped"
            elif now - group.at <= SLOT_GRACE:
                status = "pending"
            else:
                status = "not_called"
            items = dose.items_for_group(group, rows_by_id)
            entries.append((group.at, _today_entry(key, group.at, group.meal, group.phase, items, status)))
    entries.sort(key=lambda pair: pair[0])
    doses = [entry for _, entry in entries]
    return {
        "day_label": f"{_WEEKDAYS[today.weekday()]} {short_date(today)}",
        "doses": doses,
        "empty_reason": None if doses else NO_DOSES_TODAY,
    }
