"""The reference-data loader: validates all eight data files and serves them."""

import json
import shutil
from pathlib import Path

import pytest

from app.refdata.loader import (
    ReferenceDataError,
    get_reference_data,
    load_reference_data,
    phrase,
)

REAL_DATA = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture
def data_copy(tmp_path):
    target = tmp_path / "data"
    shutil.copytree(REAL_DATA, target, ignore=shutil.ignore_patterns("samples", "runtime"))
    return target


def _edit_json(path, change):
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def test_real_data_loads():
    ref = load_reference_data(REAL_DATA)
    assert len(ref.drugs) >= 10
    assert len(ref.sound_alike) >= 2
    assert set(ref.phrases) == {"en", "hi"}
    for lang in ("en", "hi"):
        assert set(ref.phrases[lang]) >= {"test_call", "test_call_end"}
    assert ref.drugs_by_brand["dolo 650"].generic_ingredients == "paracetamol 650 mg"
    assert "patterns" in ref.shorthand
    assert set(ref.intents) == {"en", "hi"}
    assert set(ref.intents["en"]) == set(ref.intents["hi"]) == {
        "ack", "yes", "no", "taken", "not_yet", "repeat", "which_one", "stop_calls",
        "remove", "keep", "ongoing", "change", "eaten", "not_eaten",
    }
    assert set(ref.warning_words["categories"]) >= {"breathing", "chest_pain"}


def test_phrase_lookup():
    ref = load_reference_data(REAL_DATA)
    assert phrase(ref, "en", "test_call") == "Hi, I am Nadi. I am an automated call, and I am here to take care of you."
    assert "ऑटोमैटिक" in phrase(ref, "hi", "test_call")
    with pytest.raises(KeyError):
        phrase(ref, "ta", "test_call")
    with pytest.raises(KeyError):
        phrase(ref, "en", "no_such_phrase")


def test_underscore_keys_are_ignored_everywhere(data_copy):
    for name in ("phrases_en.json", "phrases_hi.json"):
        _edit_json(data_copy / name, lambda d: d.update({"_note": "ignored"}))
    ref = load_reference_data(data_copy)
    assert "_meta" not in ref.phrases["en"] and "_note" not in ref.phrases["hi"]
    assert "_meta" not in ref.intents["en"]


def test_phrase_id_mismatch_names_the_file(data_copy):
    _edit_json(data_copy / "phrases_hi.json", lambda d: d.pop("test_call_end"))
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert "phrases_hi.json" in str(exc.value)
    assert exc.value.file == "phrases_hi.json"


def test_empty_phrase_text_is_rejected(data_copy):
    _edit_json(data_copy / "phrases_en.json", lambda d: d.update({"test_call": "  "}))
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert "phrases_en.json" in str(exc.value)


def test_duplicate_brand_names_drugs_csv(data_copy):
    path = data_copy / "drugs.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(lines + [lines[1]]) + "\n", encoding="utf-8")
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert "drugs.csv" in str(exc.value)


def test_wrong_drugs_header_names_drugs_csv(data_copy):
    path = data_copy / "drugs.csv"
    text = path.read_text(encoding="utf-8").replace("patient_purpose", "purpose", 1)
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert "drugs.csv" in str(exc.value)


def test_sound_alike_with_unknown_brand_names_the_file(data_copy):
    path = data_copy / "sound_alike.csv"
    path.write_text(path.read_text(encoding="utf-8") + "Dolo 650,Nonexistent 5,sound_alike,x,y\n", encoding="utf-8")
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert "sound_alike.csv" in str(exc.value)


def test_warning_word_categories_must_match_across_languages(data_copy):
    def drop_hi(d):
        d["categories"]["bleeding"].pop("hi")

    _edit_json(data_copy / "warning_words.json", drop_hi)
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert "warning_words.json" in str(exc.value)


def test_intent_names_must_match_across_languages(data_copy):
    _edit_json(data_copy / "intents_hi.json", lambda d: d["intents"].pop("stop_calls"))
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert "intents_hi.json" in str(exc.value)


def test_the_lexicon_loads_and_carries_the_review_label():
    lexicon = load_reference_data(REAL_DATA).lexicon
    for key in ("numbers", "hundred", "half", "ordinals", "slots", "food", "duration_units", "ongoing",
                "also", "only", "negation", "yes", "forms"):  # fmt: skip
        assert lexicon[key]
    assert lexicon["numbers"]["hi_deva"]["छह"] == 6
    assert "_meta" not in lexicon
    raw = json.loads((REAL_DATA / "lexicon.json").read_text(encoding="utf-8"))
    assert "not native-reviewed" in raw["_meta"]["review"]


@pytest.mark.parametrize("key", ["numbers", "negation", "yes", "slots", "food", "duration_units", "ongoing", "also",
                                 "only", "half", "ordinals", "hundred", "forms"])  # fmt: skip
def test_a_lexicon_missing_a_key_names_the_file(data_copy, key):
    _edit_json(data_copy / "lexicon.json", lambda d: d.pop(key))
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert "lexicon.json" in str(exc.value)
    assert key in str(exc.value)


def test_a_lexicon_word_list_must_be_non_empty_strings(data_copy):
    _edit_json(data_copy / "lexicon.json", lambda d: d.update({"negation": ["nahi", ""]}))
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert "lexicon.json" in str(exc.value)


def test_a_number_word_must_be_a_whole_number(data_copy):
    _edit_json(data_copy / "lexicon.json", lambda d: d["numbers"]["en"].update({"fiver": "five"}))
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert "lexicon.json" in str(exc.value)


def test_a_missing_lexicon_file_is_a_reference_data_error(data_copy):
    (data_copy / "lexicon.json").unlink()
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert "lexicon.json" in str(exc.value)


def test_missing_file_is_a_reference_data_error(data_copy):
    (data_copy / "shorthand.json").unlink()
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert "shorthand.json" in str(exc.value)


def test_get_reference_data_is_cached_per_directory():
    get_reference_data.cache_clear()
    first = get_reference_data(REAL_DATA)
    assert get_reference_data(REAL_DATA) is first
    assert get_reference_data(str(REAL_DATA)) is first


SETUP_PHRASE_IDS = {
    "rx_intro", "rb_sentence", "rb_sentence_ask", "rb_count_tablet_one", "rb_count_tablet_many",
    "rb_count_capsule_one", "rb_count_capsule_many", "rb_count_half", "rb_when_breakfast", "rb_when_lunch",
    "rb_when_dinner", "rb_when_bedtime", "rb_and", "rb_or", "rb_sos", "rb_food_AC", "rb_food_PC", "rb_days",
    "rb_one_day", "rb_ongoing", "rb_unmatched", "ask_brand", "ask_strength", "ask_form", "ask_pattern",
    "ask_dose", "ask_food", "ask_duration", "ask_unmatched_next", "ask_change_what", "reask_choice",
    "ack_got_it", "rx_summary", "rx_saved", "sos_explain", "dup_caution", "num_2", "num_3", "num_4",
    "unsupported_line", "ask_unsupported_next", "ask_fill_in", "rx_added", "rx_removed", "not_caught",
    "summary_hint", "voice_demo", "voice_failed", "reading_photo", "vision_failed",
}  # fmt: skip


def test_the_whole_setup_phrase_set_exists_in_both_languages():
    ref = load_reference_data(REAL_DATA)
    for lang in ("en", "hi"):
        assert set(ref.phrases[lang]) >= SETUP_PHRASE_IDS, sorted(SETUP_PHRASE_IDS - set(ref.phrases[lang]))


def test_the_hindi_phrases_stay_labelled_not_native_reviewed():
    meta = json.loads((REAL_DATA / "phrases_hi.json").read_text(encoding="utf-8"))["_meta"]
    assert meta["review"] == "not native-reviewed"


def test_slot_names_that_differ_between_languages_are_rejected(data_copy):
    _edit_json(data_copy / "phrases_hi.json", lambda d: d.update({"ask_strength": "कौन सी स्ट्रेंथ है: {choices}?"}))
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert exc.value.file == "phrases_hi.json"
    assert "ask_strength" in str(exc.value)
    assert "options" in str(exc.value) and "choices" in str(exc.value)


def test_a_hindi_phrase_with_an_extra_slot_is_rejected(data_copy):
    _edit_json(data_copy / "phrases_hi.json", lambda d: d.update({"ack_got_it": "{who} ठीक है।"}))
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert "ack_got_it" in str(exc.value)


# -- the Hindi purposes and the spoken-time words (plan 02.1-06) -------------------------------------------------


def test_the_hindi_purpose_list_covers_every_drugs_csv_purpose_and_is_labelled():
    ref = load_reference_data(REAL_DATA)
    needed = {drug.patient_purpose for drug in ref.drugs}
    assert needed <= set(ref.purposes), sorted(needed - set(ref.purposes))
    assert all(wording.strip() for wording in ref.purposes.values())
    raw = json.loads((REAL_DATA / "purposes_hi.json").read_text(encoding="utf-8"))
    assert "not native-reviewed" in raw["_meta"]["review"]


def test_a_hindi_purpose_for_a_purpose_no_medicine_has_names_the_file(data_copy):
    _edit_json(data_copy / "purposes_hi.json", lambda d: d["purposes"].update({"hair growth": "बाल"}))
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert "purposes_hi.json" in str(exc.value) and "hair growth" in str(exc.value)


def test_an_empty_hindi_purpose_wording_names_the_file(data_copy):
    _edit_json(data_copy / "purposes_hi.json", lambda d: d["purposes"].update({"acidity": "  "}))
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert "purposes_hi.json" in str(exc.value)


def test_a_missing_purposes_file_is_a_reference_data_error(data_copy):
    (data_copy / "purposes_hi.json").unlink()
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert "purposes_hi.json" in str(exc.value)


def test_the_clock_and_later_word_lists_load_and_are_validated(data_copy):
    lexicon = load_reference_data(REAL_DATA).lexicon
    assert "baje" in lexicon["clock"]["baje"] and "बजे" in lexicon["clock"]["baje"]
    assert {"sava", "paune", "am", "pm", "noon", "night", "filler"} <= set(lexicon["clock"])
    assert "baad mein" in lexicon["later"] and "अभी नहीं" in lexicon["later"]
    _edit_json(data_copy / "lexicon.json", lambda d: d["clock"].update({"baje": []}))
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert "lexicon.json" in str(exc.value) and "clock.baje" in str(exc.value)


def test_a_clock_group_with_a_missing_list_names_the_file(data_copy):
    _edit_json(data_copy / "lexicon.json", lambda d: d["clock"].pop("sava"))
    with pytest.raises(ReferenceDataError) as exc:
        load_reference_data(data_copy)
    assert "lexicon.json" in str(exc.value) and "clock" in str(exc.value)
