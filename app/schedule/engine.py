"""The dose schedule engine (D-05, D-06, D-07, D-08, D-17). Pure: no I/O, no wall-clock reads.

`now` is always passed in. Ring instants are built with
datetime.combine(day, hhmm, tzinfo=IST), so the output is identical whatever TZ the
container runs in.

A Ring belongs to the meal of `day`, even when its instant spills into the next or
previous calendar day (dinner 23:45 + 30 min rings 00:15 the next day). Rings are
grouped by (day, meal, phase): that triple is the identity later phases key calls by.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from app.calls.slots import parse_hhmm
from app.clock import IST

OFFSET = timedelta(minutes=30)

Phase = Literal["before", "after", "at"]
_PHASE_ORDER = {"before": 0, "after": 1, "at": 2}


@dataclass(frozen=True)
class Ring:
    day: date  # the meal's IST date
    meal: str
    phase: Phase
    at: datetime  # aware, IST


@dataclass(frozen=True)
class MedSpec:
    id: str
    slots: tuple[tuple[str, float], ...]
    food: Literal["AC", "PC"] | None
    start_date: date
    end_date: date | None  # inclusive; None = ongoing


@dataclass(frozen=True)
class RingGroup:
    day: date
    meal: str
    phase: Phase
    at: datetime
    items: tuple[tuple[str, float], ...]


def ring_phase(meal: str, food: str | None) -> Phase:
    """Bedtime ignores food (D-17); AC rings before; PC and no instruction ring after (D-05, D-07)."""
    if meal == "bedtime":
        return "at"
    if food == "AC":
        return "before"
    return "after"


def ring_at(day: date, meal: str, food: str | None, meals: dict[str, str]) -> Ring:
    base = datetime.combine(day, parse_hhmm(meals[meal]), tzinfo=IST)
    phase = ring_phase(meal, food)
    if phase == "before":
        at = base - OFFSET
    elif phase == "after":
        at = base + OFFSET
    else:
        at = base
    return Ring(day, meal, phase, at)


def rings_for(
    meal_names: Iterable[str], food: str | None, day: date, meals: dict[str, str]
) -> tuple[Ring, ...]:
    return tuple(ring_at(day, meal, food, meals) for meal in meal_names)


def today_ist(now: datetime) -> date:
    return now.astimezone(IST).date()


def first_dose_day(
    meal_names: Iterable[str], food: str | None, meals: dict[str, str], now: datetime
) -> date:
    """Meal day of the earliest ring strictly after `now`.

    Yesterday is included because a dinner ring can spill past midnight.
    """
    names = tuple(meal_names)
    today = today_ist(now)
    candidates = [
        ring
        for offset in (-1, 0, 1)
        for ring in rings_for(names, food, today + timedelta(days=offset), meals)
        if ring.at > now
    ]
    if not candidates:
        raise ValueError("no ring after now")
    return min(candidates, key=lambda r: r.at).day


def course_dates(
    meal_names: Iterable[str],
    food: str | None,
    meals: dict[str, str],
    now: datetime,
    duration: int | str,
) -> tuple[date, date | None]:
    """(start, end): start is the medicine's own next ring, day 1 counts, end is inclusive.

    duration is an int 1..365 or "ongoing" (end None, D-08, SCHED-04).
    """
    start = first_dose_day(meal_names, food, meals, now)
    if duration == "ongoing":
        return start, None
    if isinstance(duration, bool) or not isinstance(duration, int) or not 1 <= duration <= 365:
        raise ValueError(f"duration must be 1..365 or 'ongoing', got {duration!r}")
    return start, start + timedelta(days=duration - 1)


def rings_between(
    specs: Iterable[MedSpec], meals: dict[str, str], start: datetime, end: datetime
) -> list[tuple[Ring, str, float]]:
    """Every (ring, medicine id, count) with start <= ring.at < end inside the medicine's date range.

    The date range is compared against the meal day, not the ring instant.
    """
    specs = tuple(specs)
    first_day = start.astimezone(IST).date() - timedelta(days=1)
    last_day = end.astimezone(IST).date() + timedelta(days=1)
    entries: list[tuple[tuple[datetime, int, int], Ring, str, float]] = []
    day = first_day
    while day <= last_day:
        for index, spec in enumerate(specs):
            if day < spec.start_date or (spec.end_date is not None and day > spec.end_date):
                continue
            for meal, count in spec.slots:
                ring = ring_at(day, meal, spec.food, meals)
                if start <= ring.at < end:
                    entries.append(((ring.at, _PHASE_ORDER[ring.phase], index), ring, spec.id, count))
        day += timedelta(days=1)
    entries.sort(key=lambda e: e[0])
    return [(ring, med_id, count) for _, ring, med_id, count in entries]


def group_rings(entries: Iterable[tuple[Ring, str, float]]) -> list[RingGroup]:
    grouped: dict[tuple[date, str, str], list] = {}
    for ring, med_id, count in entries:
        slot = grouped.setdefault((ring.day, ring.meal, ring.phase), [ring, []])
        slot[1].append((med_id, count))
    groups = [
        RingGroup(ring.day, ring.meal, ring.phase, ring.at, tuple(items))
        for ring, items in grouped.values()
    ]
    groups.sort(key=lambda g: (g.at, _PHASE_ORDER[g.phase]))
    return groups


def upcoming(
    specs: Iterable[MedSpec],
    meals: dict[str, str],
    now: datetime,
    *,
    limit: int = 8,
    horizon: timedelta = timedelta(days=3),
) -> list[RingGroup]:
    entries = [e for e in rings_between(specs, meals, now, now + horizon) if e[0].at > now]
    return group_rings(entries)[:limit]
