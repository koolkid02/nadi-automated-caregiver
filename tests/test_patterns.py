"""Parse tables for prescription shorthand (SCHED-01, SCHED-03, SCHED-05). Pure, no clock."""

from pathlib import Path

import pytest

from app.refdata.loader import get_reference_data
from app.schedule.patterns import (
    CORRECTABLE_REASONS,
    DOSE_COUNTS,
    UNSUPPORTED_REASONS,
    parse_dose_count,
    parse_duration,
    parse_food,
    parse_pattern,
    normalise_form,
    resolve_slots,
    unsupported_reason,
)

SH = get_reference_data(Path(__file__).resolve().parent.parent / "data").shorthand


@pytest.mark.parametrize("text", ["SOS", "s.o.s.", "as needed", "PRN", "prn", "if needed", "As Required"])
def test_sos_is_recognised_and_has_no_slots(text):
    parsed = parse_pattern(text, SH)
    assert parsed.status == "sos"
    assert parsed.slots == ()
    assert resolve_slots(parsed, None) == ()


@pytest.mark.parametrize(
    "text,reason",
    [
        ("once weekly", "weekly"),
        ("Once a week", "weekly"),
        ("alternate days", "alternate_days"),
        ("every other day", "alternate_days"),
        ("1-0-1 x 3d then 0-0-1", "taper"),
        ("tapering", "taper"),
        ("stat", "stat"),
        ("every 6 hours", "hourly"),
        ("q8h", "hourly"),
    ],
)
def test_clinical_patterns_are_named_and_never_scheduled(text, reason):
    parsed = parse_pattern(text, SH)
    assert parsed.status == "unsupported"
    assert parsed.reason == reason
    assert parsed.slots == ()
    assert reason not in CORRECTABLE_REASONS
    with pytest.raises(ValueError):
        resolve_slots(parsed, 1.0)


@pytest.mark.parametrize("text", [None, "", "   "])
def test_a_missing_pattern_is_a_question_not_unsupported(text):
    parsed = parse_pattern(text, SH)
    assert parsed.status == "missing"
    assert parsed.reason is None
    with pytest.raises(ValueError):
        resolve_slots(parsed, 1.0)


@pytest.mark.parametrize("text", ["1-0-l", "0-0-0", "1-0", "x-y-z", "4-0-1", "banana", "1-0-1-0-1"])
def test_unreadable_text_is_correctable_and_never_daily(text):
    parsed = parse_pattern(text, SH)
    assert parsed.status == "unsupported"
    assert parsed.reason == "pattern_unreadable"
    assert "pattern_unreadable" in CORRECTABLE_REASONS
    assert parsed.slots == ()


def test_four_positions_add_bedtime():
    parsed = parse_pattern("1-1-1-1", SH)
    assert parsed.status == "ok"
    assert [m for m, _ in parsed.slots] == ["breakfast", "lunch", "dinner", "bedtime"]


@pytest.mark.parametrize("text", ["½-0-½", "0.5-0-0.5", "0.5 - 0 - 0.5"])
def test_half_tablets_per_slot(text):
    parsed = parse_pattern(text, SH)
    assert parsed.status == "ok"
    assert resolve_slots(parsed, None) == (("breakfast", 0.5), ("dinner", 0.5))


def test_separators_and_aliases():
    for text in ("1–0–1", "1/0/1", "1 0 1"):
        assert parse_pattern(text, SH).slots == (("breakfast", 1.0), ("dinner", 1.0)), text
    for text in ("morning and night", "Morning And Night"):
        assert parse_pattern(text, SH).code == "BD", text
    for text in ("o.d.", "OD", "once daily"):
        assert parse_pattern(text, SH).code == "OD", text
    for text in ("t.i.d.", "TID", "tid", "tds"):
        assert parse_pattern(text, SH).code == "TDS", text
    assert parse_pattern("qds", SH).code == "QID"
    assert parse_pattern("h.s.", SH).code == "HS"


def test_the_prohibition_nothing_unparseable_becomes_a_daily_schedule():
    texts = ["once weekly", "alternate days", "1-0-1 x 3d then 0-0-1", "1-0-l", "tapering dose", "stat", "every 8 hours"]
    for text in texts:
        parsed = parse_pattern(text, SH)
        assert parsed.status == "unsupported", text
        assert parsed.slots == (), text


@pytest.mark.parametrize(
    "form,pattern,brand,ingredients,expected",
    [
        ("Syrup", "1-0-1", "Benadryl", (), "syrup"),
        ("eye drops", "BD", "Refresh", (), "drops"),
        ("Inj.", "OD", "Neurobion", (), "injection"),
        ("Tablet", "OD", "Lantus", ("insulin glargine",), "insulin"),
        ("Tablet", "OD", "Human Insulin 30/70", (), "insulin"),
        ("cream", "BD", "Soframycin", (), "form"),
        ("Tablet", "1-0-1", "Dolo 650", ("paracetamol",), None),
        ("capsule", "OD", "Omez", ("omeprazole",), None),
        ("Tablet", "once weekly", "Alendronate", (), "weekly"),
        ("Tablet", "1-0-l", "Dolo", (), "pattern_unreadable"),
        ("Tablet", None, "Dolo", (), None),
        ("Tablet", "SOS", "Dolo", (), None),
    ],
)
def test_unsupported_reason(form, pattern, brand, ingredients, expected):
    got = unsupported_reason(form=form, pattern=pattern, brand=brand, ingredients=ingredients, shorthand=SH)
    assert got == expected
    if got is not None:
        assert got in UNSUPPORTED_REASONS


def test_insulin_beats_a_tablet_form_and_a_good_pattern():
    assert unsupported_reason(form="tablet", pattern="1-0-1", brand="Lantus", ingredients=("insulin glargine",), shorthand=SH) == "insulin"


@pytest.mark.parametrize(
    "text,expected",
    [
        ("before breakfast", "AC"),
        ("a.c.", "AC"),
        ("AC", "AC"),
        ("empty stomach", "AC"),
        ("after food", "PC"),
        ("p.c.", "PC"),
        ("After Meals", "PC"),
        (None, "none"),
        ("", "none"),
        ("  ", "none"),
        ("with food", "unknown"),
        ("none", "none"),
        ("None", "none"),
        ("no", "none"),
        ("NA", "none"),
        ("n/a", "none"),
        ("no food instruction", "none"),
        ("anytime", "unknown"),
    ],
)
def test_parse_food(text, expected):
    assert parse_food(text, SH) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        (5, 5),
        ("5", 5),
        ("5 days", 5),
        ("x 5 days", 5),
        ("1 week", 7),
        ("2 weeks", 14),
        ("1 month", 30),
        ("ongoing", "ongoing"),
        ("continue", "ongoing"),
        ("TFA", "ongoing"),
        ("Till further advice", "ongoing"),
        (None, None),
        ("", None),
        (0, None),
        ("0", None),
        ("400", None),
        (366, None),
        ("abc", None),
        (True, None),
    ],
)
def test_parse_duration(value, expected):
    assert parse_duration(value, SH) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        (1, 1.0),
        ("1", 1.0),
        ("one", 1.0),
        ("½", 0.5),
        ("1/2", 0.5),
        ("half", 0.5),
        ("1½", 1.5),
        (2, 2.0),
        (0, None),
        (4, None),
        ("two-ish", None),
        (None, None),
        (True, None),
    ],
)
def test_parse_dose_count(value, expected):
    assert parse_dose_count(value) == expected


def test_dose_counts_constant():
    assert DOSE_COUNTS == (0.5, 1.0, 1.5, 2.0, 2.5, 3.0)


@pytest.mark.parametrize(
    "text,expected",
    [("Tab.", "tablet"), ("tab", "tablet"), ("Cap.", "capsule"), ("Capsule", "capsule"), ("Syrup", "syrup"), (None, None), ("", None)],
)
def test_normalise_form(text, expected):
    assert normalise_form(text, SH) == expected
