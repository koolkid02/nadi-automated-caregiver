import asyncio
import sqlite3
from datetime import datetime, timedelta

import pytest

from app.calls.bus import EventBus
from app.calls.orchestrator import ACTIVE_TIMEOUT, RING_TIMEOUT, SLOT_GRACE, end_call, tick
from app.clock import IST
from app.db.connection import connect, init_db
from app.db.repo import upsert_patient

LUNCH = datetime(2026, 11, 28, 13, 30, 0, tzinfo=IST)


def _patient(consent_calls=True, language="en"):
    return {
        "name": "Kamla Devi",
        "phone": "+919876543210",
        "language": language,
        "caregiver_name": "Asha Rao",
        "caregiver_phone": "+919123456780",
        "breakfast": "08:00",
        "lunch": "13:30",
        "dinner": "20:30",
        "bedtime": "22:00",
        "consent_calls": consent_calls,
        "consent_caregiver_view": False,
        "consent_text_version": "test",
    }


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "tick.sqlite3"
    init_db(path)
    return path


@pytest.fixture
def bus():
    return EventBus()


def save_patient(db_path, **kw):
    conn = connect(db_path)
    try:
        upsert_patient(conn, _patient(**kw), "2026-11-28T00:00:00+00:00")
    finally:
        conn.close()


def run_tick(db_path, bus, now):
    return asyncio.run(tick(db_path=db_path, bus=bus, now=now))


def rows(db_path, sql="SELECT * FROM calls ORDER BY id"):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def drain(queue):
    events = []
    while not queue.empty():
        events.append(queue.get_nowait())
    return events


def test_no_profile_never_rings(db_path, bus):
    result = run_tick(db_path, bus, LUNCH + timedelta(seconds=1))
    assert (result.rang, result.reason, result.call_id) == (False, "no_profile", None)
    assert rows(db_path) == []


def test_call_consent_off_never_rings(db_path, bus):
    save_patient(db_path, consent_calls=False)
    result = run_tick(db_path, bus, LUNCH + timedelta(seconds=1))
    assert (result.rang, result.reason) == (False, "no_consent")
    assert rows(db_path) == []


def test_ticks_inside_one_slot_create_exactly_one_call(db_path, bus):
    save_patient(db_path)
    first = run_tick(db_path, bus, LUNCH + timedelta(seconds=1))
    assert (first.rang, first.reason) == (True, "rang")
    # While it rings, later ticks see a busy phone.
    assert run_tick(db_path, bus, LUNCH + timedelta(seconds=6)).reason == "busy"
    conn = connect(db_path)
    try:
        end_call(conn, first.call_id, "replied", LUNCH + timedelta(seconds=10), ("ringing",))
        conn.commit()
    finally:
        conn.close()
    # After it ends, the unique slot index still blocks a second call for the same slot.
    for seconds in (15, 20, 120):
        again = run_tick(db_path, bus, LUNCH + timedelta(seconds=seconds))
        assert (again.rang, again.reason) == (False, "already_called")
    assert len(rows(db_path)) == 1


def test_unique_index_blocks_a_duplicate_slot_row(db_path, bus):
    save_patient(db_path)
    run_tick(db_path, bus, LUNCH + timedelta(seconds=1))
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.execute(
            "INSERT OR IGNORE INTO calls (patient_id, kind, slot_label, slot_at, language, state, created_at) "
            "SELECT patient_id, kind, slot_label, slot_at, language, 'ringing', created_at FROM calls"
        )
        assert cur.rowcount == 0
    finally:
        conn.close()


def test_a_slot_older_than_the_grace_is_never_rung(db_path, bus):
    # A restart 15 minutes after lunch must not ring lunch.
    save_patient(db_path)
    result = run_tick(db_path, bus, LUNCH + timedelta(minutes=15))
    assert (result.rang, result.reason) == (False, "no_due_slot")
    assert rows(db_path) == []


def test_grace_edge_is_ten_minutes(db_path, bus):
    assert SLOT_GRACE == timedelta(minutes=10)
    save_patient(db_path)
    assert run_tick(db_path, bus, LUNCH + timedelta(minutes=10, seconds=1)).reason == "no_due_slot"
    assert run_tick(db_path, bus, LUNCH + timedelta(minutes=10)).rang is True


def test_a_ringing_call_ends_as_no_answer_after_the_ring_timeout(db_path, bus):
    assert RING_TIMEOUT == timedelta(seconds=30)
    save_patient(db_path)
    queue = bus.subscribe()
    first = run_tick(db_path, bus, LUNCH + timedelta(seconds=1))
    drain(queue)

    later = run_tick(db_path, bus, LUNCH + timedelta(seconds=1 + 31))
    call = rows(db_path)[0]
    assert (call["state"], call["outcome"]) == ("ended", "no_answer")
    assert call["ended_at"] is not None
    assert later.reason == "already_called"  # the slot was used; no second ring
    ended = [e for e in drain(queue) if e["type"] == "call.ended"]
    assert ended and ended[0]["data"] == {"call_id": first.call_id, "outcome": "no_answer"}


def test_a_ring_just_under_the_timeout_is_still_ringing(db_path, bus):
    save_patient(db_path)
    run_tick(db_path, bus, LUNCH + timedelta(seconds=1))
    run_tick(db_path, bus, LUNCH + timedelta(seconds=1 + 29))
    assert rows(db_path)[0]["state"] == "ringing"


def test_an_answered_but_abandoned_call_does_not_block_the_next_slot(db_path, bus):
    save_patient(db_path)
    first = run_tick(db_path, bus, LUNCH + timedelta(seconds=1))
    conn = connect(db_path)
    try:
        conn.execute(
            "UPDATE calls SET state = 'active', answered_at = ? WHERE id = ?",
            ((LUNCH + timedelta(seconds=5)).isoformat(timespec="microseconds"), first.call_id),
        )
        conn.commit()
    finally:
        conn.close()
    dinner = datetime(2026, 11, 28, 20, 30, 1, tzinfo=IST)
    assert dinner - LUNCH > ACTIVE_TIMEOUT
    result = run_tick(db_path, bus, dinner)
    assert result.rang is True
    first_row = rows(db_path)[0]
    assert (first_row["state"], first_row["outcome"]) == ("ended", "abandoned")


def test_call_incoming_is_published_after_the_row_is_committed(db_path, bus):
    save_patient(db_path, language="hi")
    queue = bus.subscribe()
    result = run_tick(db_path, bus, LUNCH + timedelta(seconds=1))
    events = drain(queue)
    assert [e["type"] for e in events] == ["call.incoming"]
    assert events[0]["data"] == {
        "call_id": result.call_id,
        "kind": "test",
        "language": "hi",
        "slot_label": "lunch",
    }
    # The committed row is visible from a separate connection.
    assert rows(db_path)[0]["id"] == result.call_id


def test_nothing_is_published_when_nothing_rings(db_path, bus):
    queue = bus.subscribe()
    run_tick(db_path, bus, LUNCH + timedelta(seconds=1))  # no profile
    save_patient(db_path, consent_calls=False)
    run_tick(db_path, bus, LUNCH + timedelta(seconds=1))
    assert drain(queue) == []


def test_bus_drops_the_oldest_event_when_a_queue_is_full():
    bus = EventBus()
    queue = bus.subscribe()
    for i in range(bus.QUEUE_SIZE + 5):
        bus.publish("clock.changed", {"n": i})
    events = drain(queue)
    assert len(events) == bus.QUEUE_SIZE
    assert events[0]["data"]["n"] == 5 and events[-1]["data"]["n"] == bus.QUEUE_SIZE + 4
    assert [e["id"] for e in events] == sorted(e["id"] for e in events)


def test_unsubscribed_queues_stop_receiving():
    bus = EventBus()
    queue = bus.subscribe()
    bus.unsubscribe(queue)
    bus.publish("calls.reset", {})
    assert queue.empty()
