"""Nadi's SIMULATED calls to the patient during an emergency: kind 'emergency', slot_label = which fixed line it speaks
(connecting, unreached, followup). It is an ordinary calls row: the patient's phone rings through call.incoming."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from app.db.repo import calls_stopped
from app.emergency.model import EMERGENCY_KIND, iso

Events = list[tuple[str, dict]]


def place(conn: sqlite3.Connection, now: datetime, label: str) -> tuple[int | None, Events]:
    """Ring the patient's phone with one fixed line. Nothing is placed while another call is ringing or open (the phone
    strip still shows the state). Returns (call id or None, events to publish after the commit)."""
    if calls_stopped(conn) is not None:  # "stop calling me" is honoured for Nadi's calls to her; the caregiver is still rung
        return None, []
    if conn.execute("SELECT 1 FROM calls WHERE state IN ('ringing', 'active') LIMIT 1").fetchone():
        return None, []
    row = conn.execute("SELECT language FROM patients WHERE id = 1").fetchone()
    lang = row["language"] if row else "en"
    cur = conn.execute(
        "INSERT INTO calls (patient_id, kind, slot_label, language, state, created_at) VALUES (1, ?, ?, ?, 'ringing', ?)",
        (EMERGENCY_KIND, label, lang, iso(now)),
    )
    call_id = int(cur.lastrowid)
    return call_id, [("call.incoming", {"call_id": call_id, "kind": EMERGENCY_KIND, "language": lang, "slot_label": label})]
