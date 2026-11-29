"""Meal-slot math in IST. Pure functions, no I/O, no wall clock.

Slots are built with datetime.combine(day, time(h, m), tzinfo=IST), never with
arithmetic on bare times, so the instants are identical whatever TZ the container
runs in.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from app.clock import IST

# Call timing shared by the tick (app/calls/orchestrator.py, which re-exports these names) and the dose store.
RING_TIMEOUT = timedelta(seconds=30)  # a ring nobody answers ends as no_answer
SLOT_GRACE = timedelta(minutes=10)  # a slot is due only this long after it starts, so a restart never rings an old one
# A call that was answered but never replied to must not block the next slot forever.
ACTIVE_TIMEOUT = timedelta(minutes=5)

MEAL_LABELS = ("breakfast", "lunch", "dinner", "bedtime")

# Same defaults as the patient profile form.
DEFAULT_MEAL_TIMES = {
    "breakfast": "08:00",
    "lunch": "13:30",
    "dinner": "20:30",
    "bedtime": "22:00",
}


@dataclass(frozen=True)
class Slot:
    label: str
    at: datetime  # aware, IST


def parse_hhmm(value: str) -> time:
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))


_parse_hhmm = parse_hhmm  # kept so existing callers and tests are untouched


def meal_slots_on(day: date, meal_times: dict[str, str]) -> list[Slot]:
    return [
        Slot(label, datetime.combine(day, parse_hhmm(meal_times[label]), tzinfo=IST))
        for label in MEAL_LABELS
    ]


def next_meal_slot(now: datetime, meal_times: dict[str, str]) -> Slot:
    """First slot strictly after `now`, looking at today then tomorrow (IST)."""
    today = now.astimezone(IST).date()
    for day in (today, today + timedelta(days=1)):
        for slot in meal_slots_on(day, meal_times):
            if slot.at > now:
                return slot
    raise AssertionError("unreachable: tomorrow always has a slot after now")


def latest_due_slot(now: datetime, meal_times: dict[str, str], grace: timedelta) -> Slot | None:
    """Most recent slot at or before `now` and no older than `grace`, else None.

    Looks at yesterday and today so a slot just before midnight is still found after it.
    """
    today = now.astimezone(IST).date()
    due: list[Slot] = []
    for day in (today - timedelta(days=1), today):
        for slot in meal_slots_on(day, meal_times):
            if slot.at <= now and now - slot.at <= grace:
                due.append(slot)
    return max(due, key=lambda s: s.at) if due else None
