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


# ---- Task 2: the whole expectation table, under four system timezones ---------

import os
import time
from datetime import timezone

import pytest

from app.schedule.engine import group_rings, rings_between

TIMEZONES = ["UTC", "Asia/Kolkata", "Pacific/Kiritimati", "America/Los_Angeles"]
DAY = date(2026, 11, 28)  # Saturday


@pytest.fixture(autouse=True, params=TIMEZONES)
def system_tz(request):
    """Run every test in this module under a different system timezone (SCHED-06)."""
    original = os.environ.get("TZ")
    os.environ["TZ"] = request.param
    time.tzset()
    yield request.param
    if original is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = original
    time.tzset()


def test_the_fixture_really_switches_the_system_timezone(system_tz):
    # Naive local time to aware: the offset is the system zone's, so this fails if tzset is a no-op.
    offset = datetime(2026, 11, 28, 12, 0).astimezone().utcoffset()
    expected = {
        "UTC": timedelta(0),
        "Asia/Kolkata": timedelta(hours=5, minutes=30),
        "Pacific/Kiritimati": timedelta(hours=14),
        "America/Los_Angeles": timedelta(hours=-8),
    }[system_tz]
    assert offset == expected


def build(pattern, dose_count=None):
    parsed = parse_pattern(pattern, SHORTHAND)
    assert parsed.status == "ok", pattern
    return resolve_slots(parsed, dose_count)


def case(cid, pattern, food, expected, *, meals=None, dose_count=1.0):
    return pytest.param(pattern, food, dose_count, meals, expected, id=cid)


# expected: list of (IST "HH:MM", calendar-day offset against the meal day)
RING_ROWS = [
    case("r01-1-0-0-AC", "1-0-0", "AC", [("07:30", 0)]),
    case("r02-1-0-0-PC", "1-0-0", "PC", [("08:30", 0)]),
    case("r03-1-0-0-none", "1-0-0", None, [("08:30", 0)]),
    case("r04-0-1-0-AC", "0-1-0", "AC", [("13:00", 0)]),
    case("r04-0-1-0-PC", "0-1-0", "PC", [("14:00", 0)]),
    case("r05-0-0-1-AC", "0-0-1", "AC", [("20:00", 0)]),
    case("r05-0-0-1-PC", "0-0-1", "PC", [("21:00", 0)]),
    case("r06-1-0-1-PC", "1-0-1", "PC", [("08:30", 0), ("21:00", 0)]),
    case("r07-1-0-1-AC", "1-0-1", "AC", [("07:30", 0), ("20:00", 0)]),
    case("r08-1-1-1-AC", "1-1-1", "AC", [("07:30", 0), ("13:00", 0), ("20:00", 0)]),
    case("r09-1-1-1-PC", "1-1-1", "PC", [("08:30", 0), ("14:00", 0), ("21:00", 0)]),
    case("r10-OD-PC", "OD", "PC", [("08:30", 0)]),
    case("r10-BD-PC", "BD", "PC", [("08:30", 0), ("21:00", 0)]),
    case("r10-TDS-PC", "TDS", "PC", [("08:30", 0), ("14:00", 0), ("21:00", 0)]),
    case("r11-QID-PC", "QID", "PC", [("08:30", 0), ("14:00", 0), ("21:00", 0), ("22:00", 0)]),
    case("r12-HS-AC", "HS", "AC", [("22:00", 0)]),
    case("r12-HS-PC", "HS", "PC", [("22:00", 0)]),
    case("r12-HS-none", "HS", None, [("22:00", 0)]),
    case("r13-BD-none", "BD", None, [("08:30", 0), ("21:00", 0)]),
    case("r14-breakfast-0715-AC", "1-0-0", "AC", [("06:45", 0)], meals={"breakfast": "07:15"}),
    case(
        "r15-dinner-2345-BD-PC",
        "BD",
        "PC",
        [("08:30", 0), ("00:15", 1)],
        meals={"dinner": "23:45", "bedtime": "23:59"},
    ),
    case("r16-breakfast-0010-OD-AC", "OD", "AC", [("23:40", -1)], meals={"breakfast": "00:10"}),
    case("r17-half-hour-lunch-PC", "0-1-0", "PC", [("14:00", 0)]),
]


@pytest.mark.parametrize("pattern,food,dose_count,meals,expected", RING_ROWS)
def test_ring_rows(pattern, food, dose_count, meals, expected):
    all_meals = {**MEALS, **(meals or {})}
    slots = build(pattern, dose_count)
    rings = rings_for([meal for meal, _ in slots], food, DAY, all_meals)
    got = [(r.at.strftime("%H:%M"), (r.at.date() - r.day).days) for r in rings]
    assert got == expected
    assert all(r.day == DAY for r in rings)  # a spilled ring still belongs to the meal's day
    assert all(r.at.tzinfo is IST for r in rings)


def _spec(med_id, pattern, food, *, start=DAY, end=None, dose_count=1.0):
    return MedSpec(med_id, build(pattern, dose_count), food, start, end)


def _group_view(groups):
    return [(g.meal, g.phase, g.at.strftime("%H:%M"), g.items) for g in groups]


def test_row18_one_meal_has_a_before_group_and_an_after_group():
    specs = [
        _spec("Pan-D", "1-0-0", "AC"),
        _spec("Dolo", "1-0-1", "PC"),
        _spec("Telma", "OD", None),
    ]
    entries = rings_between(specs, MEALS, ist(28, 0, 0), ist(29, 0, 0))
    assert _group_view(group_rings(entries)) == [
        ("breakfast", "before", "07:30", (("Pan-D", 1.0),)),
        ("breakfast", "after", "08:30", (("Dolo", 1.0), ("Telma", 1.0))),
        ("dinner", "after", "21:00", (("Dolo", 1.0),)),
    ]


def test_row19_two_after_food_medicines_share_one_lunch_group():
    specs = [_spec("A", "0-1-0", "PC"), _spec("B", "0-1-0", "PC")]
    entries = rings_between(specs, MEALS, ist(28, 0, 0), ist(29, 0, 0))
    assert _group_view(group_rings(entries)) == [
        ("lunch", "after", "14:00", (("A", 1.0), ("B", 1.0))),
    ]


def test_every_ring_of_every_medicine_lands_in_exactly_one_group():
    specs = [
        _spec("Pan-D", "1-0-0", "AC", end=date(2026, 12, 2)),
        _spec("Dolo", "1-0-1", "PC"),
        _spec("Telma", "OD", None),
        _spec("Night", "HS", "AC"),
        _spec("Four", "QID", "PC"),
    ]
    entries = rings_between(specs, MEALS, ist(28, 0, 0), ist(1, 0, 0).replace(month=12))
    groups = group_rings(entries)
    keys = [(g.day, g.meal, g.phase) for g in groups]
    assert len(keys) == len(set(keys))
    from_entries = sorted((r.day, r.meal, r.phase, med, n) for r, med, n in entries)
    from_groups = sorted((g.day, g.meal, g.phase, med, n) for g in groups for med, n in g.items)
    assert from_entries == from_groups
    assert [g.at for g in groups] == sorted(g.at for g in groups)


def _course(pattern, food, now, duration, *, dose_count=1.0):
    slots = build(pattern, dose_count)
    start, end = course_dates([m for m, _ in slots], food, MEALS, now, duration)
    return slots, start, end


def test_row20_nine_rings_from_28_nov_to_2_dec():
    now = ist(28, 15, 0)
    slots, start, end = _course("BD", "PC", now, 5)
    assert (start, end) == (date(2026, 11, 28), date(2026, 12, 2))
    spec = MedSpec("m", slots, "PC", start, end)
    entries = rings_between([spec], MEALS, now, now + timedelta(days=30))
    assert len(entries) == 9  # day 1 starts at tonight's dinner (D-08)
    assert entries[0][0].at == ist(28, 21, 0)
    assert entries[-1][0].at == datetime(2026, 12, 2, 21, 0, tzinfo=IST)


def test_row21_confirmed_after_breakfast_starts_tomorrow():
    now = ist(28, 22, 30)
    slots, start, end = _course("OD", "PC", now, 3)
    assert (start, end) == (date(2026, 11, 29), date(2026, 12, 1))
    spec = MedSpec("m", slots, "PC", start, end)
    assert upcoming([spec], MEALS, now, limit=1)[0].at == ist(29, 8, 30)


def test_row22_an_already_passed_before_food_ring_starts_tomorrow():
    now = ist(28, 8, 10)
    slots, start, end = _course("1-0-0", "AC", now, 14)
    assert (start, end) == (date(2026, 11, 29), date(2026, 12, 12))
    spec = MedSpec("m", slots, "AC", start, end)
    assert upcoming([spec], MEALS, now, limit=1)[0].at == ist(29, 7, 30)


def test_row23_ongoing_has_no_end_date_and_keeps_ringing():
    now = ist(28, 15, 0)
    slots, start, end = _course("OD", "PC", now, "ongoing")
    assert end is None
    spec = MedSpec("m", slots, "PC", start, end)
    later = now + timedelta(days=100)
    assert rings_between([spec], MEALS, later, later + timedelta(days=1))


def test_row24_one_day_course_ends_the_day_it_starts():
    now = ist(28, 15, 0)
    slots, start, end = _course("BD", "PC", now, 1)
    assert start == end == DAY
    spec = MedSpec("m", slots, "PC", start, end)
    assert rings_between([spec], MEALS, ist(29, 0, 0), ist(30, 0, 0)) == []
    assert [g.at for g in upcoming([spec], MEALS, now)] == [ist(28, 21, 0)]


def test_row25_today_is_the_ist_date_not_the_utc_date():
    now = datetime(2026, 11, 28, 18, 45, tzinfo=timezone.utc)  # 00:15 IST on Sun 29 Nov
    slots, start, end = _course("OD", "PC", now, 2)
    assert (start, end) == (date(2026, 11, 29), date(2026, 11, 30))
    spec = MedSpec("m", slots, "PC", start, end)
    assert upcoming([spec], MEALS, now, limit=1)[0].at == ist(29, 8, 30)


def test_a_dinner_ring_that_spills_past_midnight_can_be_the_first_dose():
    # 00:10 IST on 28 Nov: yesterday's dinner (23:45) rings at 00:15 today, so day 1 is the 27th.
    meals = {**MEALS, "dinner": "23:45", "bedtime": "23:59"}
    now = ist(28, 0, 10)
    start, _ = course_dates(("breakfast", "dinner"), "PC", meals, now, 3)
    assert start == date(2026, 11, 27)


def test_course_dates_rejects_nonsense_durations():
    for bad in (0, -1, 366, "5", None, True):
        with pytest.raises(ValueError):
            course_dates(("breakfast",), "PC", MEALS, ist(28, 15, 0), bad)


def test_resolve_slots_never_defaults_a_missing_dose_count():
    with pytest.raises(ValueError):
        resolve_slots(parse_pattern("BD", SHORTHAND), None)


def test_positional_counts_win_over_dose_count():
    assert resolve_slots(parse_pattern("2-0-1", SHORTHAND), 1.0) == (("breakfast", 2.0), ("dinner", 1.0))


# ---- Task 3: rows 26-30, SOS and unsupported never ring -------------------------


def test_row26_sos_gives_no_rings_and_no_duration_question():
    for text in ("SOS", "as needed"):
        parsed = parse_pattern(text, SHORTHAND)
        assert parsed.status == "sos"
        slots = resolve_slots(parsed, None)
        assert slots == ()
        spec = MedSpec("sos", slots, None, DAY, None)
        assert rings_between([spec], MEALS, ist(28, 0, 0), ist(28, 0, 0) + timedelta(days=30)) == []
        assert upcoming([spec], MEALS, ist(28, 15, 0)) == []


@pytest.mark.parametrize("text", ["once weekly", "alternate days", "1-0-1 x 3d then 0-0-1"])
def test_row27_weekly_alternate_and_taper_are_never_daily(text):
    parsed = parse_pattern(text, SHORTHAND)
    assert parsed.status == "unsupported"
    assert parsed.reason in ("weekly", "alternate_days", "taper")
    with pytest.raises(ValueError):
        resolve_slots(parsed, 1.0)


@pytest.mark.parametrize(
    "form,ingredients,brand,reason",
    [
        ("syrup", (), "X", "syrup"),
        ("drops", (), "X", "drops"),
        ("injection", (), "X", "injection"),
        ("tablet", ("insulin glargine",), "Lantus", "insulin"),
    ],
)
def test_row28_unsupported_forms_and_insulin_are_named(form, ingredients, brand, reason):
    from app.schedule.patterns import unsupported_reason

    got = unsupported_reason(form=form, pattern="1-0-1", brand=brand, ingredients=ingredients, shorthand=SHORTHAND)
    assert got == reason


def test_row29_a_missing_pattern_is_a_question_not_unsupported():
    assert parse_pattern(None, SHORTHAND).status == "missing"


def test_row30_an_ocr_letter_is_unreadable_and_correctable_not_daily():
    from app.schedule.patterns import CORRECTABLE_REASONS

    parsed = parse_pattern("1-0-l", SHORTHAND)
    assert (parsed.status, parsed.reason) == ("unsupported", "pattern_unreadable")
    assert parsed.reason in CORRECTABLE_REASONS
    assert parsed.slots == ()
