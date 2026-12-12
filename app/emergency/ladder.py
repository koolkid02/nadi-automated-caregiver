"""The ladder: ring the contacts one at a time (setup step 1 order), RING_SECONDS each; a decline or no answer moves to the
next; after the last one fails the patient is told once and a high-severity alert is written for whoever opens the app."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from app.alerts.service import create_alert
from app.emergency import patient_calls, phrases
from app.emergency.model import RING_SECONDS, contacts, iso, parse

Events = list[tuple[str, dict]]


def ring(conn: sqlite3.Connection, em: sqlite3.Row, position: int, now: datetime) -> Events:
    """Ring the contact at `position` of the current contact list, or run out of contacts."""
    found = contacts(conn)
    if position >= len(found):
        return exhausted(conn, em, now)
    who = found[position]
    cur = conn.execute(
        "INSERT INTO caregiver_calls (emergency_id, contact_name, contact_phone, role, position, round, state, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, 'ringing', ?)",
        (em["id"], who["name"], who["phone"], "caregiver" if position == 0 else "contact", position, em["round"], iso(now)),
    )
    payload = {"emergency_id": em["id"], "call_id": int(cur.lastrowid), "contact_name": who["name"], "position": position}
    return [("caregiver.ringing", payload), ("emergency.changed", {"id": em["id"]})]


def fail(conn: sqlite3.Connection, call: sqlite3.Row, state: str, now: datetime) -> Events:
    """A ringing call ended without an answer (declined or no_answer): ring the next contact, or run out."""
    changed = conn.execute(
        "UPDATE caregiver_calls SET state = ?, ended_at = ? WHERE id = ? AND state = 'ringing'", (state, iso(now), call["id"])
    ).rowcount
    if changed != 1:
        return []
    em = conn.execute("SELECT * FROM emergency_events WHERE id = ?", (call["emergency_id"],)).fetchone()
    if em is None or em["status"] not in ("alerting", "connected", "unreached"):
        return []
    return ring(conn, em, call["position"] + 1, now)


def exhausted(conn: sqlite3.Connection, em: sqlite3.Row, now: datetime) -> Events:
    """Nobody answered. The first time: status unreached, the patient is told, a high-severity alert is written."""
    events: Events = [("emergency.changed", {"id": em["id"]})]
    if em["status"] == "alerting":
        conn.execute("UPDATE emergency_events SET status = 'unreached', unreached_at = ? WHERE id = ?", (iso(now), em["id"]))
    if em["unreached_noted"]:
        return events
    conn.execute("UPDATE emergency_events SET unreached_noted = 1 WHERE id = ?", (em["id"],))
    patient = conn.execute("SELECT name FROM patients WHERE id = 1").fetchone()
    name = patient["name"] if patient else ""
    result = create_alert(
        conn, type="urgent", severity="urgent", now_iso=iso(now), patient_id=1, kind="emergency_unreached",
        title=phrases.line("en", "alert_unreached_title"), body=phrases.line("en", "alert_unreached_body", patient=name),
        title_hi=phrases.line("hi", "alert_unreached_title"), body_hi=phrases.line("hi", "alert_unreached_body", patient=name),
        subject=f"emergency_unreached@{em['id']}",
    )
    events.append(("alert.created", {"id": result.id, "kind": "emergency_unreached"}))
    _call_id, rang = patient_calls.place(conn, now, "unreached")
    events += rang
    events.append(("emergency.unreached", {"id": em["id"]}))
    return events


def expire(conn: sqlite3.Connection, em: sqlite3.Row, now: datetime, closing: timedelta) -> Events:
    """Ring timeouts: a contact's phone that rang RING_SECONDS without an answer is no_answer (next contact); an answered
    simulated call nobody hung up is closed after `closing`."""
    events: Events = []
    cutoff = now - timedelta(seconds=RING_SECONDS)
    for call in conn.execute("SELECT * FROM caregiver_calls WHERE emergency_id = ? AND state = 'ringing'", (em["id"],)).fetchall():
        if parse(call["created_at"]) <= cutoff:
            events += fail(conn, call, "no_answer", now)
    for call in conn.execute("SELECT * FROM caregiver_calls WHERE emergency_id = ? AND state = 'answered'", (em["id"],)).fetchall():
        if parse(call["answered_at"]) <= now - closing:
            conn.execute("UPDATE caregiver_calls SET state = 'ended', ended_at = ? WHERE id = ?", (iso(now), call["id"]))
            events.append(("emergency.changed", {"id": em["id"]}))
    return events
