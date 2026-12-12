"""The committed demo assets are valid: pinned voice, demo audio, recorded fixtures and sample photos.

The voice and audio checks always run. The fixture and photo checks turn on by
themselves once the developer records them (Day-1 probe steps 1-3); until then
each one is skipped with the probe that has not been run yet named in the reason.
"""

import json
from pathlib import Path

import pytest
from PIL import Image

from app.refdata.loader import get_reference_data
from app.rx.demo_walk import demo_lines, dose_call_lines, setup_call_lines
from app.samples import HAND_WRITTEN_LABEL, SAMPLES, fixture_path, image_path, normalize_fixture
from app.voice import load_voice_config, speech_key

DATA = Path("data")
AUDIO = DATA / "audio"
MANIFEST = AUDIO / "manifest.json"
PROBES_MD = Path("docs/PROBES.md")  # not in the image: skip there
SAMPLE_IDS = [sid for sid, _label in SAMPLES]
DOCAI_PROBE = "the Document AI probe (scripts/probes/probe_docai.py)"
PHOTO_STEP = "the sample photos (prepare_samples.py)"
KEY_NAME = "api-subscription-key"


def fixed_phrases():
    ref = get_reference_data(DATA)
    return [
        (lang, pid, text)
        for lang in ("en", "hi")
        for pid, text in ref.phrases[lang].items()
        if "{" not in text and not pid.startswith("chat_")  # chat lines are text only (D-02): no mp3
    ]


# -- pinned voice and demo audio (always run) ------------------------------------


def test_voice_is_pinned():
    voice = load_voice_config(DATA)
    assert voice.pinned is True
    assert voice.pinned_at


PREGEN_STEP = "run scripts/pregen_audio.py with the key (plan 02-13)"
CALL_PHRASES = {"test_call", "test_call_end"}  # the Phase 1 call lines: their audio is committed and always checked


def _mp3_problems(phrases):
    """One line per fixed phrase whose committed mp3 is missing, empty, not an mp3 or not in the manifest."""
    voice = load_voice_config(DATA)
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    missing, broken = [], []
    for lang, phrase_id, text in phrases:
        key = speech_key(voice, lang, text)
        mp3 = AUDIO / f"{key}.mp3"
        if not mp3.is_file():
            missing.append(f"{lang}/{phrase_id}")
            continue
        head = mp3.read_bytes()[:3]
        if mp3.stat().st_size == 0 or not (head == b"ID3" or head[:1] == b"\xff"):
            broken.append(f"{mp3} does not look like an mp3")
        elif key not in manifest:
            broken.append(f"{key} ({lang}/{phrase_id}) is not listed in manifest.json")
    return missing, broken


def test_every_call_phrase_has_a_committed_mp3_named_by_the_pinned_voice():
    phrases = [p for p in fixed_phrases() if p[1] in CALL_PHRASES]
    assert {p[1] for p in phrases} == CALL_PHRASES, "the Phase 1 call phrases are missing"
    missing, broken = _mp3_problems(phrases)
    assert broken == []  # an mp3 that exists must be a real one and listed
    if missing:  # a reworded line has no audio until the dev regenerates it with a key; the app falls back to the browser voice
        pytest.skip(f"no mp3 yet for {', '.join(missing)}: {PREGEN_STEP}")


def test_every_other_fixed_phrase_has_a_committed_mp3_once_pregenerated():
    phrases = [p for p in fixed_phrases() if p[1] not in CALL_PHRASES]
    if not phrases:
        pytest.skip("no setup-flow phrases")
    missing, broken = _mp3_problems(phrases)
    assert broken == []  # an mp3 that exists must be a real one and listed
    if missing:
        pytest.skip(f"no mp3 yet for {', '.join(missing)}: {PREGEN_STEP}")


def test_every_demo_line_has_a_committed_mp3_once_pregenerated():
    """Every line of the scripted sample walk (read-backs, questions, summary) in en and hi, once pregenerated."""
    phrases = [(lang, "demo_line", text) for lang in ("en", "hi") for text in demo_lines(DATA, lang)]
    if not phrases:
        pytest.skip("no sample fixtures to walk")
    missing, broken = _mp3_problems(phrases)
    assert broken == []
    if missing:
        pytest.skip(f"no mp3 yet for {len(missing)} demo line(s): {PREGEN_STEP}")


def test_every_setup_call_line_has_a_committed_mp3_once_pregenerated():
    """Every line of the scripted setup call over the three samples in en and hi (plan 02.1-07), once pregenerated."""
    phrases = [(lang, "demo_line", text) for lang in ("en", "hi") for text in setup_call_lines(DATA, lang)]
    if not phrases:
        pytest.skip("no sample fixtures to walk")
    missing, broken = _mp3_problems(phrases)
    assert broken == []
    if missing:
        pytest.skip(f"no mp3 yet for {len(missing)} setup-call line(s): {PREGEN_STEP}")


def test_every_dose_call_line_has_a_committed_mp3_once_pregenerated():
    """Every line a dose call can say for the three samples (plan 03-08), in en and hi, once pregenerated.

    The greeting holds the patient's name and is not in the set; a judge hears it from a browser voice and sees it as a caption.
    """
    phrases = [(lang, "demo_line", text) for lang in ("en", "hi") for text in dose_call_lines(DATA, lang)]
    if not phrases:
        pytest.skip("no sample fixtures to walk")
    missing, broken = _mp3_problems(phrases)
    assert broken == []
    if missing:
        pytest.skip(f"no mp3 yet for {len(missing)} dose-call line(s): {PREGEN_STEP}")


def test_no_chat_line_has_a_committed_mp3():
    """D-02: a chat line is text only, so no manifest entry may carry a chat_ phrase text."""
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    ref = get_reference_data(DATA)
    chat_texts = {
        (lang, text) for lang in ("en", "hi") for pid, text in ref.phrases[lang].items() if pid.startswith("chat_")
    }
    spoken = {(entry["lang"], entry["text"]) for entry in manifest.values()}
    assert spoken.isdisjoint(chat_texts)


def test_the_manifest_describes_exactly_the_pinned_voice():
    voice = load_voice_config(DATA)
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    mp3s = {p.stem for p in AUDIO.glob("*.mp3")}
    assert set(manifest) == mp3s, "manifest.json and the mp3 files in data/audio disagree"
    for key, entry in manifest.items():
        lang = entry["lang"]
        assert entry["model"] == voice.model and entry["pace"] == voice.pace
        assert entry["speaker"] == voice.speakers[lang], f"{key} was made with a speaker that is not pinned"
        assert speech_key(voice, lang, entry["text"]) == key


def _committed_text_files():
    skip = {"runtime", "audio"}
    for path in DATA.rglob("*"):
        if path.is_file() and not (set(path.relative_to(DATA).parts) & skip):
            if path.suffix.lower() in {".json", ".csv", ".md", ".txt", ".html"}:
                yield path
    yield MANIFEST
    if PROBES_MD.is_file():
        yield PROBES_MD


def test_no_credential_header_name_in_committed_demo_files():
    offenders = [p for p in _committed_text_files() if KEY_NAME in p.read_text(encoding="utf-8", errors="ignore")]
    assert offenders == []


def test_no_key_assignment_in_committed_demo_files():
    for path in _committed_text_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        assert "SARVAM_API_KEY=" not in text.replace("SARVAM_API_KEY=\n", ""), path


# -- recorded fixtures and photos (turn on once recorded) ------------------------


@pytest.mark.parametrize("sample_id", SAMPLE_IDS)
def test_sample_fixture_is_valid_and_labelled(sample_id):
    path = fixture_path(DATA, sample_id)
    if not path.is_file():
        pytest.skip(f"no fixture for {sample_id}: run {DOCAI_PROBE}")
    fixture = json.loads(path.read_text(encoding="utf-8"))
    assert fixture["fixture_version"] == 1
    assert fixture["sample_id"] == sample_id
    kind = fixture["provenance"]["kind"]
    assert kind in ("recorded", "hand_written")
    view = normalize_fixture(fixture, sample_id)  # must not raise
    assert view.status in ("ok", "error")
    if kind == "hand_written":
        # D-16: a hand-written fixture is never passed off as recorded output.
        assert view.status == "ok"
        assert len(view.medicines) >= 1
        assert view.provenance.label == HAND_WRITTEN_LABEL
        assert fixture["provenance"].get("image_sha256") is None
    elif view.status == "ok":
        assert len(view.medicines) >= 1
    assert KEY_NAME not in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("sample_id", SAMPLE_IDS)
def test_sample_photo_is_exif_free_and_at_most_2000_px(sample_id):
    path = image_path(DATA, sample_id)
    if not path.is_file():
        pytest.skip(f"no photo for {sample_id}: make {PHOTO_STEP}")
    with Image.open(path) as img:
        assert len(img.getexif()) == 0, "photo still carries EXIF metadata"
        assert "exif" not in img.info
        assert max(img.size) <= 2000
