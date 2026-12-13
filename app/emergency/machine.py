"""The emergency state machine: start, answer, decline, hangup, acknowledge. None of these commit; each returns the events
to publish after the caller's commit. The patient's words are not stored here: the urgent alert (alerts.quote) keeps them.

status: alerting -> connected (a contact answered) | unreached (the ladder ran out) -> acknowledged (a human said "I'm with
her", or the urgent alert was marked handled) | resolved (the follow-ups ran out). The call stays simulated throughout.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

from app.alerts import rules
from app.alerts.service import set_status
from app.calls.turns import Say, TurnOut
from app.emergency import ladder, patient_calls, phrases
from app.emergency.model import FOLLOWUP_EVERY, active, caregiver_name, contacts, eligible, first_name, iso

Events = list[tuple[str, dict[str, Any]]]
QUICK_REPLIES = ["OK"]


def warning_line(conn: sqlite3.Connection, patient: dict[str, Any] | None, lang: str) -> Say | None:
    """The calm fixed line for an emergency word, or None when the redirect does not apply (the caller then says the
    plain 108 line, as before). It always keeps the 108 line. With nobody to ring it says so at once."""
    if not eligible(conn, patient):
        return None
    name = caregiver_name(conn)
    key = "alerting" if name else "unreached"
    return Say(text=phrases.line(lang, key, caregiver=first_name(name)), lang=lang, phrase_id=f"emergency_{key}")


def _alert_id(conn: sqlite3.Connection, alert_events: Events) -> int | None:
    for kind, data in alert_events:
        if kind == "alert.created" and data.get("id"):
            return int(data["id"])
    row = conn.execute("SELECT id FROM alerts WHERE kind = 'warning' AND status = 'open' ORDER BY id DESC LIMIT 1").fetchone()
    return int(row["id"]) if row else None


def start(
    conn: sqlite3.Connection,
    patient: dict[str, Any] | None,
    now: datetime,
    *,
    call_id: int | None,
    source: str,
    alert_events: Events,
    quote: str | None = None,
    quote_lang: str | None = None,
) -> Events:
    """An emergency word was heard: start the redirect (once at a time) and ring the first contact. [] when the family's
    rules say no (urgent words off, no caregiver-view consent) or an emergency is already running."""
    if not eligible(conn, patient) or active(conn) is not None:
        return []
    alert_id = _alert_id(conn, alert_events)
    if quote and alert_id is not None:  # the caregiver's phone shows her own words: they ride on the alert, as they already do
        rules.urgent_alert(conn, iso(now), quote, quote_lang or (patient or {}).get("language"), quote if quote_lang in (None, "en") else None)
    cur = conn.execute(
        "INSERT INTO emergency_events (patient_id, call_id, alert_id, source, status, round, started_at, next_followup_at) "
        "VALUES (1, ?, ?, ?, 'alerting', 1, ?, ?)",
        (call_id, alert_id, source, iso(now), iso(now + FOLLOWUP_EVERY)),
    )
    em = conn.execute("SELECT * FROM emergency_events WHERE id = ?", (cur.lastrowid,)).fetchone()
    events: Events = [("emergency.started", {"id": em["id"], "alert_id": alert_id})]
    events += ladder.ring(conn, em, 0, now)
    return events


def _call(conn: sqlite3.Connection, call_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM caregiver_calls WHERE id = ?", (call_id,)).fetchone()


def answer(conn: sqlite3.Connection, call_id: int, now: datetime) -> Events | None:
    """The caregiver accepted the simulated ring. None when the call is no longer ringing (the route answers 409)."""
    call = _call(conn, call_id)
    if call is None or call["state"] != "ringing":
        return None
    em = conn.execute("SELECT * FROM emergency_events WHERE id = ?", (call["emergency_id"],)).fetchone()
    if em is None or em["status"] not in ("alerting", "connected", "unreached"):
        return None
    conn.execute("UPDATE caregiver_calls SET state = 'answered', answered_at = ? WHERE id = ? AND state = 'ringing'", (iso(now), call_id))
    conn.execute("UPDATE emergency_events SET status = 'connected', connected_at = ? WHERE id = ?", (iso(now), em["id"]))
    events: Events = [("caregiver.answered", {"emergency_id": em["id"], "call_id": call_id, "contact_name": call["contact_name"]})]
    _patient_call_id, rang = patient_calls.place(conn, now, "connecting")  # "I'm connecting you to {caregiver} now"
    events += rang
    events.append(("emergency.changed", {"id": em["id"]}))
    return events


def decline(conn: sqlite3.Connection, call_id: int, now: datetime) -> Events | None:
    call = _call(conn, call_id)
    if call is None or call["state"] != "ringing":
        return None
    return ladder.fail(conn, call, "declined", now)


def hangup(conn: sqlite3.Connection, call_id: int, now: datetime) -> Events | None:
    """End an ANSWERED simulated call ("I can't reach her", or End call). The emergency stays open: only an
    acknowledgement stops the check-back calls."""
    call = _call(conn, call_id)
    if call is None or call["state"] != "answered":
        return None
    conn.execute("UPDATE caregiver_calls SET state = 'ended', ended_at = ? WHERE id = ?", (iso(now), call_id))
    return [("emergency.changed", {"id": call["emergency_id"]})]


def acknowledge(conn: sqlite3.Connection, emergency_id: int, now: datetime, by: str = "caregiver") -> Events | None:
    """A human has it ("I'm with her", or the urgent alert was marked handled): stop the ladder and the check-back calls.
    By the caregiver the urgent alert card is marked handled too. None when it is not running."""
    em = conn.execute("SELECT * FROM emergency_events WHERE id = ?", (emergency_id,)).fetchone()
    if em is None or em["status"] not in ("alerting", "connected", "unreached"):
        return None
    stamp = iso(now)
    conn.execute(
        "UPDATE emergency_events SET status = 'acknowledged', acknowledged_at = ?, acknowledged_by = ?, next_followup_at = NULL WHERE id = ?",
        (stamp, by, emergency_id),
    )
    conn.execute(
        "UPDATE caregiver_calls SET state = 'ended', ended_at = ? WHERE emergency_id = ? AND state IN ('ringing', 'answered')", (stamp, emergency_id)
    )
    events: Events = [("emergency.acknowledged", {"id": emergency_id, "by": by}), ("emergency.changed", {"id": emergency_id})]
    if by == "caregiver" and em["alert_id"] and set_status(conn, int(em["alert_id"]), "handled", stamp):
        events.append(("alert.acknowledged", {"id": int(em["alert_id"])}))
    # "Nobody answered" is no longer true once a human has it: close that card too, so the screen does not contradict itself
    for row in conn.execute("SELECT id FROM alerts WHERE dedup_key LIKE ? AND status = 'open'", (f"%emergency_unreached@{emergency_id}|%",)).fetchall():
        if set_status(conn, int(row["id"]), "handled", stamp):
            events.append(("alert.acknowledged", {"id": int(row["id"])}))
    return events


def call_turn(conn: sqlite3.Connection, row: sqlite3.Row) -> TurnOut:
    """What Nadi says when the patient answers one of her emergency calls: one fixed line, then OK (a plain tap or voice)."""
    lang = row["language"]
    key = row["slot_label"] if row["slot_label"] in ("connecting", "unreached", "followup") else "followup"
    text = phrases.line(lang, key, caregiver=first_name(caregiver_name(conn)))
    say = [Say(text=text, lang=lang, phrase_id=f"emergency_{key}")]
    return TurnOut(call_id=row["id"], state="active", say=say, expects="reply", quick_replies=list(QUICK_REPLIES), ended=False)
