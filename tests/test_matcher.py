"""Closed-world brand matching (RX-04): a brand as written is matched against drugs.csv or
flagged "I can't find that name", never guessed (T-02-03)."""

from pathlib import Path

import pytest

from app.refdata.loader import get_reference_data
from app.rx.ingredients import ingredient_names
from app.rx.matcher import BrandMatcher, normalise_brand

DATA = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture(scope="module")
def ref():
    return get_reference_data(DATA)


@pytest.fixture(scope="module")
def matcher(ref):
    return BrandMatcher(ref)


# ---- normaliser -------------------------------------------------------------------------


def test_normalise_splits_letters_from_digits_and_drops_units():
    assert normalise_brand("Tab. Dolo650") == ("dolo", ("650",))
    assert normalise_brand("T. Dolo 650") == ("dolo", ("650",))
    assert normalise_brand("Tab Dolo") == ("dolo", ())


def test_normalise_keeps_hyphenated_suffix_as_a_word():
    assert normalise_brand("Pan-D") == ("pan d", ())


def test_normalise_drops_english_number_words():
    assert normalise_brand("pan forty") == ("pan", ())


def test_normalise_keeps_decimals():
    assert normalise_brand("Telma H 12.5") == ("telma h", ("12.5",))


# ---- tracer: Dolo650 written on a prescription -------------------------------------------


def test_dolo650_is_exact_and_resolves_the_650_row(matcher):
    m = matcher.match("Dolo650")
    assert m.tier == "exact"
    assert m.family == "dolo"
    assert m.label == "Dolo"
    assert m.strengths == ("500", "650")
    assert m.drug is not None and m.drug.brand == "Dolo 650"
    assert ingredient_names(m.drug.generic_ingredients) == ("paracetamol",)


def test_tab_dolo_is_exact_but_needs_a_strength(matcher):
    m = matcher.match("Tab Dolo")
    assert m.tier == "exact"
    assert m.drug is None
    assert m.strengths == ("500", "650")


def test_pan_40_is_exact_and_carries_its_sound_alike(matcher):
    m = matcher.match("Pan 40")
    assert m.tier == "exact"
    assert m.sound_alike == ("pan d",)


def test_unknown_text_is_none_with_no_candidates(matcher):
    m = matcher.match("xyz")
    assert m.tier == "none"
    assert m.candidates == ()
    assert m.drug is None and m.family is None


def test_ingredient_names_splits_a_fixed_dose_combination():
    assert ingredient_names("ibuprofen 400 mg + paracetamol 325 mg") == ("ibuprofen", "paracetamol")
