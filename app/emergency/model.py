"""Constants, row helpers and the contact list of the emergency redirect. Timings live here, not in the environment."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from app import profile_settings

RING_SECONDS = 60  # one contact's phone rings this long
FOLLOWUP_EVERY = timedelta(minutes=5)  # the check-back call to the patient, and a new ladder round
MAX_FOLLOWUPS = 3  # check-back rounds after the first
CONNECTED_MAX = timedelta(minutes=10)  # an answered simulated call that is never hung up is closed after this
EMERGENCY_KIND = "emergency"  # calls.kind of Nadi's calls to the patient (connecting, unreached, check-back)

ACTIVE = ("alerting", "connected", "unreached")
LIVE_CALL = ("ringing", "answered")


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def parse(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=timezone.utc)


def eligible(conn: sqlite3.Connection, patient: dict[str, Any] | None) -> bool:
    """The family's rules: the urgent-words rule on AND the caregiver-view consent given. Quiet hours never apply."""
    if patient is None or not patient.get("consent_caregiver_view"):
        return False
    return profile_settings.rule_on(conn, "urgent_words")


def contacts(conn: sqlite3.Connection) -> list[dict[str, str]]:
    """The people Nadi may ring, in the order of setup step 1 (the caregiver first), without empty names."""
    profile = profile_settings.read_profile(conn)
    found = (profile or {}).get("contacts") or []
    return [{"name": c["name"].strip(), "phone": (c.get("phone") or "").strip()} for c in found if (c.get("name") or "").strip()]


def first_name(name: str) -> str:
    return name.split()[0] if name.strip() else ""


def active(conn: sqlite3.Connection) -> sqlite3.Row | None:
    marks = ",".join("?" for _ in ACTIVE)
    return conn.execute(f"SELECT * FROM emergency_events WHERE status IN ({marks}) ORDER BY id DESC LIMIT 1", ACTIVE).fetchone()


def emergency(conn: sqlite3.Connection, emergency_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM emergency_events WHERE id = ?", (emergency_id,)).fetchone()


def live_call(conn: sqlite3.Connection, emergency_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM caregiver_calls WHERE emergency_id = ? AND state IN ('ringing', 'answered') ORDER BY id DESC LIMIT 1", (emergency_id,)
    ).fetchone()


def caregiver_name(conn: sqlite3.Connection) -> str:
    found = contacts(conn)
    return found[0]["name"] if found else ""
