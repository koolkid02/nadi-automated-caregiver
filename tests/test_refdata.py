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
        assert set(ref.phrases[lang]) == {"test_call", "test_call_end"}
    assert ref.drugs_by_brand["dolo 650"].generic_ingredients == "paracetamol 650 mg"
    assert "patterns" in ref.shorthand
    assert set(ref.intents) == {"en", "hi"}
    assert set(ref.intents["en"]) == set(ref.intents["hi"]) == {
        "ack", "yes", "no", "taken", "not_yet", "repeat", "which_one", "stop_calls",
    }
    assert set(ref.warning_words["categories"]) >= {"breathing", "chest_pain"}


def test_phrase_lookup():
    ref = load_reference_data(REAL_DATA)
    assert phrase(ref, "en", "test_call") == "Hello, this is Nadi. This is a test call."
    assert "टेस्ट कॉल" in phrase(ref, "hi", "test_call")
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
