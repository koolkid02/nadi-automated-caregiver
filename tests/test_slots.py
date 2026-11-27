import os
import time
from datetime import datetime, timedelta, timezone

from app.calls.slots import DEFAULT_MEAL_TIMES, latest_due_slot, meal_slots_on, next_meal_slot
from app.clock import IST

GRACE = timedelta(minutes=10)


def ist(h, m, s=0, day=28):
    return datetime(2026, 11, day, h, m, s, tzinfo=IST)


def test_exactly_at_a_slot_returns_the_next_one():
    slot = next_meal_slot(ist(13, 30, 0), DEFAULT_MEAL_TIMES)
    assert (slot.label, slot.at) == ("dinner", ist(20, 30))


def test_after_bedtime_returns_tomorrows_breakfast():
    slot = next_meal_slot(ist(22, 0, 1), DEFAULT_MEAL_TIMES)
    assert (slot.label, slot.at) == ("breakfast", ist(8, 0, day=29))


def test_before_breakfast_returns_todays_breakfast():
    slot = next_meal_slot(ist(7, 59), DEFAULT_MEAL_TIMES)
    assert (slot.label, slot.at) == ("breakfast", ist(8, 0))


def test_custom_meal_times_are_honoured():
    times = {"breakfast": "07:15", "lunch": "12:00", "dinner": "19:45", "bedtime": "23:10"}
    assert next_meal_slot(ist(7, 0), times).at == ist(7, 15)
    assert next_meal_slot(ist(12, 0, 1), times).at == ist(19, 45)
    assert next_meal_slot(ist(21, 0), times).label == "bedtime"


def test_slot_instants_are_the_same_when_the_process_tz_is_utc():
    now = datetime(2026, 11, 28, 13, 29, 30, tzinfo=IST)
    expected = next_meal_slot(now, DEFAULT_MEAL_TIMES)
    original = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    try:
        under_utc = next_meal_slot(now, DEFAULT_MEAL_TIMES)
        due = latest_due_slot(ist(13, 35), DEFAULT_MEAL_TIMES, GRACE)
    finally:
        if original is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = original
        time.tzset()
    assert under_utc.at == expected.at
    assert under_utc.at.astimezone(timezone.utc) == datetime(2026, 11, 28, 8, 0, tzinfo=timezone.utc)
    assert due is not None and due.label == "lunch"


def test_meal_slots_on_builds_aware_ist_datetimes():
    slots = meal_slots_on(ist(0, 0).date(), DEFAULT_MEAL_TIMES)
    assert [s.label for s in slots] == ["breakfast", "lunch", "dinner", "bedtime"]
    assert all(s.at.utcoffset() == timedelta(hours=5, minutes=30) for s in slots)


def test_latest_due_slot_within_grace():
    due = latest_due_slot(ist(13, 35), DEFAULT_MEAL_TIMES, GRACE)
    assert due is not None and (due.label, due.at) == ("lunch", ist(13, 30))


def test_latest_due_slot_boundaries():
    assert latest_due_slot(ist(13, 40, 0), DEFAULT_MEAL_TIMES, GRACE) is not None  # exactly grace
    assert latest_due_slot(ist(13, 40, 1), DEFAULT_MEAL_TIMES, GRACE) is None
    assert latest_due_slot(ist(13, 41), DEFAULT_MEAL_TIMES, GRACE) is None
    assert latest_due_slot(ist(13, 29, 59), DEFAULT_MEAL_TIMES, GRACE) is None  # not yet due


def test_latest_due_slot_crosses_midnight():
    times = {**DEFAULT_MEAL_TIMES, "bedtime": "23:58"}
    due = latest_due_slot(ist(0, 5, day=29), times, GRACE)
    assert due is not None and (due.label, due.at) == ("bedtime", ist(23, 58))
