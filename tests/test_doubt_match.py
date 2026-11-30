"""The deterministic matcher for spoken doubt answers on the setup call (quick-call-doubts): en, hi and Hinglish tables.

Pure: no network, no model. The matcher returns the id of the ONE offered option the words plainly choose, else None. A
reply that is unclear, names two options, or names an option that was not offered never picks anything.
"""

import pytest

from app.calls.doubt_match import match_option
from app.calls.turns import OptionOut

STRENGTH = [OptionOut(id="strength:500", label="500"), OptionOut(id="strength:650", label="650")]
DURATION = [
    OptionOut(id="duration:5", label="5 days"),
    OptionOut(id="duration:7", label="1 week"),
    OptionOut(id="duration:30", label="1 month"),
    OptionOut(id="duration:ongoing", label="Until the doctor says stop"),
]
TIMING = [
    OptionOut(id="pattern:1-0-0", label="Morning"),
    OptionOut(id="pattern:0-1-0", label="Afternoon"),
    OptionOut(id="pattern:0-0-1", label="Night"),
    OptionOut(id="pattern:1-0-1", label="Morning and night"),
    OptionOut(id="pattern:1-1-1", label="3 times a day"),
    OptionOut(id="pattern:SOS", label="Only when needed"),
]
KEEP = [OptionOut(id="keep", label="Keep it as written"), OptionOut(id="remove", label="Remove it")]

STRENGTH_CASES = [
    ("650", "strength:650"),
    ("500", "strength:500"),
    ("I take 650", "strength:650"),
    ("five hundred ok it is 500", "strength:500"),
    ("six fifty 650 wali", "strength:650"),
    ("500 wali goli", "strength:500"),
    ("paanch sau 500", "strength:500"),
    ("५०० वाली", None),  # Devanagari digits are not read: asked again, never guessed
    ("500 not 650", None),  # both named
    ("650 nahi 500", None),
    ("I don't know", None),
    ("", None),
    ("1000", None),
]
DURATION_CASES = [
    ("5 days", "duration:5"),
    ("five days", "duration:5"),
    ("paanch din", "duration:5"),
    ("5 din", "duration:5"),
    ("पाँच दिन", "duration:5"),
    ("5", "duration:5"),
    ("one week", "duration:7"),
    ("1 week", "duration:7"),
    ("ek hafta", "duration:7"),
    ("एक हफ़्ता", "duration:7"),
    ("seven days", "duration:7"),
    ("month", "duration:30"),
    ("1 month", "duration:30"),
    ("ek mahina", "duration:30"),
    ("एक महीना", "duration:30"),
    ("until the doctor says stop", "duration:ongoing"),
    ("ongoing", "duration:ongoing"),
    ("jab tak doctor kahe", "duration:ongoing"),
    ("jab tak doctor ke rokne tak", "duration:ongoing"),
    ("डॉक्टर के रोकने तक", "duration:ongoing"),
    ("hamesha", "duration:ongoing"),
    ("10 days", None),  # not offered
    ("2 weeks", None),
    ("not sure", None),
]
TIMING_CASES = [
    ("morning", "pattern:1-0-0"),
    ("in the morning", "pattern:1-0-0"),
    ("afternoon", "pattern:0-1-0"),
    ("night", "pattern:0-0-1"),
    ("at night", "pattern:0-0-1"),
    ("morning and night", "pattern:1-0-1"),
    ("morning, afternoon and night", "pattern:1-1-1"),
    ("three times", "pattern:1-1-1"),
    ("3 times a day", "pattern:1-1-1"),
    ("twice a day", "pattern:1-0-1"),
    ("only when needed", "pattern:SOS"),
    ("when i need it", "pattern:SOS"),
    ("subah", "pattern:1-0-0"),
    ("सुबह", "pattern:1-0-0"),
    ("dopahar", "pattern:0-1-0"),
    ("दोपहर", "pattern:0-1-0"),
    ("raat", "pattern:0-0-1"),
    ("रात को", "pattern:0-0-1"),
    ("subah aur raat", "pattern:1-0-1"),
    ("सुबह और रात", "pattern:1-0-1"),
    ("teen baar", "pattern:1-1-1"),
    ("din mein 3 baar", "pattern:1-1-1"),
    ("jab zarurat ho", "pattern:SOS"),
    ("sirf zarurat padne par", "pattern:SOS"),
    ("morning and afternoon", None),  # no such chip: asked again
    ("evening", None),
    ("whenever", None),
]
KEEP_CASES = [
    ("keep it", "keep"),
    ("remove", "remove"),
    ("remove it please", "remove"),
    ("yes", None),  # a bare yes never picks an option
    ("keep it as written, no remove", None),
]


@pytest.mark.parametrize(("said", "expected"), STRENGTH_CASES)
def test_strength_answers(said, expected):
    assert match_option(said, STRENGTH) == expected


@pytest.mark.parametrize(("said", "expected"), DURATION_CASES)
def test_duration_answers(said, expected):
    assert match_option(said, DURATION) == expected


@pytest.mark.parametrize(("said", "expected"), TIMING_CASES)
def test_timing_answers(said, expected):
    assert match_option(said, TIMING) == expected


@pytest.mark.parametrize(("said", "expected"), KEEP_CASES)
def test_keep_or_remove_answers(said, expected):
    assert match_option(said, KEEP) == expected


def test_an_answer_is_always_one_of_the_offered_options():
    only_two = [TIMING[0], TIMING[2]]
    assert match_option("morning and night", only_two) is None
    assert match_option("afternoon", only_two) is None
    assert match_option("night", only_two) == "pattern:0-0-1"


def test_no_options_or_no_words_is_unclear():
    assert match_option("650", []) is None
    assert match_option("   ", STRENGTH) is None
