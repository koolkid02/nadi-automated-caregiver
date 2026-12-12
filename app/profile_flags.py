"""Turn profile_rules flags into caregiver alerts (the only alert writer is alerts.service.create_alert).

* when a prescription is confirmed: every active medicine against the allergies and conditions in the profile;
* when a meal is reported on a call: the words against the conditions and diet in the profile.

Alerts are type profile_flag on the Alerts tab, severity from the rule (warning or info), English in title/body and
Hindi in title_hi/body_hi (the card shows the caregiver's language). One card per rule and medicine (or term) per day.
The wording always asks the family to check with the doctor or pharmacist, and nothing here ever says a medicine or a food
is safe: no flag only means no demo rule matched. Nothing here commits: the caller owns the transaction.
"""

import sqlite3
from typing import Any

from app import profile_rules, profile_settings
from app.alerts.service import create_alert

TITLE_EN = "Check with the doctor or pharmacist"
TITLE_HI = "डॉक्टर या फार्मासिस्ट से पूछें"
_rules_cache: list[dict[str, Any]] | None = None


def _rules() -> list[dict[str, Any]]:
    global _rules_cache
    if _rules_cache is None:
        _rules_cache = profile_rules.load_rules()
    return _rules_cache


def _write(conn: sqlite3.Connection, flag: profile_rules.Flag, now_iso: str) -> tuple[int, bool]:
    subject_label = {"drug_allergy": "Medicine", "condition_drug": "Medicine", "condition_food": "Food"}.get(flag.kind, "Item")
    subject_hi = {"Medicine": "दवा", "Food": "खाना"}.get(subject_label, "")
    result = create_alert(
        conn, type="profile_flag", severity=flag.severity, now_iso=now_iso, subject=f"{flag.rule_id}:{flag.subject.casefold()}",
        title=f"{TITLE_EN}: {flag.subject}", body=flag.message_en,
        title_hi=f"{TITLE_HI}: {flag.subject}" if subject_hi else TITLE_HI, body_hi=flag.message_hi,
    )
    return result.id, result.created


def medicine_flag_events(conn: sqlite3.Connection, now_iso: str) -> list[tuple[str, dict[str, Any]]]:
    """Flag the active medicines against the saved profile; returns alert.created events (only for new cards)."""
    profile = profile_settings.health_profile(conn)
    if not any(profile.values()):
        return []
    rows = conn.execute("SELECT brand, matched_brand, generic_ingredients FROM medicines WHERE patient_id = 1 AND active = 1").fetchall()
    meds = []
    for r in rows:
        generics = [g.strip() for g in (r["generic_ingredients"] or "").replace(";", ",").replace("+", ",").split(",") if g.strip()]
        meds.append({"brand": r["brand"], "matched_brand": r["matched_brand"], "generic_ingredients": generics})
    events = []
    for flag in profile_rules.check_medicines(profile, meds, _rules()):
        alert_id, created = _write(conn, flag, now_iso)
        if created:
            events.append(("alert.created", {"id": alert_id}))
    return events


def meal_flag_events(conn: sqlite3.Connection, text: str, lang: str, now_iso: str) -> list[tuple[str, dict[str, Any]]]:
    """Flag the foods in a reported meal against the saved profile."""
    profile = profile_settings.health_profile(conn)
    if not any(profile.values()):
        return []
    events = []
    for flag in profile_rules.check_meal_text(profile, text, _rules()):
        alert_id, created = _write(conn, flag, now_iso)
        if created:
            events.append(("alert.created", {"id": alert_id}))
    return events
