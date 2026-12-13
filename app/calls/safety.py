"""Safety writes of a call: the warning alert and the stop of all calls (plan 03-02, D-04, D-05, SAFE-01, CALL-11).

The dose call uses these here; the setup and test calls use them in plan 03-06. Neither function commits: the caller's
transaction holds the end of the call, the stop flag and the alerts together, and it publishes the returned events only
after that commit. Alerts are the fixed alert_warning / alert_stop_calls templates filled with the patient's name only:
what the patient said (the transcript, the symptom words) is never part of the alert this module writes (T-03-10); the caregiver-facing quote is stored separately on the records that need one.
"""

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from app import profile_settings
from app.alerts.service import create_alert
from app.db.repo import stop_calls
from app.refdata.loader import ReferenceData, phrase
from app.rx.readback import fill

PATIENT_STOP_REASON = "patient_stop"
WARNING_ALERT_WINDOW = timedelta(minutes=5)

Events = list[tuple[str, dict[str, Any]]]


def _alert(conn: sqlite3.Connection, ref: ReferenceData, patient: dict[str, Any], kind: str, phrase_id: str, now_iso: str) -> Events:
    message = fill(phrase(ref, patient["language"], phrase_id), patient=patient["name"])
    title = "Calls stopped" if kind == "stop_calls" else "Warning sign"
    alert_id = create_alert(conn, type="urgent", severity="urgent", title=title, body=message, now_iso=now_iso,
                            title_hi="कॉल बंद की गईं" if kind == "stop_calls" else "चेतावनी का संकेत",
                            subject=f"{kind}@{now_iso}" if kind == "warning" else kind, kind=kind, patient_id=1).id
    return [("alert.created", {"id": alert_id, "kind": kind, "message": message})]


def stop_all(conn: sqlite3.Connection, ref: ReferenceData, patient: dict[str, Any], now_iso: str) -> Events:
    """No call may be placed from now on: set the stop flag (reason patient_stop) and alert the caregiver.

    Only demo reset clears the flag in this phase (D-P3).
    """
    stop_calls(conn, PATIENT_STOP_REASON, None, now_iso)
    return _alert(conn, ref, patient, "stop_calls", "alert_stop_calls", now_iso)


def raise_warning(conn: sqlite3.Connection, ref: ReferenceData, patient: dict[str, Any], now_iso: str) -> Events:
    """A warning sign was heard: write the caregiver alert. Only the fixed template and the patient's name are stored.

    The family may turn "urgent words" off (setup step 4): no caregiver alert then. The 108 line to the patient is
    spoken by the callers and is never switched off.
    """
    if not profile_settings.rule_on(conn, "urgent_words"):
        return []
    return _alert(conn, ref, patient, "warning", "alert_warning", now_iso)


def _aware(stamp: str) -> datetime:
    parsed = datetime.fromisoformat(stamp)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def warning_open(conn: sqlite3.Connection, now: datetime) -> bool:
    """True while an unacknowledged warning alert created within the window exists."""
    for row in conn.execute("SELECT created_at FROM alerts WHERE kind = 'warning' AND status = 'open'"):
        if _aware(row["created_at"]) >= now - WARNING_ALERT_WINDOW:
            return True
    return False


def raise_warning_once(conn: sqlite3.Connection, ref: ReferenceData, patient: dict[str, Any], now: datetime) -> Events:
    """raise_warning, but not again while an unacknowledged warning from the last 5 minutes is open. Caller commits."""
    if warning_open(conn, now):
        return []
    return raise_warning(conn, ref, patient, now.isoformat(timespec="microseconds"))
