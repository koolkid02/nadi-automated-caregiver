"""Closed-world brand matching (RX-04): a brand as written is matched against drugs.csv or
flagged "I can't find that name", never guessed (T-02-03)."""

from pathlib import Path

import pytest

from app.refdata.loader import get_reference_data
from app.rx.ingredients import ALLOWED_INGREDIENTS, SharedIngredient, ingredient_names, shared_ingredients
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


# ---- the closed world: variants, sound-alikes, negatives ------------------------------------

NOT_ON_THE_LIST = [
    "Zyrtec", "Nimulid", "Tylenol", "Glucophage", "Dolopar", "Gelusil", "Synthroid",
    "Panadol", "Benadryl", "Cheston Cold", "Vicks Action", "Sinarest", "Liv 52", "Volini", "Xyz",
]  # fmt: skip
# Generic names that are NOT rows of drugs.csv. The common generics (paracetamol, metformin, ...) have rows of their own now.
GENERIC_NAMES = ["ramipril", "nifedipine", "warfarin", "rifampicin", "enalapril", "tamsulosin"]
LISTED_GENERICS = ["telmisartan", "metformin", "amlodipine", "paracetamol", "atorvastatin", "pantoprazole", "cetirizine"]


@pytest.mark.parametrize("text", NOT_ON_THE_LIST)
def test_a_brand_not_on_the_list_is_never_exact(matcher, text):
    m = matcher.match(text)
    assert m.tier != "exact", (text, m)
    assert m.drug is None


@pytest.mark.parametrize("text", NOT_ON_THE_LIST + GENERIC_NAMES)
def test_negative_set_is_never_auto_resolved_to_a_row(matcher, text):
    m = matcher.match(text + " 10")
    assert m.tier != "exact" and m.drug is None


@pytest.mark.parametrize("text", LISTED_GENERICS)
def test_a_listed_generic_name_is_its_own_exact_row(matcher, text):
    m = matcher.match(text)
    assert m.tier == "exact" and m.family == text


@pytest.mark.parametrize("text", GENERIC_NAMES)
def test_a_generic_name_is_never_exact(matcher, text):
    assert matcher.match(text).tier != "exact"


@pytest.mark.parametrize("text", NOT_ON_THE_LIST + GENERIC_NAMES)
def test_negative_set_is_none_with_no_suggestion_on_the_final_list(matcher, text):
    """Measured on the final drugs.csv (assumption A16): every one lands below every cut-off."""
    m = matcher.match(text)
    assert m.tier == "none" and m.candidates == ()


def test_negative_set_has_at_least_fifteen_brands():
    assert len(NOT_ON_THE_LIST) >= 15


def test_pan_and_pan_d_each_match_themselves_and_carry_the_other(matcher):
    pan, pan_d = matcher.match("Pan 40"), matcher.match("Pan-D")
    assert (pan.tier, pan.family) == ("exact", "pan")
    assert (pan_d.tier, pan_d.family) == ("exact", "pan d")
    assert pan.sound_alike == ("pan d",)
    assert pan_d.sound_alike == ("pan",)


def test_zerodol_p_is_near_because_zerodol_sp_is_within_the_margin(matcher):
    m = matcher.match("Zerodol-P")
    assert m.tier == "near"
    assert m.margin < 8
    assert m.candidates[0] == "zerodol p" and "zerodol sp" in m.candidates


def test_zerodol_is_exact_and_carries_zerodol_p(matcher):
    m = matcher.match("Zerodol")
    assert m.tier == "exact"
    assert "zerodol p" in m.sound_alike


def test_telma_without_a_number_is_exact_with_both_strengths_and_telma_h(matcher):
    m = matcher.match("Telma")
    assert m.tier == "exact"
    assert m.strengths == ("20", "40")
    assert m.drug is None
    assert m.sound_alike == ("telma h",)


def test_telma_40_resolves_its_row(matcher):
    m = matcher.match("Telma 40")
    assert m.drug is not None and m.drug.brand == "Telma 40"


def test_glucomet_is_near_with_glycomet_as_the_candidate(matcher):
    m = matcher.match("Glucomet 500")
    assert m.tier == "near"
    assert m.candidates == ("glycomet",)


def test_telmi_is_near(matcher):
    assert matcher.match("Telmi 40").tier == "near"


def test_dulo_650_is_never_exact(matcher):
    assert matcher.match("Dulo 650").tier != "exact"


def test_strength_text_picks_the_row_when_the_brand_has_no_number(matcher):
    m = matcher.match("Dolo", "500 mg")
    assert m.drug is not None and m.drug.brand == "Dolo 500"


def test_a_one_row_family_resolves_without_a_written_strength(matcher):
    m = matcher.match("Combiflam")
    assert m.tier == "exact" and m.drug is not None and m.drug.brand == "Combiflam"
    assert m.label == "Combiflam"


def test_augmentin_normalises_the_digit_inside_the_name(matcher):
    m = matcher.match("Augmentin 625 Duo")
    assert m.tier == "exact" and m.drug is not None and m.drug.brand == "Augmentin 625 Duo"


def test_every_row_written_as_its_own_brand_finds_its_own_family(matcher, ref):
    for drug in ref.drugs:
        m = matcher.match(drug.brand)
        key = normalise_brand(drug.brand)[0]
        assert m.tier in {"exact", "near"}, drug.brand
        assert m.family == key or key in m.candidates, drug.brand


def test_every_sound_alike_pair_is_reported_from_both_sides(matcher, ref):
    for pair in ref.sound_alike:
        a, b = normalise_brand(pair.brand_a)[0], normalise_brand(pair.brand_b)[0]
        assert b in matcher.partners(a) and a in matcher.partners(b), pair


def test_label_for_a_family_drops_the_strength(matcher):
    assert matcher.label("dolo") == "Dolo"
    assert matcher.label("pan") == "Pan 40"
    assert matcher.label("zerodol sp") == "Zerodol SP"


# ---- ingredients ----------------------------------------------------------------------------


def test_every_ingredient_in_drugs_csv_is_on_the_allow_list_and_none_is_unused(ref):
    produced = {name for drug in ref.drugs for name in ingredient_names(drug.generic_ingredients)}
    assert produced == set(ALLOWED_INGREDIENTS)


def test_no_second_name_for_paracetamol_exists():
    assert "acetaminophen" not in ALLOWED_INGREDIENTS
    assert "paracetamol" in ALLOWED_INGREDIENTS


def test_ingredient_names_for_a_three_ingredient_combination():
    text = "aceclofenac 100 mg + paracetamol 325 mg + serratiopeptidase 15 mg"
    assert ingredient_names(text) == ("aceclofenac", "paracetamol", "serratiopeptidase")


def test_shelcal_parenthesis_does_not_create_a_second_calcium(ref):
    text = ref.drugs_by_brand["shelcal 500"].generic_ingredients
    assert ingredient_names(text) == ("calcium carbonate", "cholecalciferol")


def test_a_per_5_ml_parenthesis_is_dropped(ref):
    text = ref.drugs_by_brand["ascoril ls"].generic_ingredients
    assert ingredient_names(text) == ("ambroxol", "levosalbutamol", "guaifenesin")


def test_dolo_and_combiflam_share_paracetamol(ref):
    items = [
        ("m1", ref.drugs_by_brand["dolo 650"].generic_ingredients),
        ("m3", ref.drugs_by_brand["combiflam"].generic_ingredients),
    ]
    assert shared_ingredients(items) == [SharedIngredient("paracetamol", ("m1", "m3"))]


def test_two_medicines_with_no_common_ingredient_share_nothing(ref):
    items = [
        ("m1", ref.drugs_by_brand["dolo 650"].generic_ingredients),
        ("m2", ref.drugs_by_brand["pan 40"].generic_ingredients),
    ]
    assert shared_ingredients(items) == []


def test_the_same_medicine_id_twice_is_not_a_duplicate():
    assert shared_ingredients([("m1", "paracetamol 650 mg"), ("m1", "paracetamol 500 mg")]) == []


def test_brand_and_generic_spellings_of_one_ingredient_collapse_by_name(ref):
    items = [
        ("a", ref.drugs_by_brand["amlong 5"].generic_ingredients),
        ("b", ref.drugs_by_brand["stamlo 5"].generic_ingredients),
    ]
    assert shared_ingredients(items) == [SharedIngredient("amlodipine", ("a", "b"))]


def test_three_medicines_on_one_ingredient_list_all_ids(ref):
    items = [(f"m{i}", ref.drugs_by_brand[b].generic_ingredients) for i, b in enumerate(["dolo 650", "combiflam", "zerodol p"])]
    result = shared_ingredients(items)
    assert result == [SharedIngredient("paracetamol", ("m0", "m1", "m2"))]
