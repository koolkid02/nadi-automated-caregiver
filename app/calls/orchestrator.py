"""The DB-driven tick: decide from the database and the app clock whether to ring.

The 5-second scheduler job and the time-travel button both call tick(). Nothing is
remembered in memory between ticks, so a restart or a time jump cannot lose or
duplicate a call. Guards: UNIQUE(patient_id, kind, slot_at) for the Phase 1 test call, and for dose calls
UNIQUE(group_key) on dose_slots plus the partial UNIQUE(group_id, attempt_no) on calls (plan 03-01, D-06).

Each tick first ends stale calls, then settles dose slots (app/calls/dose_store.py: a call that ended moves its
slot on). Once a confirmed schedule exists, the tick rings dose calls from it (ring groups, one re-call 15 minutes
later); until then it keeps ringing the Phase 1 test call at the meal slots, and the test call is retired for good
once a schedule exists.

Rules (D-12, PROF-03, D-05): no profile -> no call; calls stopped (the patient asked on a dose or test call) -> no call; call
consent off -> no call; a slot is "due" only for SLOT_GRACE after it starts, so a restart never rings an old slot.
Events are published only after the transaction is committed, and no transaction is
ever held across an await.

expire_ringing measures an answered call from its last turn, not from its answer (review WR-03), so a call the patient
is still talking on is not abandoned after 5 minutes.
"""

import asyncio
import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import emergency, profile_settings
from app.alerts import rules as alert_rules
from app.calls import dose, dose_store
from app.calls.bus import EventBus
from app.calls.slots import (
    ACTIVE_TIMEOUT,
    DEFAULT_MEAL_TIMES,
    MEAL_LABELS,
    RING_TIMEOUT,
    SLOT_GRACE,
    Slot,
    latest_due_slot,
    next_meal_slot,
)
from app.db.connection import connect
from app.db.repo import calls_stopped, get_patient
from app.config import Settings
from app.providers.base import Providers
from app.refdata.loader import ReferenceData, get_reference_data, phrase
from app.rx import store

log = logging.getLogger("nadi")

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

    An answered call is abandoned ACTIVE_TIMEOUT after its last turn, not after it was answered (review WR-03), for every
    call kind: a patient still talking never loses the call, a stuck one still frees the line.

    Publishes call.ended for each after the commit. Returns the ended call ids.
    """
    ringing_cutoff = _iso(now - RING_TIMEOUT)
    active_cutoff = _iso(now - ACTIVE_TIMEOUT)
    ended: list[tuple[int, str]] = []
    rows = conn.execute(
        "SELECT id, state, outcome FROM calls WHERE "
        "(state = 'ringing' AND created_at < ?) OR (state = 'active' AND "
        "COALESCE((SELECT MAX(created_at) FROM call_turns WHERE call_id = calls.id), answered_at) < ?)",
        (ringing_cutoff, active_cutoff),
    ).fetchall()
    for row in rows:
        outcome = "no_answer" if row["state"] == "ringing" else "taken" if row["outcome"] == "taken" else "abandoned"  # taken: the patient left a check-in unanswered
        if end_call(conn, row["id"], outcome, now, (row["state"],)):
            ended.append((row["id"], outcome))
    conn.commit()
    for call_id, outcome in ended:
        bus.publish("call.ended", {"call_id": call_id, "outcome": outcome})
    return [call_id for call_id, _ in ended]


def next_event_after(conn: sqlite3.Connection, now: datetime) -> Slot:
    """What the time-travel button jumps to: the next dose event once a schedule exists, else the next meal slot."""
    return dose_store.next_event(conn, now) or next_meal_slot(now, _meal_times(get_patient(conn)))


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
    """The heartbeat: the dose and test calls, then the emergency redirect (ring timeouts, check-back calls).

    The emergency step runs whatever the gates said (no consent, calls stopped, reminders off, quiet hours never hold it
    back), and it runs AFTER the dose step: a medicine call that rings in the same tick keeps the line, and a check-back
    call that finds the phone busy waits for the next tick.
    """
    try:
        return await _tick(db_path=db_path, bus=bus, now=now, providers=providers, ref=ref)
    finally:
        conn = connect(db_path)
        try:
            emergency_events = emergency.run_tick(conn, now)
            conn.commit()
            for event_type, data in emergency_events:
                bus.publish(event_type, data)
        except Exception:
            conn.rollback()
            log.exception("emergency tick failed")
        finally:
            conn.close()


async def _tick(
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
        ref = ref if ref is not None else get_reference_data(Settings().nadi_data_dir)
        settled = dose_store.settle(conn, now, ref)
        conn.commit()
        for event_type, data in settled:
            bus.publish(event_type, data)
        try:  # low-stock and missed-dose-pattern alerts ride the same heartbeat; a failure never stops the tick
            scanned = alert_rules.scan(conn, get_patient(conn), now)
            conn.commit()
            for event_type, data in scanned:
                bus.publish(event_type, data)
        except Exception:
            conn.rollback()
            log.exception("alert scan failed")

        patient = get_patient(conn)
        if patient is None:
            return TickResult(False, None, "no_profile")
        # The patient asked Nadi to stop calling on a dose or test call: nothing rings (D-05, T-02.1-06). After D-P6 the
        # setup call never sets this flag.
        if calls_stopped(conn) is not None:
            return TickResult(False, None, "calls_stopped")
        if not patient["consent_calls"]:
            return TickResult(False, None, "no_consent")
        blocked = profile_settings.call_block_reason(conn, now)  # the family's rules: reminders off, quiet hours
        if blocked is not None:
            return TickResult(False, None, blocked)

        rows = store.active_medicines(conn, 1)
        specs = store.med_specs(rows)
        if specs:
            return await _tick_dose(conn, bus, now, providers, patient, rows, specs)
        return await _tick_test(conn, bus, now, providers, ref, patient)
    finally:
        conn.close()


async def _tick_dose(conn, bus, now, providers, patient, rows, specs) -> TickResult:
    """The dose path: ring the earliest due ring group (plan 03-01). The caller closes conn."""
    item = dose_store.due(conn, now, rows, specs, _meal_times(patient))
    if item is None:
        return TickResult(False, None, "no_due_slot")
    busy = conn.execute("SELECT 1 FROM calls WHERE state IN ('ringing', 'active') LIMIT 1").fetchone()
    if busy:
        return TickResult(False, None, "busy")
    call_id = dose_store.place(conn, item, patient, now)
    if call_id is None:
        conn.rollback()
        return TickResult(False, None, "already_called")
    label = conn.execute("SELECT slot_label FROM calls WHERE id = ?", (call_id,)).fetchone()["slot_label"]
    conn.commit()
    bus.publish("dose.changed", {"call_id": call_id})
    await _ring(bus, providers, call_id, dose.DOSE_KIND, patient["language"], label)
    return TickResult(True, call_id, "rang")


async def _tick_test(conn, bus, now, providers, ref, patient) -> TickResult:
    """The Phase 1 test call at the meal slots, until a confirmed schedule exists."""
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

    if not inserted:
        return TickResult(False, None, "already_called")
    if providers is not None and ref is not None:
        _prefetch_test_call(providers, ref, patient["language"])
    await _ring(bus, providers, call_id, TEST_KIND, patient["language"], slot.label)
    return TickResult(True, call_id, "rang")


async def _ring(bus: EventBus, providers: Providers | None, call_id: int, kind: str, language: str, label: str) -> None:
    """Tell the phone, after the commit: the telephony provider, or the bus when the tick runs without providers."""
    if providers is not None:
        await providers.telephony.place_call(call_id=call_id, kind=kind, language=language, slot_label=label)
    else:
        bus.publish("call.incoming", {"call_id": call_id, "kind": kind, "language": language, "slot_label": label})
