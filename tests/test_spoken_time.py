"""parse_meal_time: a hand-written table of spoken times per meal (plan 02.1-06, D-06, D-10).

English, Hinglish (romanised Hindi) and Devanagari rows. The labels are written by hand from how people say a clock
time; no row is changed to fit the parser. Hindi rows are authored by Claude and not native-reviewed.
"""

import pytest

from app.calls.spoken_time import MEAL_WINDOWS, parse_meal_time
from app.refdata.loader import get_reference_data

LEXICON = get_reference_data("data").lexicon

BREAKFAST = [
    ("8", "08:00"),
    ("aath baje", "08:00"),
    ("saadhe aath", "08:30"),
    ("sava aath", "08:15"),
    ("paune aath", "07:45"),
    ("8:30", "08:30"),
    ("8.30 am", "08:30"),
    ("subah saat baje", "07:00"),
    ("आठ बजे", "08:00"),
    ("साढ़े सात", "07:30"),
    ("eight thirty", "08:30"),
    ("half past seven", "07:30"),
    ("quarter past eight", "08:15"),
    ("quarter to nine", "08:45"),
    ("around 8 baje", "08:00"),
    ("I have breakfast at 8", "08:00"),
    ("सुबह साढ़े आठ बजे", "08:30"),
    ("8 30", "08:30"),
    ("८:३०", "08:30"),
    ("7 am", "07:00"),
    ("nau baje", "09:00"),
    ("11 baje", "11:00"),
]
LUNCH = [
    ("1", "13:00"),
    ("dopahar ek baje", "13:00"),
    ("dedh baje", "13:30"),
    ("1:30 pm", "13:30"),
    ("12", "12:00"),
    ("barah baje", "12:00"),
    ("dhai baje", "14:30"),
    ("दोपहर एक बजे", "13:00"),
    ("डेढ़ बजे", "13:30"),
    ("paune ek", "12:45"),
    ("12:30", "12:30"),
    ("2 pm", "14:00"),
    ("noon", None),  # no number: a word alone is not a time
    ("12 noon", "12:00"),
]
DINNER = [
    ("8", "20:00"),
    ("raat saadhe aath", "20:30"),
    ("9 pm", "21:00"),
    ("saat baje", "19:00"),
    ("रात आठ बजे", "20:00"),
    ("shaam ke saadhe saat baje", "19:30"),
    ("8:30", "20:30"),
    ("quarter past eight", "20:15"),
    ("nau baje", "21:00"),
]
BEDTIME = [
    ("10", "22:00"),
    ("saadhe das", "22:30"),
    ("11 baje", "23:00"),
    ("10:30 pm", "22:30"),
    ("raat barah baje", "00:00"),
    ("12", "00:00"),
    ("1", "01:00"),
    ("raat ek baje", "01:00"),
    ("रात साढ़े दस", "22:30"),
    ("ten thirty", "22:30"),
    ("9", "21:00"),
]
NOT_A_TIME = {
    "breakfast": ["", "   ", "subah", "8 or 9", "13", "asdf", "theek hai", "haan", "8 pm", "8.5", "not 8", "nahi aath baje",
                  "I do not know", "mujhe 2 goli leni hai", "one and a half", "aadha", "subah ya shaam 8", "8 9", "paanch sau"],
    "lunch": ["", "8 am", "6", "bahut der se", "do teen"],
    "dinner": ["", "8 am", "3", "abhi nahi", "hmm"],
    "bedtime": ["", "5 am", "6", "7 am", "kuch nahi"],
}


@pytest.mark.parametrize(("meal", "table"), [("breakfast", BREAKFAST), ("lunch", LUNCH), ("dinner", DINNER), ("bedtime", BEDTIME)])
def test_the_table_of_spoken_times(meal, table):
    wrong = [(text, want, parse_meal_time(text, meal, LEXICON)) for text, want in table if parse_meal_time(text, meal, LEXICON) != want]
    assert wrong == []


@pytest.mark.parametrize(("meal", "texts"), list(NOT_A_TIME.items()))
def test_what_is_not_plainly_a_time_is_none(meal, texts):
    assert [(text, parse_meal_time(text, meal, LEXICON)) for text in texts if parse_meal_time(text, meal, LEXICON) is not None] == []


def test_the_meal_decides_the_reading_of_an_hour():
    assert [parse_meal_time("8", meal, LEXICON) for meal in ("breakfast", "dinner")] == ["08:00", "20:00"]
    assert parse_meal_time("8", "lunch", LEXICON) is None  # 08:00 and 20:00 are both outside the lunch window
    assert parse_meal_time("8", "bedtime", LEXICON) == "20:00"  # the bedtime window opens at 19:00


def test_an_unknown_meal_or_missing_clock_words_read_nothing():
    assert parse_meal_time("8", "snack", LEXICON) is None
    assert parse_meal_time("8", "breakfast", {k: v for k, v in LEXICON.items() if k != "clock"}) is None
    assert parse_meal_time(None, "breakfast", LEXICON) is None  # type: ignore[arg-type]


def test_the_windows_do_not_overlap_in_a_way_that_makes_two_readings():
    # Two readings of the same hour are 12 hours apart, so a window narrower than 12 hours can hold only one.
    for meal, windows in MEAL_WINDOWS.items():
        for start, end in windows:
            assert end - start < 12 * 60, meal
    for meal in MEAL_WINDOWS:
        for hour in range(0, 24):
            time = parse_meal_time(f"{hour}:00", meal, LEXICON)
            if time is not None:
                minutes = int(time[:2]) * 60 + int(time[3:])
                assert any(start <= minutes <= end for start, end in MEAL_WINDOWS[meal])


def test_a_very_long_answer_is_cut_before_it_is_read():
    assert parse_meal_time("8 " + "x " * 5000, "breakfast", LEXICON) is None
