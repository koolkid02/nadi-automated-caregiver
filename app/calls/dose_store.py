"""Dose slots: the SQL behind the reminder calls (plan 03-01, D-01, D-03, D-06).

One dose_slots row per ring group per day is the adherence record; one calls row (kind 'dose', group_id = the slot,
attempt_no 1 or 2) is one ring. Ring groups come only from the pure engine (group_rings over rings_between), never from
new offset code. Nothing here commits: the caller owns the transaction and publishes the returned events after its
commit, and nothing is remembered in memory, so a restart or a time jump can neither lose nor repeat a ring.

Slot status moves calling -> taken | stopped (the call ended with that outcome), or calling -> waiting (one re-call
RECALL_AFTER after the first call ended) -> calling -> taken | missed | no_response | stopped. settle() is the only code
that changes a slot's status after placement, and _finish() the only place a slot reaches a final status.
"""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from app.calls import dose
from app.calls.slots import DEFAULT_MEAL_TIMES, MEAL_LABELS, SLOT_GRACE, Slot
from app.calls.turns import TurnOut
from app.db.repo import get_patient
from app.refdata.loader import ReferenceData
from app.rx import store
from app.schedule.engine import RingGroup, group_rings, rings_between

RECALL_AFTER = timedelta(minutes=15)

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

    A new group is due for SLOT_GRACE after its ring time (so a restart never rings an old one).
    """
    candidates: list[DueItem] = []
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
    emits nothing. Plan 03-03 adds the caregiver escalation here.
    """
    cur = conn.execute(
        "UPDATE dose_slots SET status = ?, settled_at = ? WHERE id = ? AND status IN ('calling', 'waiting')",
        (status, _iso(now), slot["id"]),
    )
    if cur.rowcount != 1:
        return []
    return [("dose.changed", {"slot_id": slot["id"], "status": status})]


def _newest_call(conn: sqlite3.Connection, slot_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM calls WHERE kind = 'dose' AND group_id = ? ORDER BY attempt_no DESC LIMIT 1", (slot_id,)
    ).fetchone()


def settle(conn: sqlite3.Connection, now: datetime, ref: ReferenceData) -> list[Event]:
    """Move slots forward from what the calls table says. Idempotent; returns events to publish AFTER the caller commits."""
    events: list[Event] = []
    for slot in conn.execute("SELECT * FROM dose_slots WHERE status = 'calling'").fetchall():
        call = _newest_call(conn, slot["id"])
        if call is None or call["state"] != "ended":
            continue
        if call["outcome"] == "taken":
            events += _finish(conn, slot, "taken", now, ref)
        elif call["outcome"] == "stopped":
            events += _finish(conn, slot, "stopped", now, ref)
    return events


def patient_turns(conn: sqlite3.Connection, call_id: int) -> int:
    """How many times the patient has answered on this call: the version a reply must quote."""
    row = conn.execute("SELECT COUNT(*) AS n FROM call_turns WHERE call_id = ? AND speaker = 'patient'", (call_id,)).fetchone()
    return int(row["n"])


def current_turn(conn: sqlite3.Connection, call_row: sqlite3.Row, ref: ReferenceData) -> TurnOut:
    """What the dose call says now: the medicine question from the slot's snapshot, with the tap options."""
    slot = conn.execute("SELECT * FROM dose_slots WHERE id = ?", (call_row["group_id"],)).fetchone()
    lang = call_row["language"]
    items = [dose.DoseItem(**entry) for entry in json.loads(slot["items_json"])]
    say = dose.opening(items, slot["meal"], slot["phase"], call_row["attempt_no"], lang, ref)
    ended = call_row["state"] == "ended"
    return TurnOut(
        call_id=call_row["id"],
        state="ended" if ended else "active",
        say=say,
        expects="none" if ended else "reply",
        quick_replies=[],
        ended=ended,
        options=[] if ended else dose.options(lang),
        version=patient_turns(conn, call_row["id"]),
    )


def meal_times(patient: dict[str, Any] | None) -> dict[str, str]:
    if not patient:
        return dict(DEFAULT_MEAL_TIMES)
    return {label: patient[label] for label in MEAL_LABELS}


def next_event(conn: sqlite3.Connection, now: datetime) -> Slot | None:
    """The earliest dose event strictly after `now`, for the Next slot button; None means fall back to the meal slots."""
    meals = meal_times(get_patient(conn))
    rows = store.active_medicines(conn, 1)
    specs = store.med_specs(rows)
    if not specs:
        return None
    groups = _new_groups(conn, now + timedelta(microseconds=1), now + timedelta(days=3), rows, specs, meals)
    if not groups:
        return None
    first = groups[0]
    return Slot(dose.slot_label(first.meal, first.phase), first.at)


def clear(conn: sqlite3.Connection) -> None:
    """Demo reset: forget every dose slot (the profile and the saved medicines stay)."""
    conn.execute("DELETE FROM dose_slots")
