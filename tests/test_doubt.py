"""One pure policy decides which fields Nadi must ask as a closed choice (CONF-04, D-01).

A doubtful field is never covered by a bare "yes": every option set here is a closed choice
that names its values, and no label is "yes", "correct" or "haan" (T-02-05).
"""

import re
from pathlib import Path

import pytest

from app.refdata.loader import get_reference_data
from app.rx.doubt import (
    CONFIDENCE_AT,
    DOSE_CHOICES,
    FOOD_CHOICES,
    FORM_CHOICES,
    NONE_OF_THESE,
    PATTERN_CHOICES,
    Doubt,
    Option,
    doubts_for,
    pattern_neighbours,
)
from app.rx.matcher import BrandMatcher
from app.samples import HIGH_AT

DATA = Path(__file__).resolve().parents[1] / "data"
BARE_YES = {"yes", "correct", "haan", "ok", "okay", "right", "sahi"}


@pytest.fixture(scope="module")
def matcher():
    return BrandMatcher(get_reference_data(DATA))


@pytest.fixture
def run(matcher):
    def _run(
        brand,
        strength=None,
        *,
        form=None,
        conf=None,
        pattern_status="ok",
        pattern_code="1-0-1",
        letter=False,
        dose=None,
        food_state="none",
        food=None,
        positional=(),
    ):
        match = matcher.match(brand, strength)
        values = {"brand": brand, "strength": strength, "form": form, "dose_count": dose, "food": food}
        return doubts_for(
            values,
            conf or {},
            match,
            matcher,
            pattern_status=pattern_status,
            pattern_code=pattern_code,
            letter_code=letter,
            food_state=food_state,
            positional_counts=positional,
        )

    return _run


def labels(doubt):
    return [o.label for o in doubt.options]


def only(doubts, field):
    found = [d for d in doubts if d.field == field]
    assert len(found) <= 1
    return found[0] if found else None


# ---- shared constants ----------------------------------------------------------------------


def test_one_threshold_for_card_colour_and_policy():
    assert CONFIDENCE_AT == HIGH_AT == 0.8


def test_choice_constants():
    assert PATTERN_CHOICES == ("1-0-0", "0-1-0", "0-0-1", "1-0-1", "1-1-1", "OD", "BD", "TDS", "QID", "HS", "SOS")
    assert [o.id for o in DOSE_CHOICES] == ["dose:0.5", "dose:1", "dose:2"]
    assert [o.label for o in DOSE_CHOICES][1:] == ["1", "2"]
    assert [o.id for o in FOOD_CHOICES] == ["food:AC", "food:PC", "food:none"]
    assert [o.id for o in FORM_CHOICES] == ["form:tablet", "form:capsule"]
    assert NONE_OF_THESE == Option("brand:__none__", "None of these")


# ---- brand ---------------------------------------------------------------------------------


def test_unmatched_brand_asks_once_and_nothing_else(run):
    doubts = run("Zyrtec", pattern_status="missing", pattern_code=None)
    assert doubts == [Doubt("brand", "unmatched", ())]


def test_near_brand_offers_candidate_then_partner_then_none_of_these(run):
    d = only(run("Glucomet 500"), "brand")
    assert d.reason == "near"
    assert labels(d) == ["Glycomet", "Glucobay 50", "None of these"]
    assert d.options[0].id == "brand:glycomet"
    assert d.options[-1] == NONE_OF_THESE


def test_near_brand_does_not_ask_the_strength_of_a_family_it_has_not_matched(run):
    assert only(run("Glucomet 500"), "strength") is None


def test_short_margin_brand_is_a_closed_choice_with_its_neighbours(run):
    d = only(run("Zerodol-P"), "brand")
    assert d.reason == "near"
    assert labels(d)[0] == "Zerodol P" and labels(d)[-1] == "None of these"
    assert len(d.options) <= 5  # at most four names plus None of these


def test_exact_sound_alike_brand_is_always_confirmed(run):
    d = only(run("Pan 40"), "brand")
    assert d.reason == "sound_alike"
    assert labels(d) == ["Pan 40", "Pan-D", "None of these"]


def test_pan_d_confirms_against_pan(run):
    assert labels(only(run("Pan-D"), "brand")) == ["Pan-D", "Pan 40", "None of these"]


def test_exact_brand_with_no_partner_has_no_brand_doubt(run):
    assert only(run("Combiflam"), "brand") is None
    assert only(run("Dolo 650"), "brand") is None


# ---- strength ------------------------------------------------------------------------------


def test_low_confidence_strength_asks_the_family_strengths(run):
    d = only(run("Dolo 650", "650", conf={"strength": 0.55}), "strength")
    assert d == Doubt("strength", "low_confidence", (Option("strength:500", "500"), Option("strength:650", "650")))


def test_confident_strength_is_not_a_doubt(run):
    assert only(run("Dolo 650", "650", conf={"strength": 0.9}), "strength") is None


def test_confidence_not_given_is_never_doubt_by_itself(run):
    assert only(run("Dolo 650", "650", conf={"strength": None}), "strength") is None
    assert run("Dolo 650", "650", conf={}) == []


def test_family_with_no_strength_written_asks_all_strengths(run):
    d = only(run("Atorva"), "strength")
    assert d.reason == "missing"
    assert labels(d) == ["10", "20", "40"]


def test_one_row_family_with_no_strength_asks_nothing(run):
    assert only(run("Combiflam"), "strength") is None


def test_strength_that_disagrees_with_the_brand_number_is_ambiguous(run):
    d = only(run("Dolo 650", "500 mg"), "strength")
    assert d.reason == "ambiguous"
    assert labels(d) == ["500", "650"]


def test_augmentin_written_with_a_number_of_the_row_is_not_a_doubt(run):
    assert only(run("Augmentin 625 Duo", "625"), "strength") is None
    assert only(run("Augmentin 625 Duo", "500 mg + 125 mg"), "strength") is None


def test_augmentin_written_375_asks_625_or_375_not_in_list(run):
    d = only(run("Augmentin 625 Duo", "375"), "strength")
    assert d.reason == "not_in_family"
    assert d.options == (Option("strength:625", "625"), Option("strength:other:375", "375 (not in Nadi's list)"))


def test_pan_40_written_20_asks_40_or_20_not_in_list(run):
    d = only(run("Pan 40", "20"), "strength")
    assert labels(d) == ["40", "20 (not in Nadi's list)"]


def test_combiflam_written_400_is_not_a_doubt(run):
    assert only(run("Combiflam", "400"), "strength") is None


# ---- form ----------------------------------------------------------------------------------


def test_matched_brand_fills_a_missing_form_from_its_row(run):
    assert only(run("Dolo 650", "650", form=None), "form") is None


def test_low_confidence_form_that_differs_from_the_row_is_asked(run):
    d = only(run("Dolo 650", "650", form="capsule", conf={"form": 0.4}), "form")
    assert d.reason == "low_confidence"
    assert d.options == FORM_CHOICES


def test_low_confidence_form_that_agrees_with_the_row_is_not_asked(run):
    assert only(run("Dolo 650", "650", form="tablet", conf={"form": 0.4}), "form") is None


def test_missing_form_with_nothing_matched_is_asked(run):
    d = only(run("Glucomet 500", form=None), "form")
    assert d.reason == "missing" and d.options == FORM_CHOICES


# ---- pattern -------------------------------------------------------------------------------


def test_missing_pattern_offers_every_pattern_choice(run):
    d = only(run("Dolo 650", "650", pattern_status="missing", pattern_code=None), "pattern")
    assert d.reason == "missing"
    assert tuple(o.label for o in d.options) == PATTERN_CHOICES
    assert d.options[0].id == "pattern:1-0-0"


def test_low_confidence_positional_pattern_offers_it_then_its_neighbours(run):
    d = only(run("Dolo 650", "650", pattern_code="1-1-1", conf={"pattern": 0.45}), "pattern")
    assert d.reason == "low_confidence"
    assert labels(d) == ["1-1-1", "1-0-1"]


def test_confident_pattern_is_not_a_doubt(run):
    assert only(run("Dolo 650", "650", pattern_code="1-0-1", conf={"pattern": 0.95}), "pattern") is None


def test_unsupported_pattern_is_not_this_policys_doubt(run):
    assert only(run("Dolo 650", "650", pattern_status="unsupported", pattern_code=None), "pattern") is None


def test_pattern_neighbours_positional_differ_in_one_position():
    assert pattern_neighbours("1-0-1") == ("1-0-1", "1-0-0", "0-0-1", "1-1-1")
    assert pattern_neighbours("1-1-1") == ("1-1-1", "1-0-1")
    assert pattern_neighbours("1-0-0") == ("1-0-0", "1-0-1")


def test_pattern_neighbours_letter_codes_are_adjacent_in_frequency_order():
    assert pattern_neighbours("BD") == ("BD", "OD", "TDS")
    assert pattern_neighbours("TDS") == ("TDS", "BD", "QID")
    assert pattern_neighbours("QID") == ("QID", "TDS")
    assert pattern_neighbours("OD") == ("OD", "BD", "HS")
    assert pattern_neighbours("HS") == ("HS", "OD")


def test_sos_stands_alone_and_is_capped_at_four():
    assert pattern_neighbours("SOS") == ("SOS",)
    assert all(len(pattern_neighbours(code)) <= 4 for code in PATTERN_CHOICES)


def test_a_pattern_with_no_neighbours_falls_back_to_every_choice_so_it_is_never_a_single_option(run):
    d = only(run("Dolo 650", "650", pattern_code="0-1-0", conf={"pattern": 0.3}), "pattern")
    assert len(d.options) >= 2 and d.options[0].label == "0-1-0"
    d = only(run("Dolo 650", "650", pattern_code="SOS", conf={"pattern": 0.3}), "pattern")
    assert len(d.options) >= 2 and d.options[0].label == "SOS"


# ---- dose count ----------------------------------------------------------------------------


def test_letter_code_with_no_dose_count_asks_the_dose(run):
    d = only(run("Dolo 650", "650", pattern_code="BD", letter=True, dose=None), "dose_count")
    assert d.reason == "missing" and d.options == DOSE_CHOICES


def test_letter_code_with_low_confidence_dose_asks_the_dose(run):
    d = only(run("Dolo 650", "650", pattern_code="BD", letter=True, dose=1, conf={"dose_count": 0.5}), "dose_count")
    assert d.reason == "low_confidence"


def test_letter_code_with_a_confident_dose_is_not_asked(run):
    assert only(run("Dolo 650", "650", pattern_code="BD", letter=True, dose=1, conf={"dose_count": 0.9}), "dose_count") is None


def test_positional_code_never_asks_the_dose_count(run):
    assert only(run("Dolo 650", "650", pattern_code="1-0-1", letter=False, dose=None), "dose_count") is None


# ---- food ----------------------------------------------------------------------------------


def test_unknown_food_is_asked(run):
    d = only(run("Dolo 650", "650", food_state="unknown"), "food")
    assert d.reason == "unknown" and d.options == FOOD_CHOICES


def test_missing_food_means_no_instruction_and_is_not_asked(run):
    assert only(run("Dolo 650", "650", food_state="none"), "food") is None


def test_low_confidence_ac_is_asked(run):
    d = only(run("Dolo 650", "650", food_state="set", food="AC", conf={"food": 0.6}), "food")
    assert d.reason == "low_confidence"


def test_confident_food_is_not_asked(run):
    assert only(run("Dolo 650", "650", food_state="set", food="PC", conf={"food": 0.95}), "food") is None


# ---- order and the no-bare-yes rule ----------------------------------------------------------


def test_doubts_come_in_field_order(run):
    doubts = run(
        "Pan 40", "20", form="capsule", pattern_status="missing", pattern_code=None, food_state="unknown",
        conf={"form": 0.2},
    )  # fmt: skip
    order = ["brand", "strength", "form", "pattern", "dose_count", "food"]
    got = [d.field for d in doubts]
    assert got == [f for f in order if f in got]
    assert got == ["brand", "strength", "form", "pattern", "food"]


def test_no_option_is_ever_a_bare_yes_and_non_brand_choices_have_two_or_more(run):
    cases = [
        run("Glucomet 500"), run("Zerodol-P"), run("Pan 40"), run("Pan-D"), run("Atorva"),
        run("Dolo 650", "650", conf={"strength": 0.3, "form": 0.1, "pattern": 0.1, "food": 0.1}, form="capsule",
            pattern_code="SOS", food_state="set", food="AC"),
        run("Dolo 650", "650", pattern_code="BD", letter=True, pattern_status="missing", food_state="unknown"),
        run("Augmentin 625 Duo", "375"), run("Pan 40", "20"),
    ]  # fmt: skip
    seen = 0
    for doubts in cases:
        for d in doubts:
            if d.reason != "unmatched":
                assert len(d.options) >= 2, d
            for o in d.options:
                seen += 1
                assert re.sub(r"[^a-z]", "", o.label.casefold()) not in BARE_YES, o
                prefix = {"dose_count": "dose"}.get(d.field, d.field)
                assert o.id.startswith(prefix + ":") or o.id == NONE_OF_THESE.id, o
    assert seen > 20


def test_doubt_module_does_not_import_the_schedule_package():
    source = (Path(__file__).resolve().parents[1] / "app" / "rx" / "doubt.py").read_text(encoding="utf-8")
    assert "app.schedule" not in source


# ---- CR-02: below the threshold is asked for every field that carries a value ---------------------------


def test_an_exact_brand_below_the_threshold_offers_the_family_and_its_partners(run):
    d = only(run("Dolo 650", "650", conf={"brand": 0.3}), "brand")
    assert d.reason == "low_confidence"
    assert d.options[0].id == "brand:dolo" and d.options[-1] == NONE_OF_THESE
    assert all(o.label.casefold() not in BARE_YES for o in d.options)


def test_an_exact_brand_at_the_threshold_or_with_no_score_is_not_asked(run):
    assert only(run("Dolo 650", "650", conf={"brand": 0.8}), "brand") is None
    assert only(run("Dolo 650", "650", conf={}), "brand") is None  # None means "nothing to judge" here


def test_a_single_strength_family_below_the_threshold_asks_its_one_strength(run):
    d = only(run("Losar 50", "50", conf={"strength": 0.3}), "strength")
    assert d == Doubt("strength", "low_confidence", (Option("strength:50", "50"),))
    assert only(run("Losar 50", "50", conf={"strength": 0.9}), "strength") is None
    assert only(run("Losar 50", None, conf={"strength": 0.0}), "strength") is None  # nothing was read, nothing to doubt


def test_a_none_food_below_the_threshold_is_asked_only_when_something_was_written(run):
    d = only(run("Dolo 650", "650", food_state="none", food="none", conf={"food": 0.3}), "food")
    assert d is not None and d.reason == "low_confidence"
    assert only(run("Dolo 650", "650", food_state="none", food=None, conf={"food": 0.0}), "food") is None


def test_a_positional_dose_that_disagrees_asks_the_pattern_and_one_that_agrees_does_not(run):
    asked = only(run("Losar 50", "50", dose=2, conf={"dose_count": 0.3}, positional=(1.0, 1.0)), "pattern")
    assert asked is not None and asked.reason == "low_confidence" and asked.options[0].id == "pattern:1-0-1"
    assert only(run("Losar 50", "50", dose=1, conf={"dose_count": 0.3}, positional=(1.0, 1.0)), "pattern") is None
    assert only(run("Losar 50", "50", dose=2, conf={"dose_count": 0.9}, positional=(1.0, 1.0)), "pattern") is None
    unreadable = only(run("Losar 50", "50", dose="half", conf={"dose_count": 0.3}, positional=(1.0,)), "pattern")
    assert unreadable is not None  # a dose that cannot be read against the pattern is asked
