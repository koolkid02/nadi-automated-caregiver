"""What approving a pattern card really does, in one place so the card text can say exactly that.

A pattern alert is about a part of the day (morning, afternoon, evening, night) where doses are often missed. The caregiver
can ask for the reminder to be 30 minutes earlier.

* night: the only part with one safe setting of its own, the patient's bedtime (bedtime doses ring at that time and nothing
  else follows it). Approving moves patients.bedtime 30 minutes earlier, as long as it stays at or after dinner. The ring
  groups are derived from the patient row on every tick, so the change applies to the next night's dose.
* any other part, or a night that would land before dinner: those times are meal times shared with the meal check-ins, so
  Nadi does not move them. The wish is stored as a preference ("pattern_pref:<part>") and the card says it is noted for the
  next schedule.

The result of an approval is stored under app_state "pattern_change:<alert id>" so a reload still shows what happened.
Nothing here commits: the caller owns the transaction.
"""

import json
import sqlite3
from datetime import datetime, timedelta
from typing import Any

SHIFT_MINUTES = 30
SHIFT = "shift"
NOTED = "noted"
CHANGE_KEY = "pattern_change:{id}"
PREF_KEY = "pattern_pref:{part}"
PREF_VALUE = "earlier_30"


def part_of(row: sqlite3.Row | dict[str, Any]) -> str | None:
    """The part of the day a pattern alert is about (the subject inside its dedup key patient|type|subject|date)."""
    pieces = (row["dedup_key"] or "").split("|")
    return pieces[2] if len(pieces) >= 3 and pieces[2] else None


def _hhmm(value: str) -> datetime:
    return datetime.strptime(value, "%H:%M")


def proposal(patient: dict[str, Any] | sqlite3.Row | None, part: str | None) -> dict[str, Any]:
    """What approving would do right now: {"mode": "shift", "from": "21:00", "to": "20:30"} or {"mode": "noted", "part": ...}."""
    if patient is not None and part == "night":
        before = _hhmm(patient["bedtime"])
        after = before - timedelta(minutes=SHIFT_MINUTES)
        if after.date() == before.date() and after >= _hhmm(patient["dinner"]):
            return {"mode": SHIFT, "part": part, "from": before.strftime("%H:%M"), "to": after.strftime("%H:%M")}
    return {"mode": NOTED, "part": part}


def apply_pattern_action(conn: sqlite3.Connection, row: sqlite3.Row, action: str, now_iso: str) -> dict[str, Any] | None:
    """Carry out approve on a pattern alert (skip changes nothing). Returns the stored change, or None."""
    if action != "approve":
        return None
    patient = conn.execute("SELECT * FROM patients WHERE id = 1").fetchone()
    change = proposal(patient, part_of(row))
    if change["mode"] == SHIFT:
        conn.execute("UPDATE patients SET bedtime = ?, updated_at = ? WHERE id = 1", (change["to"], now_iso))
    elif change.get("part"):
        conn.execute(
            "INSERT INTO app_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (PREF_KEY.format(part=change["part"]), PREF_VALUE),
        )
    conn.execute(
        "INSERT INTO app_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (CHANGE_KEY.format(id=row["id"]), json.dumps(change)),
    )
    return change


def stored_change(conn: sqlite3.Connection, alert_id: int) -> dict[str, Any] | None:
    found = conn.execute("SELECT value FROM app_state WHERE key = ?", (CHANGE_KEY.format(id=alert_id),)).fetchone()
    try:
        return json.loads(found["value"]) if found else None
    except ValueError:
        return None
