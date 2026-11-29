"""The DB-driven tick: decide from the database and the app clock whether to ring.

The 5-second scheduler job and the time-travel button both call tick(). Nothing is
remembered in memory between ticks, so a restart or a time jump cannot lose or
duplicate a call: the UNIQUE(patient_id, kind, slot_at) index is the guard.

Rules (D-12, PROF-03, D-05): no profile -> no call; calls stopped by a patient's No -> no call; call consent off -> no call; a slot is
"due" only for SLOT_GRACE after it starts, so a restart never rings an old slot.
Events are published only after the transaction is committed, and no transaction is
ever held across an await.
"""

import asyncio
import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.calls.bus import EventBus
from app.calls.slots import DEFAULT_MEAL_TIMES, MEAL_LABELS, Slot, latest_due_slot, next_meal_slot
from app.db.connection import connect
from app.db.repo import calls_stopped, get_patient
from app.providers.base import Providers
from app.refdata.loader import ReferenceData, phrase

log = logging.getLogger("nadi")

RING_TIMEOUT = timedelta(seconds=30)
SLOT_GRACE = timedelta(minutes=10)
# A call that was answered but never replied to must not block the next slot forever.
ACTIVE_TIMEOUT = timedelta(minutes=5)

TEST_KIND = "test"


@dataclass(frozen=True)
class TickResult:
    rang: bool
    call_id: int | None
    reason: str


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _meal_times(patient: dict | None) -> dict[str, str]:
    if not patient:
        return dict(DEFAULT_MEAL_TIMES)
    return {label: patient[label] for label in MEAL_LABELS}


def end_call(conn: sqlite3.Connection, call_id: int, outcome: str, now: datetime, from_states: tuple[str, ...]) -> bool:
    """Move a call to 'ended' if it is still in one of from_states. True if it changed."""
    marks = ",".join("?" for _ in from_states)
    cur = conn.execute(
        f"UPDATE calls SET state = 'ended', outcome = ?, ended_at = ? WHERE id = ? AND state IN ({marks})",
        (outcome, _iso(now), call_id, *from_states),
    )
    return cur.rowcount == 1


def expire_ringing(conn: sqlite3.Connection, bus: EventBus, now: datetime) -> list[int]:
    """End calls that rang too long (no_answer) or were answered and then abandoned.

    Publishes call.ended for each after the commit. Returns the ended call ids.
    """
    ringing_cutoff = _iso(now - RING_TIMEOUT)
    active_cutoff = _iso(now - ACTIVE_TIMEOUT)
    ended: list[tuple[int, str]] = []
    rows = conn.execute(
        "SELECT id, state FROM calls WHERE "
        "(state = 'ringing' AND created_at < ?) OR (state = 'active' AND answered_at < ?)",
        (ringing_cutoff, active_cutoff),
    ).fetchall()
    for row in rows:
        outcome = "no_answer" if row["state"] == "ringing" else "abandoned"
        if end_call(conn, row["id"], outcome, now, (row["state"],)):
            ended.append((row["id"], outcome))
    conn.commit()
    for call_id, outcome in ended:
        bus.publish("call.ended", {"call_id": call_id, "outcome": outcome})
    return [call_id for call_id, _ in ended]


def next_event_after(conn: sqlite3.Connection, now: datetime) -> Slot:
    """What the time-travel button jumps to. Phase 1: the next meal slot.

    Phase 3 points this at dose, re-call and call-back rows without changing the
    button or the tick.
    """
    return next_meal_slot(now, _meal_times(get_patient(conn)))


# Strong references so a prefetch task is not garbage-collected while it runs.
_prefetch_tasks: set[asyncio.Task] = set()


def _prefetch_test_call(providers: Providers, ref: ReferenceData, lang: str) -> None:
    """Warm the live TTS cache for the opening line so Answer is instant (best effort)."""
    if not providers.tts.live:
        return

    async def warm() -> None:
        try:
            await providers.tts.audio_url(phrase(ref, lang, "test_call"), lang)
        except Exception:  # a failed warm-up only costs the browser-voice fallback
            log.warning("tts prefetch failed")

    task = asyncio.get_running_loop().create_task(warm())
    _prefetch_tasks.add(task)
    task.add_done_callback(_prefetch_tasks.discard)


async def tick(
    *,
    db_path: Path | str,
    bus: EventBus,
    now: datetime,
    providers: Providers | None = None,
    ref: ReferenceData | None = None,
) -> TickResult:
    conn = connect(db_path)
    try:
        expire_ringing(conn, bus, now)

        patient = get_patient(conn)
        if patient is None:
            return TickResult(False, None, "no_profile")
        if calls_stopped(conn) is not None:  # the patient said no on the setup call: nothing rings (D-05, T-02.1-06)
            return TickResult(False, None, "calls_stopped")
        if not patient["consent_calls"]:
            return TickResult(False, None, "no_consent")

        slot = latest_due_slot(now, _meal_times(patient), SLOT_GRACE)
        if slot is None:
            return TickResult(False, None, "no_due_slot")

        busy = conn.execute("SELECT 1 FROM calls WHERE state IN ('ringing', 'active') LIMIT 1").fetchone()
        if busy:
            return TickResult(False, None, "busy")

        cur = conn.execute(
            "INSERT OR IGNORE INTO calls "
            "(patient_id, kind, slot_label, slot_at, language, state, created_at) "
            "VALUES (1, ?, ?, ?, ?, 'ringing', ?)",
            (TEST_KIND, slot.label, _iso(slot.at), patient["language"], _iso(now)),
        )
        inserted = cur.rowcount == 1
        call_id = cur.lastrowid if inserted else None
        conn.commit()
    finally:
        conn.close()

    if not inserted:
        return TickResult(False, None, "already_called")
    if providers is not None:
        if ref is not None:
            _prefetch_test_call(providers, ref, patient["language"])
        await providers.telephony.place_call(
            call_id=call_id, kind=TEST_KIND, language=patient["language"], slot_label=slot.label
        )
    else:
        bus.publish(
            "call.incoming",
            {"call_id": call_id, "kind": TEST_KIND, "language": patient["language"], "slot_label": slot.label},
        )
    return TickResult(True, call_id, "rang")
