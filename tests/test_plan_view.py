"""The pure plan and summary builders of the patient's thread (plan 03.1-02, D-05, D-06).

Tables only: no database, no network, no clock. The plan bubble states what will ring; a summary line states what a
call recorded and is built from a fixed template, the call time and the medicine names, never from what was said.
"""

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.calls import plan_view
from app.calls.dose import DoseItem
from app.calls.plan_view import GroupView
from app.clock import IST
from app.refdata.loader import get_reference_data

REF = get_reference_data(Path("data"))
NEW_IDS = [
    "chat_ui_plan_header", "chat_ui_part_morning", "chat_ui_part_afternoon", "chat_ui_part_evening",
    "chat_ui_part_night", "app_plan_none", "app_invite", "app_sum_taken", "app_sum_not_yet", "app_sum_not_eaten",
    "app_sum_warning", "app_sum_stopped", "app_sum_missed", "app_sum_missed_plain", "app_sum_other",
    "app_sum_setup_not_now", "app_sum_setup_failed",
]
DOSE_OUTCOMES = ["taken", "not_yet", "not_eaten", "warning", "stopped", "no_answer", "declined", "abandoned", "mystery"]
SETUP_OUTCOMES = ["agreed", "not_now", "setup_failed", "no_answer", "declined", "abandoned", "refused", "mystery"]


def at(hour, minute=0, day=28):
    return datetime(2026, 11, day, hour, minute, tzinfo=IST)


def item(name, count=1.0, food=None):
    return DoseItem(name=name, count=count, form="tablet", food=food, matched_brand=name)


def group(hour, minute, meal, phase, *names, day=28):
    return GroupView(at=at(hour, minute, day), meal=meal, phase=phase, items=tuple(item(n) for n in names))


SAMPLE = [
    group(7, 30, "breakfast", "before", "Pan 40"),
    group(8, 30, "breakfast", "after", "Dolo 650"),
    group(21, 0, "dinner", "after", "Dolo 650"),
]


# -- time label and part of day -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("hour", "minute", "label"),
    [(7, 30, "7:30 AM"), (12, 0, "12:00 PM"), (0, 5, "12:05 AM"), (13, 30, "1:30 PM"), (21, 0, "9:00 PM"), (23, 59, "11:59 PM")],
)
def test_time_label_is_the_ist_clock_in_twelve_hours(hour, minute, label):
    assert plan_view.time_label(at(hour, minute)) == label


def test_time_label_shows_an_aware_datetime_of_any_zone_in_ist():
    assert plan_view.time_label(datetime(2026, 11, 28, 15, 30, tzinfo=timezone.utc)) == "9:00 PM"


@pytest.mark.parametrize(
    ("hour", "minute", "part"),
    [
        (4, 59, "night"), (5, 0, "morning"), (11, 59, "morning"), (12, 0, "afternoon"), (16, 59, "afternoon"),
        (17, 0, "evening"), (20, 59, "evening"), (21, 0, "night"), (0, 30, "night"),
    ],
)
def test_part_of_day_by_the_ist_hour(hour, minute, part):
    assert plan_view.part_of_day(at(hour, minute)) == part


# -- the daily plan ------------------------------------------------------------------------------------------------


def test_daily_plan_keeps_the_first_group_per_meal_and_phase_and_sorts_by_time_of_day():
    groups = [
        group(21, 0, "dinner", "after", "Dolo 650"),
        group(0, 30, "bedtime", "at", "Eliquis"),
        group(7, 30, "breakfast", "before", "Pan 40"),
        group(7, 30, "breakfast", "before", "Pan 40", day=29),
        group(21, 0, "dinner", "after", "Dolo 650", day=29),
        group(8, 30, "breakfast", "after", "Dolo 650", day=29),
    ]
    plan = plan_view.daily_plan(groups)
    assert [(g.meal, g.phase) for g in plan] == [
        ("breakfast", "before"), ("breakfast", "after"), ("dinner", "after"), ("bedtime", "at"),
    ]
    assert plan[0].at.day == 28  # the first of the repeats


def test_daily_plan_merges_nothing_else():
    two = [group(8, 30, "breakfast", "after", "Dolo 650"), group(8, 30, "lunch", "after", "Pan 40")]
    assert len(plan_view.daily_plan(two)) == 2


# -- wording ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("meal", "phase", "lang", "text"),
    [
        ("breakfast", "before", "en", "before breakfast"),
        ("dinner", "after", "en", "after dinner"),
        ("bedtime", "at", "en", "at bedtime"),
    ],
)
def test_when_text(meal, phase, lang, text):
    assert plan_view.when_text(meal, phase, lang, REF) == text


@pytest.mark.parametrize(
    ("names", "lang", "text"),
    [
        (["Dolo 650"], "en", "Dolo 650"),
        (["Pan 40", "Dolo 650"], "en", "Pan 40 and Dolo 650"),
        (["A", "B", "C"], "en", "A, B and C"),
        (["Pan 40", "Dolo 650"], "hi", f"Pan 40 {REF.phrases['hi']['rb_and']} Dolo 650"),
        ([], "en", ""),
    ],
)
def test_names_text(names, lang, text):
    assert plan_view.names_text(names, lang, REF) == text


def test_special_names_is_the_matched_brand_else_the_brand_sos_first_then_unsupported():
    rows = [
        {"brand": "Combi", "matched_brand": "Combiflam", "is_sos": 1, "unsupported_reason": None},
        {"brand": "Mystery X", "matched_brand": None, "is_sos": 0, "unsupported_reason": "insulin"},
        {"brand": "Dolo 650", "matched_brand": "Dolo 650", "is_sos": 0, "unsupported_reason": None},
        {"brand": "Sos Odd", "matched_brand": None, "is_sos": 1, "unsupported_reason": "x"},
    ]
    assert plan_view.special_names(rows) == (["Combiflam", "Sos Odd"], ["Mystery X"])


# -- the plan message ---------------------------------------------------------------------------------------------


def test_plan_message_for_the_printed_sample_in_english_is_exactly_this():
    text = plan_view.plan_message(SAMPLE, ["Combiflam"], [], "en", REF)
    assert text == (
        "Here is your plan:\n"
        "Morning\n"
        "7:30 AM: Pan 40, before breakfast\n"
        "8:30 AM: Dolo 650, after breakfast\n"
        "Night\n"
        "9:00 PM: Dolo 650, after dinner\n"
        "Combiflam: only when needed, no call."
    )


def test_plan_message_has_no_heading_for_an_empty_part_and_lists_unsupported_after_sos():
    text = plan_view.plan_message([group(13, 30, "lunch", "after", "Pan 40", "Dolo 650")], ["Combiflam"], ["Mystery X"], "en", REF)
    lines = text.split("\n")
    assert lines[:3] == ["Here is your plan:", "Afternoon", "1:30 PM: Pan 40 and Dolo 650, after lunch"]
    assert "Morning" not in lines and "Night" not in lines and "Evening" not in lines
    assert lines[3].startswith("Combiflam: only when needed")
    assert lines[4].startswith("Mystery X: Nadi can't schedule this")


def test_plan_message_with_nothing_says_so():
    assert plan_view.plan_message([], [], [], "en", REF) == "Here is your plan:\nYou have no medicines to take at the moment."


def test_plan_message_in_hindi_fills_every_line():
    text = plan_view.plan_message(SAMPLE, ["Combiflam"], [], "hi", REF)
    lines = text.split("\n")
    assert lines[0] == REF.phrases["hi"]["chat_ui_plan_header"]
    assert lines[1] == REF.phrases["hi"]["chat_ui_part_morning"]
    assert lines[2].startswith("7:30 AM: Pan 40")  # Latin AM/PM, the medicine name a slot value
    assert "Combiflam" in lines[-1]


def test_invite_text_names_the_example_and_three_questions():
    assert plan_view.invite_text("Pan 40", "en", REF) == (
        "You can ask me about your medicines. For example: Which tablet now? When is my next call? What is Pan 40 for?"
    )
    assert "Pan 40" in plan_view.invite_text("Pan 40", "hi", REF)


# -- the summary line ----------------------------------------------------------------------------------------------


def summary(kind, outcome, names=("Dolo 650",), lang="en", when=None):
    return plan_view.summary_text(kind, outcome, when or at(21, 0), list(names), lang, REF)


def test_dose_summaries_in_english():
    assert summary("dose", "taken") == "9:00 PM — you took Dolo 650."
    assert summary("dose", "taken", ["Pan 40", "Dolo 650"]) == "9:00 PM — you took Pan 40 and Dolo 650."
    assert summary("dose", "not_yet") == "9:00 PM — you said not yet for Dolo 650."
    assert summary("dose", "not_eaten") == "9:00 PM — you had not eaten yet, so I will call again in 30 minutes."
    assert summary("dose", "warning") == (
        "9:00 PM — you mentioned a warning sign. Please see a doctor right now. If it is serious, call 108."
    )
    assert summary("dose", "stopped") == "9:00 PM — you asked me to stop calling."
    for outcome in ("no_answer", "declined", "abandoned"):
        assert summary("dose", outcome) == "9:00 PM — missed call about Dolo 650."
        assert summary("dose", outcome, []) == "9:00 PM — missed call from Nadi."
    assert summary("dose", "mystery") == "9:00 PM — call with Nadi ended."


def test_a_taken_or_not_yet_line_never_appears_without_the_medicine_it_is_about():
    assert summary("dose", "taken", []) == "9:00 PM — call with Nadi ended."
    assert summary("dose", "not_yet", []) == "9:00 PM — call with Nadi ended."


def test_setup_summaries():
    assert summary("setup", "agreed") is None  # the saved-plan line and the plan bubble report it
    assert summary("setup", "not_now") == "9:00 PM — you asked me to call another time."
    assert summary("setup", "setup_failed") == "9:00 PM — I could not save the plan."
    for outcome in ("no_answer", "declined", "abandoned"):
        assert summary("setup", outcome) == "9:00 PM — missed call from Nadi."
    for outcome in ("refused", "mystery"):
        assert summary("setup", outcome) == "9:00 PM — call with Nadi ended."


def test_setup_lines_never_name_a_medicine_even_when_given_names():
    assert "Dolo" not in summary("setup", "not_now")


@pytest.mark.parametrize("lang", ["en", "hi"])
def test_every_table_row_fills_without_a_key_error_in_both_languages(lang):
    for outcome in DOSE_OUTCOMES:
        for names in (["Dolo 650"], ["Pan 40", "Dolo 650"], []):
            text = summary("dose", outcome, names, lang)
            assert text and "{" not in text and "9:00 PM" in text
    for outcome in SETUP_OUTCOMES:
        text = summary("setup", outcome, [], lang)
        assert text is None or ("{" not in text and "9:00 PM" in text)


def test_hindi_summary_holds_the_medicine_and_the_time():
    text = summary("dose", "taken", lang="hi")
    assert "Dolo 650" in text and "9:00 PM" in text and text != summary("dose", "taken")


def test_the_word_took_appears_only_for_a_taken_dose():
    for kind, outcomes in (("dose", DOSE_OUTCOMES), ("setup", SETUP_OUTCOMES)):
        for outcome in outcomes:
            for names in (["Dolo 650"], []):
                text = summary(kind, outcome, names)
                took = text is not None and "took" in text.lower()
                assert took == (kind == "dose" and outcome == "taken" and names == ["Dolo 650"]), (kind, outcome, text)


def test_a_utc_call_time_reads_in_ist():
    created = datetime(2026, 11, 28, 15, 30, tzinfo=timezone.utc)
    assert summary("dose", "taken", when=created) == "9:00 PM — you took Dolo 650."


# -- the phrases and the module's boundaries ------------------------------------------------------------------------


def test_every_new_phrase_exists_in_both_languages_with_the_same_slots():
    import re

    slot = re.compile(r"\{(\w+)\}")
    for phrase_id in NEW_IDS:
        en, hi = REF.phrases["en"][phrase_id], REF.phrases["hi"][phrase_id]
        assert set(slot.findall(en)) == set(slot.findall(hi)), phrase_id


def test_the_module_never_touches_a_transcript():
    source = Path("app/calls/plan_view.py").read_text(encoding="utf-8")
    assert "call_turns" not in source and "sqlite3" not in source and "transcript" not in source.lower()


def test_upcoming_groups_builds_views_from_saved_rows():
    rows = [
        {
            "id": 1, "brand": "Pan 40", "matched_brand": "Pan 40", "form": "tablet", "food": "AC", "is_sos": 0,
            "unsupported_reason": None, "start_date": "2026-11-20", "end_date": None, "slots_json": '[["breakfast", 1]]',
        },
        {
            "id": 2, "brand": "Dolo", "matched_brand": "Dolo 650", "form": "tablet", "food": "PC", "is_sos": 0,
            "unsupported_reason": None, "start_date": "2026-11-20", "end_date": None,
            "slots_json": '[["breakfast", 1], ["dinner", 1]]',
        },
    ]
    meals = {"breakfast": "08:00", "lunch": "13:30", "dinner": "20:30", "bedtime": "22:00"}
    groups = plan_view.upcoming_groups(rows, meals, at(15, 0))
    assert [(g.at.day, g.meal, g.phase, [i.name for i in g.items]) for g in groups[:3]] == [
        (28, "dinner", "after", ["Dolo 650"]), (29, "breakfast", "before", ["Pan 40"]), (29, "breakfast", "after", ["Dolo 650"]),
    ]
    assert plan_view.time_label(groups[0].at) == "9:00 PM"
    assert isinstance(groups[0].at.date(), date) and groups[0].at - at(15, 0) > timedelta(0)
