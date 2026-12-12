"""Alert creators: what a call or a periodic scan turns into caregiver alerts (all through create_alert).

* skipped meal -> missed_meal alert (walk, water and feeling are only logged, never alert);
* urgent symptom -> urgent alert at once, with the patient's quote and an English line;
* order request -> refill_request alert (Medicines tab) naming prescribed medicines at or near zero stock, each with a
  pending demo order the caregiver can approve or skip;
* scan(): low stock (<= LOW_STOCK_DAYS days left) -> refill alert, and a pattern alert when the same part of the day was
  missed on PATTERN_MISSES or more of the last PATTERN_DAYS days.

Nothing here commits: the caller owns the transaction. scan() is idempotent: a thing already alerted today (in any status)
is not alerted again, so handling a card never makes the next tick raise it afresh.
"""

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from app.alerts import orders
from app.alerts.service import activity_may_alert, create_alert, dedup_key
from app.clock import IST

LOW_STOCK_DAYS = 7.0
PATTERN_DAYS = 7
PATTERN_MISSES = 3

# Hindi card text for the caregiver's language (the UI falls back to the English title/body when a Hindi one is missing).
MEAL_HI = {"breakfast": "नाश्ता", "lunch": "दोपहर का खाना", "dinner": "रात का खाना"}
PART_HI = {"morning": "सुबह", "afternoon": "दोपहर", "evening": "शाम", "night": "रात"}

# Part of the day by IST hour of the scheduled dose.
_BUCKETS = ((5, 11, "morning"), (11, 16, "afternoon"), (16, 20, "evening"))


def part_of_day(hour: int) -> str:
    for start, end, name in _BUCKETS:
        if start <= hour < end:
            return name
    return "night"


def meal_for(now_iso: str) -> str:
    hour = datetime.fromisoformat(now_iso).astimezone(IST).hour if datetime.fromisoformat(now_iso).tzinfo else 12
    return "breakfast" if hour < 11 else "lunch" if hour < 16 else "dinner"


def _med_name(row: sqlite3.Row) -> str:
    return row["matched_brand"] or row["brand"]


def days_left(row: sqlite3.Row) -> float | None:
    per_day = orders.daily_qty(row)
    if row["stock_left"] is None or per_day <= 0:
        return None
    return float(row["stock_left"]) / per_day


def low_stock(conn: sqlite3.Connection, patient_id: int = 1) -> list[sqlite3.Row]:
    """Active, scheduled medicines with a known stock of LOW_STOCK_DAYS days or less, fewest days first."""
    found = []
    for row in conn.execute("SELECT * FROM medicines WHERE patient_id = ? AND active = 1 AND is_sos = 0", (patient_id,)):
        left = days_left(row)
        if left is not None and left <= LOW_STOCK_DAYS:
            found.append((left, row))
    return [row for _, row in sorted(found, key=lambda pair: pair[0])]


def _exists(conn: sqlite3.Connection, patient_id: int, alert_type: str, subject: str, now_iso: str) -> bool:
    key = dedup_key(patient_id, alert_type, subject, now_iso)
    return conn.execute("SELECT 1 FROM alerts WHERE patient_id = ? AND dedup_key = ? LIMIT 1", (patient_id, key)).fetchone() is not None


# -- from a call ---------------------------------------------------------------------------------------------


def skipped_meal_alert(conn: sqlite3.Connection, now_iso: str, quote: str | None, quote_lang: str | None,
                       quote_en: str | None, patient_id: int = 1) -> int | None:
    """A skipped meal alerts the caregiver. Returns the alert id (None if meals may not alert)."""
    if not activity_may_alert("meal"):
        return None
    meal = meal_for(now_iso)
    return create_alert(conn, type="missed_meal", severity="warning", title="Missed meal", body=f"Skipped {meal} today.",
                        now_iso=now_iso, subject=meal,
                        title_hi="खाना छूटा", body_hi=f"आज {MEAL_HI[meal]} नहीं खाया।", quote=quote, quote_lang=quote_lang, quote_en=quote_en,
                        patient_id=patient_id).id


def urgent_alert(conn: sqlite3.Connection, now_iso: str, quote: str | None, quote_lang: str | None,
                 quote_en: str | None, patient_id: int = 1) -> tuple[int, bool]:
    """An urgent symptom: the alert is written now. When the call's warning-word path already raised one a moment ago it
    gets the quote instead of a second card. Returns (alert id, created)."""
    now = datetime.fromisoformat(now_iso)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    for row in conn.execute("SELECT id, created_at FROM alerts WHERE kind = 'warning' AND status = 'open' ORDER BY id DESC"):
        created = datetime.fromisoformat(row["created_at"])
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if abs(now - created) <= timedelta(minutes=5):
            conn.execute("UPDATE alerts SET quote = ?, quote_lang = ?, quote_en = ? WHERE id = ?", (quote, quote_lang, quote_en, row["id"]))
            return int(row["id"]), False
    result = create_alert(conn, type="urgent", severity="urgent", title="Urgent: symptom reported",
                          body="The patient reported a symptom on a call. Please check on them now.", now_iso=now_iso,
                          subject=f"urgent_symptom@{now_iso}", title_hi="तुरंत: लक्षण बताया गया",
                          body_hi="मरीज़ ने फ़ोन पर कोई लक्षण बताया। कृपया अभी उनका हाल पूछें।", quote=quote, quote_lang=quote_lang, quote_en=quote_en,
                          patient_id=patient_id)
    return result.id, result.created


def refill_request_alert(conn: sqlite3.Connection, patient: dict[str, Any], now_iso: str, quote: str | None,
                         quote_lang: str | None, quote_en: str | None, reason: str = "ran out") -> int:
    """The patient asked for more medicine: one card on the Medicines tab with the quote, naming prescribed medicines that
    are at or near zero stock, each with a pending demo order. A repeat the same day only bumps the count."""
    patient_id = int(patient.get("id") or 1)
    low = low_stock(conn, patient_id)
    names = ", ".join(_med_name(row) for row in low)
    body = f"The patient asked for more medicine. Running low: {names}." if names else "The patient asked for more medicine."
    body += f" Reason: {reason}."
    body_hi = "मरीज़ ने और दवा माँगी है।" + (f" कम बची: {names}।" if names else "") + (" वजह: टूटी या खो गई।" if reason != "ran out" else " वजह: खत्म हो गई।")
    result = create_alert(conn, type="refill_request", severity="warning", title="Refill requested", body=body, now_iso=now_iso,
                          title_hi="रिफिल का अनुरोध", body_hi=body_hi,
                          subject="refill_request" if reason == "ran out" else "refill_request_damaged", quote=quote, quote_lang=quote_lang, quote_en=quote_en, patient_id=patient_id)
    if result.created:
        for row in low:
            orders.create_order_request(conn, patient, row["id"], None, now_iso, alert_id=result.id)
    return result.id


# -- periodic scan ---------------------------------------------------------------------------------------------


def _refill_scan(conn: sqlite3.Connection, patient: dict[str, Any], now_iso: str) -> list[int]:
    created = []
    patient_id = int(patient.get("id") or 1)
    for row in low_stock(conn, patient_id):
        name = _med_name(row)
        if _exists(conn, patient_id, "refill", name, now_iso):
            continue
        if conn.execute("SELECT 1 FROM orders WHERE medicine_id = ? AND status = 'pending' LIMIT 1", (row["id"],)).fetchone():
            continue  # a pending order already waits for approval (Medicines tab); a second refill card would repeat it
        left = days_left(row)
        days = max(0, int(left)) if left is not None else 0
        when = "has run out" if (row["stock_left"] or 0) <= 0 else f"about {days} day{'s' if days != 1 else ''} left"
        when_hi = "खत्म हो गई है" if (row["stock_left"] or 0) <= 0 else f"लगभग {days} दिन की बची है"
        alert = create_alert(conn, type="refill", severity="warning", title=f"Refill {name}", body=f"{name} {when}.",
                             title_hi=f"रिफिल: {name}", body_hi=f"{name} {when_hi}।", now_iso=now_iso, subject=name, patient_id=patient_id)
        orders.create_order_request(conn, patient, row["id"], None, now_iso, alert_id=alert.id)
        created.append(alert.id)
    return created


def missed_days_by_part(conn: sqlite3.Connection, now: datetime) -> dict[str, int]:
    """For each part of the day, on how many distinct IST days of the last PATTERN_DAYS a dose was missed."""
    since = (now - timedelta(days=PATTERN_DAYS)).astimezone(timezone.utc).isoformat()
    days: dict[str, set[str]] = {}
    for row in conn.execute("SELECT scheduled_at FROM dose_events WHERE status = 'missed' AND scheduled_at >= ?", (since,)):
        at = datetime.fromisoformat(row["scheduled_at"])
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        local = at.astimezone(IST)
        days.setdefault(part_of_day(local.hour), set()).add(local.date().isoformat())
    return {part: len(found) for part, found in days.items()}


def _pattern_scan(conn: sqlite3.Connection, patient: dict[str, Any], now: datetime, now_iso: str) -> list[int]:
    created = []
    patient_id = int(patient.get("id") or 1)
    for part, count in sorted(missed_days_by_part(conn, now).items()):
        if count < PATTERN_MISSES or _exists(conn, patient_id, "pattern", part, now_iso):
            continue
        alert = create_alert(conn, type="pattern", severity="warning", title=f"Pattern: {part} doses missed",
                             title_hi=f"पैटर्न: {PART_HI[part]} की दवाइयाँ छूटीं",
                             body_hi=f"पिछले {PATTERN_DAYS} में से {count} दिन {PART_HI[part]} की दवाइयाँ छूटीं।",
                             body=f"{part.capitalize()} doses were missed on {count} of the last {PATTERN_DAYS} days.",
                             now_iso=now_iso, subject=part, patient_id=patient_id)
        created.append(alert.id)
    return created


def scan(conn: sqlite3.Connection, patient: dict[str, Any] | None, now: datetime) -> list[tuple[str, dict[str, Any]]]:
    """Low-stock and pattern alerts for `now`. Returns alert.created events for the caller to publish after its commit."""
    if patient is None:
        return []
    now_iso = now.astimezone(timezone.utc).isoformat(timespec="microseconds")
    ids = _refill_scan(conn, patient, now_iso) + _pattern_scan(conn, patient, now, now_iso)
    return [("alert.created", {"id": alert_id}) for alert_id in ids]
