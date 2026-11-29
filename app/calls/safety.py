"""Safety writes of a call: the warning alert and the stop of all calls (plan 03-02, D-04, D-05, SAFE-01, CALL-11).

The dose call uses these here; the setup and test calls use them in plan 03-06. Neither function commits: the caller's
transaction holds the end of the call, the stop flag and the alerts together, and it publishes the returned events only
after that commit. Alerts are the fixed alert_warning / alert_stop_calls templates filled with the patient's name only:
what the patient said (the transcript, the symptom words) is never part of an alert and is never stored (T-03-10).
"""

import sqlite3
from typing import Any

from app.db.repo import add_alert, stop_calls
from app.refdata.loader import ReferenceData, phrase
from app.rx.readback import fill

PATIENT_STOP_REASON = "patient_stop"

Events = list[tuple[str, dict[str, Any]]]


def _alert(conn: sqlite3.Connection, ref: ReferenceData, patient: dict[str, Any], kind: str, phrase_id: str, now_iso: str) -> Events:
    message = fill(phrase(ref, patient["language"], phrase_id), patient=patient["name"])
    alert_id = add_alert(conn, kind, message, now_iso)
    return [("alert.created", {"id": alert_id, "kind": kind, "message": message})]


def stop_all(conn: sqlite3.Connection, ref: ReferenceData, patient: dict[str, Any], now_iso: str) -> Events:
    """No call may be placed from now on: set the stop flag (reason patient_stop) and alert the caregiver.

    Only demo reset clears the flag in this phase (D-P3).
    """
    stop_calls(conn, PATIENT_STOP_REASON, None, now_iso)
    return _alert(conn, ref, patient, "stop_calls", "alert_stop_calls", now_iso)


def raise_warning(conn: sqlite3.Connection, ref: ReferenceData, patient: dict[str, Any], now_iso: str) -> Events:
    """A warning sign was heard: write the caregiver alert. Only the fixed template and the patient's name are stored."""
    return _alert(conn, ref, patient, "warning", "alert_warning", now_iso)
