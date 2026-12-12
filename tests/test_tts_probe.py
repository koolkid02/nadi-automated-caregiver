"""The Bulbul audition probe and the pre-generation script, against a mock Bulbul.

No live calls: httpx.MockTransport plays Sarvam, the key is a fake string, and
every output goes to tmp_path (a copy of data/, never the real data/audio).
"""

import base64
import json
import shutil
from pathlib import Path

import httpx
import pytest

from app.refdata.loader import load_reference_data
from app.voice import load_voice_config, save_voice_config, speech_key
from scripts import pregen_audio
from scripts.probes import probe_tts

KEY = "test-key-123"
AUDIO = b"ID3test"


@pytest.fixture
def with_key(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", KEY)


@pytest.fixture
def data_dir(tmp_path):
    target = tmp_path / "data"
    shutil.copytree("data", target, ignore=shutil.ignore_patterns("samples", "audio", "runtime"))
    # These tests pin the pre-generation mechanics on the two Phase 1 call lines, so the growing setup-flow
    # phrase set (plan 02-04) does not change their counts. The real set is covered in test_demo_assets.
    for lang in ("en", "hi"):
        path = target / f"phrases_{lang}.json"
        phrases = json.loads(path.read_text(encoding="utf-8"))
        keep = {k: v for k, v in phrases.items() if k.startswith("_") or k in ("test_call", "test_call_end")}
        path.write_text(json.dumps(keep, ensure_ascii=False), encoding="utf-8")
    # The committed voice.json is pinned; these tests start from the never-pinned state.
    cfg = load_voice_config(target)
    save_voice_config(target, cfg.model_copy(update={"pinned": False, "pinned_at": None}))
    return target


def expected_count(data_dir):
    """How many mp3s a full run writes: the fixed phrases plus the demo lines (none in this trimmed data dir)."""
    fixed, demo = pregen_audio.generation_set(data_dir)
    return len(fixed) + len(demo)


@pytest.fixture
def probes_file(tmp_path):
    return tmp_path / "planning" / "01-PROBES.md"


class MockBulbul:
    def __init__(self, *, fail_speakers=()):
        self.requests: list[httpx.Request] = []
        self.fail_speakers = set(fail_speakers)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = json.loads(request.content)
        if body["speaker"] in self.fail_speakers:
            return httpx.Response(
                400,
                json={"error": {"message": f"Speaker {body['speaker']} is not valid. Valid: priya, ritu, shubh", "code": "bad_speaker"}},
            )
        return httpx.Response(200, json={"request_id": "r1", "audios": [base64.b64encode(AUDIO).decode()]})

    @property
    def transport(self):
        return httpx.MockTransport(self.handler)

    @property
    def speakers(self):
        return [json.loads(r.content)["speaker"] for r in self.requests]


def _probe(data_dir, tmp_path, probes_file, mock, *extra):
    return probe_tts.main(
        [
            "--data-dir", str(data_dir),
            "--out", str(tmp_path / "out"),
            "--probes-file", str(probes_file),
            *extra,
        ],
        transport=mock.transport,
    )


def _pregen(data_dir, probes_file, mock, *extra):
    return pregen_audio.main(
        ["--data-dir", str(data_dir), "--probes-file", str(probes_file), *extra],
        transport=mock.transport,
    )


# -- probe_tts ---------------------------------------------------------------


def test_probe_writes_twelve_mp3s_and_a_block_listing_each_speaker(data_dir, tmp_path, probes_file, with_key):
    mock = MockBulbul()
    assert _probe(data_dir, tmp_path, probes_file, mock) == 0

    files = sorted(p.name for p in (tmp_path / "out").glob("*.mp3"))
    assert len(files) == 12
    assert "en_priya_1.mp3" in files and "hi_ritu_2.mp3" in files and "hi_shubh_1.mp3" in files
    assert (tmp_path / "out" / "en_priya_1.mp3").read_bytes() == AUDIO
    assert len(mock.requests) == 12

    block = probes_file.read_text(encoding="utf-8")
    assert "<!-- probe:tts:start -->" in block and "<!-- probe:tts:end -->" in block
    for speaker in ("priya", "kavitha", "shubh", "ritu"):
        assert speaker in block
    assert "ok" in block and str(len(AUDIO)) in block
    assert "scripts/pregen_audio.py --speaker-en NAME --speaker-hi NAME" in block


def test_probe_uses_the_brand_sentence_and_the_test_call_line(data_dir, tmp_path, probes_file, with_key):
    mock = MockBulbul()
    _probe(data_dir, tmp_path, probes_file, mock)
    texts = {json.loads(r.content)["text"] for r in mock.requests}
    assert "Hi, I am Nadi. I am an automated call, and I am here to take care of you." in texts
    assert "Dolo 650: one tablet after breakfast and one after dinner, for 5 days." in texts
    assert "Dolo 650: नाश्ते के बाद एक गोली और रात के खाने के बाद एक गोली, 5 दिन तक।" in texts


def test_probe_records_a_400_and_keeps_going(data_dir, tmp_path, probes_file, with_key):
    mock = MockBulbul(fail_speakers={"kavitha"})
    assert _probe(data_dir, tmp_path, probes_file, mock) == 0

    out = tmp_path / "out"
    assert not list(out.glob("*kavitha*"))
    assert (out / "en_priya_1.mp3").exists() and (out / "en_shubh_2.mp3").exists() and (out / "hi_ritu_1.mp3").exists()
    block = probes_file.read_text(encoding="utf-8")
    assert "400" in block and "Speaker kavitha is not valid" in block


def test_probe_speaker_options_override_the_candidates(data_dir, tmp_path, probes_file, with_key):
    mock = MockBulbul()
    _probe(data_dir, tmp_path, probes_file, mock, "--langs", "en", "--speakers-en", "shubh")
    assert set(mock.speakers) == {"shubh"}
    assert len(mock.requests) == 2


def test_probe_without_a_key_exits_2(data_dir, tmp_path, probes_file, capsys):
    mock = MockBulbul()
    assert _probe(data_dir, tmp_path, probes_file, mock) == 2
    captured = capsys.readouterr()
    assert "SARVAM_API_KEY is not set" in captured.err
    assert "Sarvam key present: no" in captured.out
    assert mock.requests == []


def test_probe_never_prints_or_writes_the_key(data_dir, tmp_path, probes_file, with_key, capsys):
    _probe(data_dir, tmp_path, probes_file, MockBulbul())
    captured = capsys.readouterr()
    assert KEY not in captured.out and KEY not in captured.err
    assert "Sarvam key present: yes" in captured.out
    for path in [probes_file, *(tmp_path / "out").glob("*")]:
        assert KEY.encode() not in path.read_bytes()


# -- pregen_audio -------------------------------------------------------------


def test_pregen_pins_the_speakers_and_writes_one_mp3_per_phrase_per_language(data_dir, probes_file, with_key):
    mock = MockBulbul()
    assert _pregen(data_dir, probes_file, mock, "--speaker-en", "kavitha", "--speaker-hi", "ritu") == 0

    cfg = load_voice_config(data_dir)
    assert cfg.speakers == {"en": "kavitha", "hi": "ritu"}
    assert cfg.pinned is True and cfg.pinned_at

    audio = sorted((data_dir / "audio").glob("*.mp3"))
    assert len(audio) == expected_count(data_dir)
    manifest = json.loads((data_dir / "audio" / "manifest.json").read_text(encoding="utf-8"))
    assert {p.stem for p in audio} == set(manifest)
    for key, entry in manifest.items():
        assert set(entry) >= {"phrase_id", "lang", "text", "model", "speaker", "pace", "generated_at"}
        assert speech_key(cfg, entry["lang"], entry["text"]) == key
        assert entry["speaker"] == cfg.speakers[entry["lang"]]
    assert {e["phrase_id"] for e in manifest.values()} == {"test_call", "test_call_end"}
    assert {e["lang"] for e in manifest.values()} == {"en", "hi"}

    block = probes_file.read_text(encoding="utf-8")
    assert "<!-- probe:voice:start -->" in block
    assert "kavitha" in block and "bulbul:v3" in block


def test_second_run_makes_no_requests_and_force_regenerates(data_dir, probes_file, with_key):
    first = MockBulbul()
    _pregen(data_dir, probes_file, first, "--speaker-en", "priya", "--speaker-hi", "ritu")
    assert len(first.requests) == expected_count(data_dir)

    second = MockBulbul()
    assert _pregen(data_dir, probes_file, second) == 0
    assert second.requests == []

    third = MockBulbul()
    assert _pregen(data_dir, probes_file, third, "--force") == 0
    assert len(third.requests) == expected_count(data_dir)


def test_template_phrases_with_slots_are_skipped(data_dir, probes_file, with_key):
    for lang, text in (("en", "Take {medicine} now."), ("hi", "{medicine} अभी लीजिए।")):
        path = data_dir / f"phrases_{lang}.json"
        phrases = json.loads(path.read_text(encoding="utf-8"))
        phrases["dose_call"] = text
        path.write_text(json.dumps(phrases, ensure_ascii=False), encoding="utf-8")
    mock = MockBulbul()
    assert _pregen(data_dir, probes_file, mock) == 0
    assert len(mock.requests) == expected_count(data_dir)
    manifest = json.loads((data_dir / "audio" / "manifest.json").read_text(encoding="utf-8"))
    assert "dose_call" not in {e["phrase_id"] for e in manifest.values()}


def test_dry_run_lists_keys_without_a_key_or_a_request(data_dir, probes_file, capsys):
    mock = MockBulbul()
    before = (data_dir / "voice.json").read_text(encoding="utf-8")
    assert _pregen(data_dir, probes_file, mock, "--dry-run") == 0
    out = capsys.readouterr().out
    cfg = load_voice_config(data_dir)
    for lang in ("en", "hi"):
        for text in json.loads((data_dir / f"phrases_{lang}.json").read_text(encoding="utf-8")).values():
            if isinstance(text, str):
                assert speech_key(cfg, lang, text) in out
    assert out.count("missing") == expected_count(data_dir)
    assert mock.requests == []
    assert not (data_dir / "audio").exists() or not list((data_dir / "audio").glob("*.mp3"))
    assert (data_dir / "voice.json").read_text(encoding="utf-8") == before


def test_dry_run_marks_existing_files(data_dir, probes_file, with_key, capsys):
    _pregen(data_dir, probes_file, MockBulbul())
    capsys.readouterr()
    assert _pregen(data_dir, probes_file, MockBulbul(), "--dry-run") == 0
    out = capsys.readouterr().out
    assert out.count("exists") == expected_count(data_dir) and "missing" not in out


def test_choosing_the_default_speakers_still_pins_them(data_dir, probes_file, with_key):
    assert _pregen(data_dir, probes_file, MockBulbul(), "--speaker-en", "priya", "--speaker-hi", "ritu") == 0

    cfg = load_voice_config(data_dir)
    assert cfg.speakers == {"en": "priya", "hi": "ritu"}
    assert cfg.pinned is True and cfg.pinned_at


def test_dry_run_does_not_pin_the_speakers(data_dir, probes_file, capsys):
    assert _pregen(data_dir, probes_file, MockBulbul(), "--dry-run", "--speaker-en", "kavitha") == 0
    capsys.readouterr()
    cfg = load_voice_config(data_dir)
    assert cfg.speakers["en"] == "priya" and cfg.pinned is False


def test_the_demo_lines_are_generated_listed_and_keyed_like_the_app_looks_them_up(tmp_path, probes_file, with_key, capsys):
    # The full data dir (all phrases and the three sample fixtures), never the real data/audio.
    full = tmp_path / "full"
    shutil.copytree("data", full, ignore=shutil.ignore_patterns("audio", "runtime"))
    save_voice_config(full, load_voice_config(full).model_copy(update={"pinned": False, "pinned_at": None}))
    fixed, demo = pregen_audio.generation_set(full)
    assert demo, "the scripted walk produced no lines"
    assert {text for _, _, text in demo}.isdisjoint({text for _, _, text in fixed})

    assert _pregen(full, probes_file, MockBulbul(), "--dry-run") == 0
    out = capsys.readouterr().out
    assert f"{len(fixed)} fixed + {len(demo)} demo line(s) = {len(fixed) + len(demo)} total" in out
    cfg = load_voice_config(full)
    for lang, _, text in demo:
        assert speech_key(cfg, lang, text) in out

    mock = MockBulbul()
    assert _pregen(full, probes_file, mock) == 0
    assert len(mock.requests) == len({speech_key(cfg, lang, text) for lang, _, text in fixed + demo})
    manifest = json.loads((full / "audio" / "manifest.json").read_text(encoding="utf-8"))
    assert {e["phrase_id"] for e in manifest.values()} >= {"demo_line", "test_call"}
    for key, entry in manifest.items():
        assert speech_key(cfg, entry["lang"], entry["text"]) == key
    assert len(list((full / "audio").glob("*.mp3"))) == len(manifest)


def test_the_dry_run_generation_set_has_no_chat_phrase_and_every_setup_call_line(tmp_path):
    from app.rx.demo_walk import setup_call_lines

    full = tmp_path / "full"
    shutil.copytree("data", full, ignore=shutil.ignore_patterns("audio", "runtime"))
    fixed, demo = pregen_audio.generation_set(full)
    assert not [p for p in fixed + demo if p[1].startswith("chat_")], "a chat_ phrase is queued for Bulbul (D-02)"
    ref = load_reference_data(full)
    chat_texts = {(lang, t) for lang in ("en", "hi") for pid, t in ref.phrases[lang].items() if pid.startswith("chat_")}
    assert chat_texts.isdisjoint({(lang, text) for lang, _, text in fixed + demo})
    queued = {(lang, text) for lang, _, text in fixed + demo}
    for lang in ("en", "hi"):
        for text in setup_call_lines(full, lang):
            assert (lang, text) in queued, f"setup-call line not queued: {lang} {text!r}"
    assert len(demo) == len({(lang, text) for lang, _, text in demo})


PHASE3_SLOT_FREE = (
    "dose_taken",
    "dose_taken_night",
    "dose_not_yet",
    "dose_not_yet_final",
    "dose_ask_again",
    "dose_tap_hint",
    "call_warning",
    "dose_confirm_taken",
)


def test_the_dry_run_generation_set_has_every_dose_call_line_and_the_nine_slot_free_phase3_phrases(tmp_path):
    from app.rx.demo_walk import dose_call_lines

    full = tmp_path / "full"
    shutil.copytree("data", full, ignore=shutil.ignore_patterns("audio", "runtime"))
    fixed, demo = pregen_audio.generation_set(full)
    queued = {(lang, text) for lang, _, text in fixed + demo}
    ref = load_reference_data(full)
    for lang in ("en", "hi"):
        lines = dose_call_lines(full, lang)
        assert lines
        for text in lines:
            assert (lang, text) in queued, f"dose-call line not queued: {lang} {text!r}"
        for phrase_id in PHASE3_SLOT_FREE:
            assert (lang, ref.phrases[lang][phrase_id]) in {(l, t) for l, _, t in fixed}, f"{lang} {phrase_id} is not a fixed phrase"
    assert not [p for p in fixed + demo if p[1].startswith("chat_")]
    assert len(demo) == len({(lang, text) for lang, _, text in demo})  # each text once


def test_the_dry_run_reports_how_many_lines_still_need_audio(tmp_path, probes_file, capsys):
    full = tmp_path / "full"
    shutil.copytree("data", full, ignore=shutil.ignore_patterns("audio", "runtime"))
    fixed, demo = pregen_audio.generation_set(full)
    assert _pregen(full, probes_file, MockBulbul(), "--dry-run") == 0
    out = capsys.readouterr().out
    assert f"Not yet generated: {len(fixed) + len(demo)} of {len(fixed) + len(demo)}" in out  # no audio dir in the copy
    assert " en, " in out.split("Not yet generated:")[1].splitlines()[0]


def test_pregen_without_a_key_exits_2(data_dir, probes_file, capsys):
    mock = MockBulbul()
    assert _pregen(data_dir, probes_file, mock) == 2
    captured = capsys.readouterr()
    assert "SARVAM_API_KEY is not set" in captured.err
    assert "Sarvam key present: no" in captured.out
    assert mock.requests == []
    assert not (data_dir / "audio").exists()


def test_pregen_never_prints_or_writes_the_key(data_dir, probes_file, with_key, capsys):
    _pregen(data_dir, probes_file, MockBulbul(), "--speaker-en", "priya")
    captured = capsys.readouterr()
    assert KEY not in captured.out and KEY not in captured.err
    for path in [probes_file, *data_dir.glob("audio/*"), data_dir / "voice.json"]:
        assert KEY.encode() not in path.read_bytes()


def test_unreferenced_mp3s_are_reported_as_stale(data_dir, probes_file, with_key, capsys):
    (data_dir / "audio").mkdir()
    (data_dir / "audio" / "0123456789abcdef.mp3").write_bytes(b"old")
    assert _pregen(data_dir, probes_file, MockBulbul()) == 0
    out = capsys.readouterr().out
    assert "0123456789abcdef.mp3" in out and "stale (safe to delete)" in out


def test_a_failed_phrase_is_reported_and_exits_nonzero(data_dir, probes_file, with_key, capsys):
    mock = MockBulbul(fail_speakers={"priya"})
    assert _pregen(data_dir, probes_file, mock) == 1
    out = capsys.readouterr().out
    assert "failed" in out
    manifest = json.loads((data_dir / "audio" / "manifest.json").read_text(encoding="utf-8"))
    assert {e["lang"] for e in manifest.values()} == {"hi"}
