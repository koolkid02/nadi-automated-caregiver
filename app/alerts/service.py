"""The ONLY place alerts are inserted. Dedup, routing and legacy-column upkeep live here.

create_alert never commits: the caller owns the transaction (a refusal, its alert and the end of a call land together).
"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from app.clock import IST

ALERT_TYPES = ("urgent", "missed_meal", "missed_dose", "refill", "refill_request", "pattern", "profile_flag", "family_message")
SEVERITIES = ("urgent", "warning", "info")
STATUSES = ("open", "handled", "approved", "skipped")
# took: the caregiver says the patient took the missed dose (missed_dose alerts only); it ends as handled.
ACTIONS = {"handled": "handled", "approve": "approved", "skip": "skipped", "took": "handled"}
# Activity kinds that may ever raise an alert: a missed meal only. Walk, water and feeling never do.
ALERTING_ACTIVITY = ("meal",)
# Legacy `kind` written next to `type` so older readers keep working.
LEGACY_KIND = {"urgent": "warning", "missed_dose": "missed_doses"}


def tab_for(alert_type: str) -> str:
    """Which caregiver tab shows this alert: refill_request goes to Medicines, everything else to Alerts."""
    return "medicines" if alert_type == "refill_request" else "alerts"


def activity_may_alert(activity_kind: str) -> bool:
    return activity_kind in ALERTING_ACTIVITY


@dataclass(frozen=True)
class AlertResult:
    id: int
    created: bool  # False when an open alert with the same dedup key absorbed this one (its count went up)


def _day(now_iso: str) -> str:
    parsed = datetime.fromisoformat(now_iso)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(IST).date().isoformat()


def dedup_key(patient_id: int, alert_type: str, subject: str | None, now_iso: str) -> str:
    """(patient, type, medicine/meal, date): one card per day per thing."""
    return f"{patient_id}|{alert_type}|{subject or ''}|{_day(now_iso)}"


def create_alert(
    conn: sqlite3.Connection,
    *,
    type: str,
    title: str,
    body: str,
    now_iso: str,
    severity: str = "warning",
    subject: str | None = None,
    quote: str | None = None,
    quote_lang: str | None = None,
    quote_en: str | None = None,
    patient_id: int = 1,
    kind: str | None = None,
    title_hi: str | None = None,
    body_hi: str | None = None,
) -> AlertResult:
    """Insert an alert, or bump `count` on the open alert with the same dedup key. Does not commit."""
    if type not in ALERT_TYPES:
        raise ValueError(f"unknown alert type {type!r}")
    if severity not in SEVERITIES:
        raise ValueError(f"unknown severity {severity!r}")
    key = dedup_key(patient_id, type, subject, now_iso)
    row = conn.execute(
        "SELECT id FROM alerts WHERE patient_id = ? AND dedup_key = ? AND status = 'open' ORDER BY id DESC LIMIT 1",
        (patient_id, key),
    ).fetchone()
    if row is not None:
        conn.execute("UPDATE alerts SET count = count + 1 WHERE id = ?", (row["id"],))
        return AlertResult(int(row["id"]), False)
    cur = conn.execute(
        "INSERT INTO alerts (patient_id, kind, message, created_at, type, severity, title, body, quote, quote_lang, "
        "quote_en, dedup_key, count, status, title_hi, body_hi) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'open', ?, ?)",
        (patient_id, kind or LEGACY_KIND.get(type, type), body, now_iso, type, severity, title, body, quote,
         quote_lang, quote_en, key, title_hi, body_hi),
    )
    return AlertResult(int(cur.lastrowid), True)


def set_status(conn: sqlite3.Connection, alert_id: int, action: str, now_iso: str) -> bool:
    """Apply handled|approve|skip to an open alert. True when this call changed it. Does not commit."""
    status = ACTIONS[action]
    cur = conn.execute(
        "UPDATE alerts SET status = ?, acknowledged_at = ? WHERE id = ? AND status = 'open'", (status, now_iso, alert_id)
    )
    return cur.rowcount == 1
