"""Pure escalation and urgent-bypass rules (no I/O, no clock reads).

Missed dose: call -> no answer after RETRY_AFTER -> retry once -> caregiver alert (P0, urgent severity).
Urgent alerts bypass quiet hours and daily limits; nothing else does.
"""

from datetime import datetime, time, timedelta

RETRY_AFTER = timedelta(minutes=15)
MAX_CALL_ATTEMPTS = 2  # the first call plus one retry

WAIT, RETRY, ALERT_CAREGIVER = "wait", "retry", "alert_caregiver"


def next_step(answered: bool, attempts: int, since_last_attempt: timedelta) -> str:
    """What happens next for a dose whose last call ended `since_last_attempt` ago after `attempts` calls."""
    if answered:
        return WAIT  # the dose conversation decides taken/missed itself
    if since_last_attempt < RETRY_AFTER:
        return WAIT
    if attempts < MAX_CALL_ATTEMPTS:
        return RETRY
    return ALERT_CAREGIVER


def is_urgent(alert_type: str, severity: str) -> bool:
    return severity == "urgent" or alert_type == "urgent"


def in_quiet_hours(at: time, start: time, end: time) -> bool:
    """Quiet window that may wrap midnight, e.g. 22:00-07:00."""
    if start <= end:
        return start <= at < end
    return at >= start or at < end


def may_notify(alert_type: str, severity: str, at: datetime, quiet_start: time, quiet_end: time,
               sent_today: int, daily_limit: int) -> bool:
    """Quiet hours and the daily limit hold back everything except urgent alerts."""
    if is_urgent(alert_type, severity):
        return True
    return not in_quiet_hours(at.time(), quiet_start, quiet_end) and sent_today < daily_limit
