"""Load and validate every reference data file in one place.

Reads drugs.csv, sound_alike.csv, shorthand.json, phrases_{en,hi}.json,
warning_words.json, intents_{en,hi}.json, lexicon.json and purposes_hi.json. Any problem raises
`ReferenceDataError` naming the file, so a bad edit fails loudly at startup or in
a test, never as a silent gap during a call. Keys starting with "_" (such as
"_meta") are ignored everywhere.
"""

import csv
import functools
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

LANGUAGES = ("en", "hi")
_SLOT = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
DRUG_COLUMNS = (
    "brand",
    "generic_ingredients",
    "strength",
    "form",
    "patient_purpose",
    "sensitivity",
    "source",
    "verified_by",
)
SOUND_ALIKE_COLUMNS = ("brand_a", "brand_b", "kind", "note", "source")


class ReferenceDataError(Exception):
    def __init__(self, file: str, reason: str) -> None:
        super().__init__(f"{file}: {reason}")
        self.file = file
        self.reason = reason


class Drug(BaseModel):
    brand: str
    generic_ingredients: str
    strength: str
    form: str
    patient_purpose: str
    sensitivity: str
    source: str
    verified_by: str = ""


class SoundAlikePair(BaseModel):
    brand_a: str
    brand_b: str
    kind: str
    note: str
    source: str


@dataclass(frozen=True)
class ReferenceData:
    drugs: tuple[Drug, ...]
    drugs_by_brand: dict[str, Drug]  # lowercased brand -> Drug
    sound_alike: tuple[SoundAlikePair, ...]
    shorthand: dict[str, Any]
    phrases: dict[str, dict[str, str]]  # lang -> {phrase id: text}
    warning_words: dict[str, Any]
    intents: dict[str, dict[str, list[str]]]  # lang -> {intent: [phrases]}
    lexicon: dict[str, Any]  # number, time-of-day, food, duration, yes and no words (data/lexicon.json)
    purposes: dict[str, str]  # drugs.csv patient_purpose -> Hindi wording, not native-reviewed (data/purposes_hi.json)


def _visible(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if not k.startswith("_")}


def _read_json(data_dir: Path, name: str) -> dict[str, Any]:
    path = data_dir / name
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ReferenceDataError(name, "file not found") from None
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ReferenceDataError(name, f"cannot read as UTF-8 JSON ({exc})") from None
    if not isinstance(data, dict):
        raise ReferenceDataError(name, "top level must be a JSON object")
    return data


def _read_csv(data_dir: Path, name: str, columns: tuple[str, ...]) -> list[dict[str, str]]:
    path = data_dir / name
    try:
        with path.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            if tuple(reader.fieldnames or ()) != columns:
                raise ReferenceDataError(
                    name, f"header must be exactly {','.join(columns)} (found {','.join(reader.fieldnames or ())})"
                )
            rows = list(reader)
    except FileNotFoundError:
        raise ReferenceDataError(name, "file not found") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise ReferenceDataError(name, f"cannot read as UTF-8 CSV ({exc})") from None
    for number, row in enumerate(rows, start=2):
        if None in row or any(value is None for value in row.values()):
            raise ReferenceDataError(name, f"line {number} has the wrong number of columns")
    return rows


def _load_drugs(data_dir: Path) -> tuple[tuple[Drug, ...], dict[str, Drug]]:
    drugs: list[Drug] = []
    by_brand: dict[str, Drug] = {}
    for row in _read_csv(data_dir, "drugs.csv", DRUG_COLUMNS):
        try:
            drug = Drug(**row)
        except ValidationError as exc:
            raise ReferenceDataError("drugs.csv", f"invalid row {row.get('brand')!r}: {exc.errors()[0]['msg']}") from None
        if not drug.brand.strip():
            raise ReferenceDataError("drugs.csv", "a row has an empty brand")
        key = drug.brand.strip().lower()
        if key in by_brand:
            raise ReferenceDataError("drugs.csv", f"duplicate brand {drug.brand!r}")
        by_brand[key] = drug
        drugs.append(drug)
    return tuple(drugs), by_brand


def _load_sound_alike(data_dir: Path, by_brand: dict[str, Drug]) -> tuple[SoundAlikePair, ...]:
    pairs: list[SoundAlikePair] = []
    for row in _read_csv(data_dir, "sound_alike.csv", SOUND_ALIKE_COLUMNS):
        try:
            pair = SoundAlikePair(**row)
        except ValidationError as exc:
            raise ReferenceDataError("sound_alike.csv", f"invalid row: {exc.errors()[0]['msg']}") from None
        for brand in (pair.brand_a, pair.brand_b):
            if brand.strip().lower() not in by_brand:
                raise ReferenceDataError("sound_alike.csv", f"brand {brand!r} is not in drugs.csv")
        pairs.append(pair)
    return tuple(pairs)


def _load_phrases(data_dir: Path) -> dict[str, dict[str, str]]:
    phrases: dict[str, dict[str, str]] = {}
    for lang in LANGUAGES:
        name = f"phrases_{lang}.json"
        entries = _visible(_read_json(data_dir, name))
        for phrase_id, text in entries.items():
            if not isinstance(text, str) or not text.strip():
                raise ReferenceDataError(name, f"phrase {phrase_id!r} must be a non-empty string")
        phrases[lang] = dict(entries)
    reference_ids = set(phrases[LANGUAGES[0]])
    for lang in LANGUAGES[1:]:
        ids = set(phrases[lang])
        if ids != reference_ids:
            missing = sorted(reference_ids - ids)
            extra = sorted(ids - reference_ids)
            raise ReferenceDataError(
                f"phrases_{lang}.json",
                f"phrase ids differ from phrases_{LANGUAGES[0]}.json (missing {missing}, extra {extra})",
            )
        # The same {slot} names in every language, so one filler works for all (threat T-02-08).
        for phrase_id, text in phrases[lang].items():
            expected = set(_SLOT.findall(phrases[LANGUAGES[0]][phrase_id]))
            found = set(_SLOT.findall(text))
            if found != expected:
                raise ReferenceDataError(
                    f"phrases_{lang}.json",
                    f"phrase {phrase_id!r} has slots {sorted(found)} but phrases_{LANGUAGES[0]}.json has {sorted(expected)}",
                )
    return phrases


def _load_warning_words(data_dir: Path) -> dict[str, Any]:
    name = "warning_words.json"
    data = _read_json(data_dir, name)
    categories = data.get("categories")
    if not isinstance(categories, dict) or not categories:
        raise ReferenceDataError(name, "needs a non-empty 'categories' object")
    cleaned: dict[str, dict[str, list[str]]] = {}
    for category, by_lang in _visible(categories).items():
        if not isinstance(by_lang, dict) or set(by_lang) != set(LANGUAGES):
            raise ReferenceDataError(name, f"category {category!r} must have exactly the languages {list(LANGUAGES)}")
        for lang, words in by_lang.items():
            if not isinstance(words, list) or not words or not all(isinstance(w, str) and w.strip() for w in words):
                raise ReferenceDataError(name, f"category {category!r} [{lang}] must be a non-empty list of strings")
        cleaned[category] = {lang: list(by_lang[lang]) for lang in LANGUAGES}
    return {**data, "categories": cleaned}


def _load_intents(data_dir: Path) -> dict[str, dict[str, list[str]]]:
    intents: dict[str, dict[str, list[str]]] = {}
    for lang in LANGUAGES:
        name = f"intents_{lang}.json"
        block = _read_json(data_dir, name).get("intents")
        if not isinstance(block, dict) or not block:
            raise ReferenceDataError(name, "needs a non-empty 'intents' object")
        entries = _visible(block)
        for intent, words in entries.items():
            if not isinstance(words, list) or not words or not all(isinstance(w, str) and w.strip() for w in words):
                raise ReferenceDataError(name, f"intent {intent!r} must be a non-empty list of strings")
        intents[lang] = {k: list(v) for k, v in entries.items()}
    reference = set(intents[LANGUAGES[0]])
    for lang in LANGUAGES[1:]:
        names = set(intents[lang])
        if names != reference:
            raise ReferenceDataError(
                f"intents_{lang}.json",
                f"intent names differ from intents_{LANGUAGES[0]}.json "
                f"(missing {sorted(reference - names)}, extra {sorted(names - reference)})",
            )
    return intents


LEXICON_KEYS = (
    "numbers", "hundred", "half", "ordinals", "slots", "food", "duration_units",
    "ongoing", "also", "only", "negation", "yes", "forms",
)  # fmt: skip
_LEXICON_NUMBER_GROUPS = ("en", "hi_latin", "hi_deva")
CLOCK_KEYS = (
    "baje", "sava", "paune", "half_past", "quarter_past", "quarter_to", "am", "noon", "pm", "night", "filler",
)  # fmt: skip


def _word_list(name: str, where: str, words: Any) -> list[str]:
    if not isinstance(words, list) or not words or not all(isinstance(w, str) and w.strip() for w in words):
        raise ReferenceDataError(name, f"{where} must be a non-empty list of strings")
    return list(words)


def _load_lexicon(data_dir: Path) -> dict[str, Any]:
    name = "lexicon.json"
    data = _visible(_read_json(data_dir, name))
    for key in LEXICON_KEYS:
        if key not in data:
            raise ReferenceDataError(name, f"missing key {key!r}")
    numbers = data["numbers"]
    if not isinstance(numbers, dict) or not all(group in numbers for group in _LEXICON_NUMBER_GROUPS):
        raise ReferenceDataError(name, f"'numbers' needs the groups {list(_LEXICON_NUMBER_GROUPS)}")
    for group in _LEXICON_NUMBER_GROUPS:
        words = numbers[group]
        if not isinstance(words, dict) or not words:
            raise ReferenceDataError(name, f"numbers.{group} must be a non-empty object of word: number")
        for word, value in words.items():
            if not word.strip() or isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 99:
                raise ReferenceDataError(name, f"numbers.{group}.{word!r} must be a whole number from 0 to 99")
    cleaned: dict[str, Any] = {"numbers": {group: dict(numbers[group]) for group in _LEXICON_NUMBER_GROUPS}}
    for key in ("hundred", "ongoing", "also", "only", "negation", "yes"):
        cleaned[key] = _word_list(name, key, data[key])
    for key in ("half", "ordinals", "slots", "food", "duration_units", "forms"):
        block = data[key]
        if not isinstance(block, dict) or not block:
            raise ReferenceDataError(name, f"{key!r} must be a non-empty object of value: [words]")
        cleaned[key] = {str(value): _word_list(name, f"{key}.{value}", words) for value, words in block.items()}
    for key in ("units", "connectors", "gap", "negation_before", "negation_after", "stop", "saadhe", "later"):  # optional
        if key in data:
            cleaned[key] = _word_list(name, key, data[key])
    if "clock" in data:  # the spoken-time words (plan 02.1-06): a group of word lists, every one required
        clock = data["clock"]
        if not isinstance(clock, dict) or set(clock) != set(CLOCK_KEYS):
            raise ReferenceDataError(name, f"'clock' needs exactly the lists {list(CLOCK_KEYS)}")
        cleaned["clock"] = {key: _word_list(name, f"clock.{key}", clock[key]) for key in CLOCK_KEYS}
    for key, block in data.items():
        cleaned.setdefault(key, block)
    return cleaned


def _load_purposes(data_dir: Path, drugs: tuple[Drug, ...]) -> dict[str, str]:
    """data/purposes_hi.json: every key is a patient_purpose that drugs.csv has and every wording is non-empty.

    A purpose with no wording is allowed (the setup call then says "as advised by your doctor"); a wording for a
    purpose no medicine has is a mistake and fails startup, so an edit to drugs.csv never leaves a stale entry.
    """
    name = "purposes_hi.json"
    block = _read_json(data_dir, name).get("purposes")
    if not isinstance(block, dict) or not block:
        raise ReferenceDataError(name, "needs a non-empty 'purposes' object")
    known = {drug.patient_purpose for drug in drugs}
    for purpose, wording in _visible(block).items():
        if purpose not in known:
            raise ReferenceDataError(name, f"purpose {purpose!r} is not a patient_purpose in drugs.csv")
        if not isinstance(wording, str) or not wording.strip():
            raise ReferenceDataError(name, f"purpose {purpose!r} needs a non-empty Hindi wording")
    return {purpose: wording for purpose, wording in _visible(block).items()}


def load_reference_data(data_dir: Path | str) -> ReferenceData:
    data_dir = Path(data_dir)
    drugs, by_brand = _load_drugs(data_dir)
    return ReferenceData(
        drugs=drugs,
        drugs_by_brand=by_brand,
        sound_alike=_load_sound_alike(data_dir, by_brand),
        shorthand=_read_json(data_dir, "shorthand.json"),
        phrases=_load_phrases(data_dir),
        warning_words=_load_warning_words(data_dir),
        intents=_load_intents(data_dir),
        lexicon=_load_lexicon(data_dir),
        purposes=_load_purposes(data_dir, drugs),
    )


@functools.lru_cache(maxsize=8)
def _cached(resolved_dir: str) -> ReferenceData:
    return load_reference_data(Path(resolved_dir))


def get_reference_data(data_dir: Path | str) -> ReferenceData:
    """Load once per directory; the same object comes back on later calls."""
    return _cached(str(Path(data_dir).resolve()))


get_reference_data.cache_clear = _cached.cache_clear  # type: ignore[attr-defined]


def phrase(ref: ReferenceData, lang: str, phrase_id: str) -> str:
    """Return Nadi's spoken line; KeyError for an unknown language or phrase id."""
    return ref.phrases[lang][phrase_id]
