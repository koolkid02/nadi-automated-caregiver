"""The emergency tick (called from the heartbeat orchestrator.tick, on the app clock): ring timeouts, the alert-handled
acknowledgement, and the check-back calls to the patient every 5 minutes, at most 3 rounds. Each round re-rings the
contact ladder once; acknowledgement stops everything. Nothing is remembered in memory, so a restart or a clock jump is safe."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

from app.emergency import ladder, machine, patient_calls
from app.emergency.model import ACTIVE, CONNECTED_MAX, FOLLOWUP_EVERY, MAX_FOLLOWUPS, iso, live_call, parse

Events = list[tuple[str, dict[str, Any]]]


def _alert_handled(conn: sqlite3.Connection, em: sqlite3.Row, now: datetime) -> Events:
    """Marking the urgent alert handled (or skipped) in the caregiver app acknowledges the emergency."""
    if not em["alert_id"]:
        return []
    row = conn.execute("SELECT status FROM alerts WHERE id = ?", (em["alert_id"],)).fetchone()
    if row is not None and row["status"] != "open":
        return machine.acknowledge(conn, em["id"], now, by="alert") or []
    return []


def run_tick(conn: sqlite3.Connection, now: datetime) -> Events:
    """Advance every running emergency. The caller commits, then publishes the returned events."""
    marks = ",".join("?" for _ in ACTIVE)
    events: Events = []
    for row in conn.execute(f"SELECT id FROM emergency_events WHERE status IN ({marks}) ORDER BY id", ACTIVE).fetchall():
        em = conn.execute("SELECT * FROM emergency_events WHERE id = ?", (row["id"],)).fetchone()
        acked = _alert_handled(conn, em, now)
        if acked:
            events += acked
            continue
        events += ladder.expire(conn, em, now, CONNECTED_MAX)
        em = conn.execute("SELECT * FROM emergency_events WHERE id = ?", (row["id"],)).fetchone()
        if em["status"] not in ACTIVE:
            continue
        if em["next_followup_at"] and parse(em["next_followup_at"]) <= now and em["followups_done"] < MAX_FOLLOWUPS:
            events += _followup(conn, em, now)
            em = conn.execute("SELECT * FROM emergency_events WHERE id = ?", (row["id"],)).fetchone()
        if em["followups_done"] >= MAX_FOLLOWUPS and live_call(conn, em["id"]) is None:
            conn.execute("UPDATE emergency_events SET status = 'resolved', resolved_at = ?, next_followup_at = NULL WHERE id = ?", (iso(now), em["id"]))
            events.append(("emergency.changed", {"id": em["id"]}))
    return events


def _followup(conn: sqlite3.Connection, em: sqlite3.Row, now: datetime) -> Events:
    """Round n: call the patient with the check-back line and ring the contact ladder once more."""
    call_id, events = patient_calls.place(conn, now, "followup")
    if call_id is None:
        return []  # her phone is busy: try again on the next tick, nothing is counted
    done = em["followups_done"] + 1
    nxt = iso(now + FOLLOWUP_EVERY) if done < MAX_FOLLOWUPS else None
    conn.execute(
        "UPDATE emergency_events SET followups_done = ?, round = round + 1, next_followup_at = ? WHERE id = ?", (done, nxt, em["id"])
    )
    em = conn.execute("SELECT * FROM emergency_events WHERE id = ?", (em["id"],)).fetchone()
    events.append(("emergency.followup", {"id": em["id"], "round": em["round"], "followups_done": done}))
    if live_call(conn, em["id"]) is None:
        events += ladder.ring(conn, em, 0, now)
    return events
