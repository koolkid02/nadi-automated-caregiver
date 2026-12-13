"""Tell the family: what Nadi cannot answer, or what the patient asked to be passed on, reaches the caregiver.

Two writes, both without a commit (the caller owns the transaction):

* family_questions: the line the visit summary's "family questions" section shows ("Amma: ...");
* one info alert (type family_message, Alerts tab) through app.alerts.service.create_alert, the only alert writer, with the
  patient's own words as the quote and an English gloss.

Dedup, per day and per identical question: the alert by its dedup key (patient, type, subject, IST date) and the
family_questions row by its text. Asking twice makes no second card.

Consent: without the caregiver-view consent nothing is written, and `sent` is False, so the patient is never told that the
family was told. Personal identifiers (phone and ID numbers) are removed from the stored words first (Presidio scrubber).
This is the one place a patient's words are stored by Ask Nadi, and only for a question Nadi passed on.
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.alerts.service import create_alert
from app.ask import phrases
from app.clock import IST
from app.privacy import Scrubber
from app.rx.utterance import normalise

MAX_QUOTE_CHARS = 200
ALERT_TYPE = "family_message"

# reason -> (alert kind of card, gloss key). `lonely` has its own gentle card.
REASONS = ("reach_family", "unknown", "no_info", "lonely", "stock", "doctor_question")


@dataclass(frozen=True)
class RelayResult:
    sent: bool  # the family can see it (consent on and written, or already written today)
    created: bool  # a new card was made now
    alert_id: int | None = None


def _quote(text: str, patient: dict[str, Any], lang: str) -> str:
    cleaned = " ".join((text or "").split())[:MAX_QUOTE_CHARS]
    redact = [str(patient.get(k) or "") for k in ("phone", "caregiver_phone")]
    scrubbed = Scrubber().scrub(cleaned, redact=redact)
    if scrubbed.refused or scrubbed.found:
        return phrases.line(lang, "alert_private")
    return cleaned


def _day(now_iso: str) -> str:
    return datetime.fromisoformat(now_iso).astimezone(IST).date().isoformat()


def _subject(text: str) -> str:
    return "ask:" + hashlib.sha1(normalise(text).encode("utf-8")).hexdigest()[:12]


def _already_today(conn: sqlite3.Connection, patient_id: int, line: str, now_iso: str) -> bool:
    day = _day(now_iso)
    for row in conn.execute("SELECT created_at FROM family_questions WHERE patient_id = ? AND text = ?", (patient_id, line)):
        try:
            if _day(row["created_at"]) == day:
                return True
        except ValueError:
            continue
    return False


def relay_to_family(
    conn: sqlite3.Connection, patient: dict[str, Any], *, text: str, lang: str, reason: str, who: str, now_iso: str
) -> RelayResult:
    """Write the family question and the info alert for one patient question. Never commits."""
    if reason not in REASONS:
        raise ValueError(f"unknown relay reason {reason!r}")
    if not patient.get("consent_caregiver_view"):
        return RelayResult(False, False)
    pid = int(patient.get("id") or 1)
    quote = _quote(text, patient, lang)
    gloss = phrases.line("en", f"gloss_{'lonely' if reason == 'lonely' else reason}")
    lonely = reason == "lonely"
    line = phrases.line("en", "family_question", who=who, quote=quote)
    created = False
    if not _already_today(conn, pid, line, now_iso) and not lonely:
        conn.execute(
            "INSERT INTO family_questions (patient_id, text, created_at) VALUES (?, ?, ?)", (pid, line[:500], now_iso)
        )
        created = True
    alert = create_alert(
        conn,
        type=ALERT_TYPE,
        severity="info",
        now_iso=now_iso,
        patient_id=pid,
        subject=_subject(text),
        title=phrases.line("en", "alert_title_lonely" if lonely else "alert_title", who=who),
        body=phrases.line("en", "alert_body_lonely" if lonely else "alert_body", who=who, quote=quote),
        title_hi=phrases.line("hi", "alert_title_lonely" if lonely else "alert_title", who=who),
        body_hi=phrases.line("hi", "alert_body_lonely" if lonely else "alert_body", who=who, quote=quote),
        quote=quote,
        quote_lang=lang,
        quote_en=quote if lang == "en" else gloss,
        kind="family_message",
    )
    return RelayResult(True, created or alert.created, alert.id)
