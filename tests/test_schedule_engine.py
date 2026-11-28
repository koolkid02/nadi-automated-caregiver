"""Schedule engine tests: the hand-written expectation table (written from D-05..D-08, D-17).

The engine is pure: `now` is always passed in, nothing reads the wall clock.
"""

from datetime import date, datetime, timedelta
from pathlib import Path

from app.calls.slots import DEFAULT_MEAL_TIMES, parse_hhmm
from app.clock import IST
from app.refdata.loader import get_reference_data
from app.schedule.engine import MedSpec, course_dates, rings_for, upcoming
from app.schedule.patterns import parse_pattern, resolve_slots

MEALS = dict(DEFAULT_MEAL_TIMES)
SHORTHAND = get_reference_data(Path(__file__).resolve().parent.parent / "data").shorthand


def ist(day, h, m):
    return datetime(2026, 11, day, h, m, tzinfo=IST)


# ---- Task 1: the tracer ------------------------------------------------------


def test_parse_hhmm_is_public_and_the_private_alias_still_works():
    from app.calls import slots

    assert parse_hhmm("08:05").hour == 8 and parse_hhmm("08:05").minute == 5
    assert slots._parse_hhmm is slots.parse_hhmm


def test_positional_pattern_parses_to_meal_slots():
    parsed = parse_pattern("1-0-1", SHORTHAND)
    assert parsed.status == "ok"
    assert parsed.code == "1-0-1"
    assert parsed.slots == (("breakfast", 1.0), ("dinner", 1.0))


def test_letter_pattern_needs_a_dose_count():
    parsed = parse_pattern("BD", SHORTHAND)
    assert parsed.status == "ok"
    assert parsed.code == "BD"
    assert parsed.slots == (("breakfast", None), ("dinner", None))
    assert resolve_slots(parsed, 1.0) == (("breakfast", 1.0), ("dinner", 1.0))


def test_after_food_rings_are_meal_plus_thirty_minutes():
    rings = rings_for(("breakfast", "dinner"), "PC", date(2026, 11, 28), MEALS)
    assert [r.at for r in rings] == [ist(28, 8, 30), ist(28, 21, 0)]
    assert [r.phase for r in rings] == ["after", "after"]


def test_course_dates_for_confirmation_on_saturday_afternoon():
    now = ist(28, 15, 0)
    start, end = course_dates(("breakfast", "dinner"), "PC", MEALS, now, 5)
    assert start == date(2026, 11, 28)
    assert end == date(2026, 12, 2)


def test_upcoming_gives_the_next_three_groups_in_order():
    now = ist(28, 15, 0)
    meals = ("breakfast", "dinner")
    start, end = course_dates(meals, "PC", MEALS, now, 5)
    spec = MedSpec(
        id="dolo",
        slots=(("breakfast", 1.0), ("dinner", 1.0)),
        food="PC",
        start_date=start,
        end_date=end,
    )
    groups = upcoming([spec], MEALS, now, limit=3)
    assert [(g.meal, g.phase, g.at) for g in groups] == [
        ("dinner", "after", ist(28, 21, 0)),
        ("breakfast", "after", ist(29, 8, 30)),
        ("dinner", "after", ist(29, 21, 0)),
    ]
    assert groups[0].items == (("dolo", 1.0),)
    assert timedelta(0) < groups[0].at - now
