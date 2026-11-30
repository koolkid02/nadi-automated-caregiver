"""scripts/eval.py: percentile, scorers, sections and the report shape, all without a network (plan 04-01)."""

import json
from pathlib import Path

import pytest

import scripts.eval as eval_script
from app.refdata.loader import get_reference_data

ROOT = Path(__file__).resolve().parents[1]
SET_FILE = ROOT / "data" / "eval" / "setup_utterances.json"


@pytest.fixture(scope="module")
def ref():
    return get_reference_data(ROOT / "data")


@pytest.fixture(scope="module")
def entries():
    return json.loads(SET_FILE.read_text(encoding="utf-8"))["utterances"]


def test_percentile_is_nearest_rank():
    values = [10, 20, 30, 40, 50]
    assert eval_script.percentile(values, 50) == 30
    assert eval_script.percentile(values, 95) == 50
    assert eval_script.percentile([7], 95) == 7
    assert eval_script.percentile([], 50) is None
    assert eval_script.percentile([50, 10, 30], 50) == 30  # order does not matter


def test_run_intents_reads_the_whole_committed_set(ref, entries):
    result = eval_script.run_intents(entries, ref)
    assert result.n == len(entries)
    assert result.n_en + result.n_hi == result.n
    assert result.n_safety == sum(e["group"] == "safety" for e in entries)
    assert result.acc_safety == 1.0
    assert result.acc >= eval_script.FLOOR_OVERALL


def test_run_intents_lists_a_miss_with_its_label(ref):
    entry = {
        "id": "x1", "lang": "en", "script": "latin", "group": "yes_no",
        "ctx": {"awaiting": "confirm", "field": None, "options": [{"id": "correct", "label": "Correct"}]},
        "text": "yes", "expect": {"intent": "no"},
    }  # fmt: skip
    result = eval_script.run_intents([entry], ref)
    assert result.n == 1 and result.acc == 0.0
    assert result.misses[0]["id"] == "x1" and result.misses[0]["expected"] == {"intent": "no"}


def test_the_intent_section_is_headed_counted_and_labelled(ref, entries):
    section = eval_script.intents_section(eval_script.run_intents(entries, ref))
    assert section.title == "EVAL-02 intents (deterministic)"
    assert section.ok
    n_line = next(line for line in section.lines if line.startswith("n="))
    assert f"n={len(entries)} " in n_line
    for part in ("en=", "hi=", "safety="):
        assert part in n_line
    text = "\n".join(section.lines)
    assert "written by the parser's author" in text
    assert "not native-reviewed" in text
    assert "regression guard" in text
    assert "floor" in text


def test_the_intent_section_fails_when_safety_is_not_perfect(ref):
    result = eval_script.IntentResult(10, 5, 5, 4, 0.95, 0.95, 0.95, 0.75, [])
    assert not eval_script.intents_section(result).ok


def test_main_writes_the_markdown_shape(tmp_path, capsys):
    target = tmp_path / "out" / "RESULTS.md"
    assert eval_script.main(["--skip-tests", "--write", str(target)]) == 0
    lines = target.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# Nadi eval results"
    assert lines[1].startswith("mode: no-key")
    assert lines[2].startswith("date: ") and lines[2].endswith(" IST")
    printed = capsys.readouterr().out
    assert printed.startswith("mode: no-key")
    assert "## EVAL-02 intents (deterministic)" in printed


def test_live_without_a_key_is_refused_and_writes_nothing(tmp_path, capsys):
    target = tmp_path / "RESULTS.md"
    assert eval_script.main(["--live", "--write", str(target)]) == 2
    assert "key is not set" in capsys.readouterr().out
    assert not target.exists()


# -- EVAL-01: the truth file, the comparison rules and the scorer --------------------------------------------------------

FIELD_NAMES = ("brand", "strength", "form", "dose_count", "pattern", "food", "duration_days")


def test_the_truth_file_lists_nine_medicines_from_the_sample_sheets():
    truth = eval_script.load_truth()
    assert "SAMPLE_SCRIPTS.md" in truth["source"]
    assert set(truth["samples"]) == {"printed", "neat", "messy"}
    meds = [m for s in truth["samples"].values() for m in s["medicines"]]
    assert len(meds) == 9
    assert all(tuple(m) == FIELD_NAMES for m in meds)
    assert all(len(s["medicines"]) == 3 for s in truth["samples"].values())
    assert all(m["dose_count"] == 1 for m in meds)


@pytest.mark.parametrize(
    "name,got,want",
    [
        ("brand", "Tab. Dolo650", "Dolo 650"),
        ("brand", "Pan-D", "Pan D"),
        ("strength", "40 mg", "40"),
        ("strength", 650, "650"),
        ("form", " Tablet ", "tablet"),
        ("dose_count", "1", 1),
        ("pattern", "OD", "1-0-0"),
        ("pattern", "BD", "1-0-1"),
        ("pattern", "HS", "0-0-0-1"),
        ("pattern", "0-0-1", "0 - 0 - 1"),
        ("pattern", "SOS", "SOS"),
        ("food", "after food", "PC"),
        ("food", "AC", "AC"),
        ("duration_days", "x 5 days", 5),
        ("duration_days", 30, "30"),
        ("duration_days", "ongoing", "ongoing"),
    ],
)
def test_the_comparison_rules_treat_equal_readings_as_equal(ref, name, got, want):
    assert eval_script.canon(name, got, ref.shorthand) == eval_script.canon(name, want, ref.shorthand)
    assert eval_script.canon(name, got, ref.shorthand) is not None


@pytest.mark.parametrize(
    "name,got,want",
    [
        ("brand", "Glucomet 500", "Glycomet 500"),
        ("strength", "500", "650"),
        ("pattern", "1-0-1", "1-1-1"),
        ("pattern", "HS", "0-0-1"),
        ("food", "AC", "PC"),
        ("duration_days", 5, 7),
    ],
)
def test_the_comparison_rules_keep_different_values_apart(ref, name, got, want):
    assert eval_script.canon(name, got, ref.shorthand) != eval_script.canon(name, want, ref.shorthand)


def test_a_food_of_none_and_an_empty_value_both_count_as_no_value(ref):
    assert eval_script.canon("food", "none", ref.shorthand) is None
    assert eval_script.canon("strength", "  ", ref.shorthand) is None
    assert eval_script.canon("duration_days", None, ref.shorthand) is None


@pytest.fixture(scope="module")
def extraction(ref):
    return eval_script.score_extraction(eval_script.fixture_samples(), eval_script.load_truth(), ref)


def test_the_committed_fixtures_are_scored_from_their_own_provenance(extraction):
    assert extraction.source_kinds == ["hand_written"]
    section = eval_script.extraction_section(extraction)
    text = "\n".join(section.lines)
    assert "hand-written fixtures" in text and "not Sarvam Document AI output" in text
    assert "simulated caregiver" in text and "speech step itself is not measured" in text


def test_extraction_counts_every_truth_field_once(extraction):
    before, after, total = extraction.totals
    stated = 9 * 7 - extraction.not_written
    assert total == stated
    assert extraction.not_written == 6
    assert all(extraction.before[f][1] == extraction.after[f][1] for f in FIELD_NAMES)
    assert before <= after <= total
    assert before < total  # the hand-written Glucomet misreading is a real wrong field before confirmation


def test_the_simulated_caregiver_fixes_a_misread_brand_that_was_asked(extraction):
    assert extraction.before["brand"][0] < extraction.before["brand"][1]
    assert extraction.after["brand"][0] == extraction.after["brand"][1]
    assert extraction.silent_errors == []  # a wrong field that no question covered would show here
    assert extraction.questions["neat"] >= 1


def test_a_wrong_field_that_was_never_asked_is_counted_as_a_silent_error(ref):
    truth = eval_script.load_truth()
    fixture = eval_script.fixture_samples()[0]
    card = fixture.cards[0]
    card.fields["duration_days"] = card.fields["duration_days"].model_copy(update={"value": 7, "confidence": 0.99})
    result = eval_script.score_extraction([fixture], truth, ref)
    assert result.before["duration_days"][0] < result.before["duration_days"][1]
    assert "printed m1 duration_days" in result.silent_errors
    assert result.after["duration_days"][0] < result.after["duration_days"][1]  # and nothing fixed it


def test_a_missing_medicine_is_wrong_not_skipped(ref):
    truth = eval_script.load_truth()
    fixture = eval_script.fixture_samples()[0]
    fixture.cards.pop()
    result = eval_script.score_extraction([fixture], truth, ref)
    assert any("medicines read" in p for p in result.problems)
    assert not eval_script.extraction_section(result).ok
    assert result.before["brand"][1] == 3


# -- EVAL-03: matcher table and the pytest-backed lines ---------------------------------------------------------------


def test_the_matcher_negative_file_matches_the_matcher_test_lists():
    negatives = eval_script.load_negatives()
    assert len(negatives["brands_not_on_the_list"]) == 15
    assert len(negatives["generic_names"]) == 6
    assert negatives["never_exact"] == ["Dulo 650"]


def test_the_matcher_section_passes_and_prints_k_over_k(ref):
    section = eval_script.matcher_section(ref, eval_script.load_negatives(), skip=True)
    assert section.title == "EVAL-03 drug matcher negative set"
    assert section.ok
    text = "\n".join(section.lines)
    assert "15/15" in text and "6/6" in text and "1/1" in text
    pairs = len(ref.sound_alike)
    assert f"{2 * pairs}/{2 * pairs}" in text
    assert "not run (--skip-tests)" in text


def test_the_matcher_section_fails_and_names_a_name_that_is_matched(ref):
    negatives = {**eval_script.load_negatives(), "brands_not_on_the_list": ["Dolo 650"]}
    section = eval_script.matcher_section(ref, negatives, skip=True)
    assert not section.ok
    assert any(line.startswith("FAILED: 'Dolo 650'") for line in section.lines)


def test_parse_pytest_summary_reads_the_last_summary_line():
    ok = eval_script.parse_pytest_summary("356 passed in 3.2s")
    assert (ok.passed, ok.failed, ok.seconds, ok.parsed) == (356, 0, 3.2, True)
    bad = eval_script.parse_pytest_summary("noise\n=== 2 failed, 354 passed in 4s ===\n")
    assert (bad.passed, bad.failed, bad.parsed) == (354, 2, True)
    assert eval_script.parse_pytest_summary("7 passed, 1 warning in 0.16s").passed == 7


def test_text_with_no_summary_is_unparsed_and_a_failure():
    run = eval_script.parse_pytest_summary("collected nothing, no tests ran")
    assert not run.parsed and not run.ok
    assert not eval_script.parse_pytest_summary("no tests ran in 0.01s").ok


def test_the_schedule_tests_section_uses_the_runner_and_reports_it():
    calls = []

    def runner(paths):
        calls.append(paths)
        return eval_script.TestRun(passed=315, failed=0, seconds=0.2, parsed=True)

    section = eval_script.tests_section(False, runner)
    assert section.title == "EVAL-03 schedule tests" and section.ok
    assert calls == [eval_script.SCHEDULE_TESTS]
    assert "passed 315, failed 0" in section.lines[0]


def test_a_failing_or_unreadable_test_run_fails_the_section():
    assert not eval_script.tests_section(False, lambda paths: eval_script.TestRun(passed=3, failed=1, parsed=True)).ok
    assert not eval_script.tests_section(False, lambda paths: eval_script.TestRun()).ok
    assert not eval_script.tests_section(
        False, lambda paths: eval_script.TestRun(passed=3, parsed=True, returncode=1)
    ).ok


def test_skip_tests_runs_no_subprocess(monkeypatch):
    def boom(paths):
        raise AssertionError("pytest must not run under --skip-tests")

    monkeypatch.setattr(eval_script, "run_pytest", boom)
    section = eval_script.tests_section(True)
    assert section.ok and "not run (--skip-tests)" in section.lines[0]


def test_main_prints_the_six_sections_in_order_and_marks_the_live_ones_not_run(capsys):
    assert eval_script.main(["--skip-tests"]) == 0
    printed = capsys.readouterr().out
    heads = [line for line in printed.splitlines() if line.startswith("## EVAL-")]
    assert heads == [
        "## EVAL-01 extraction accuracy before and after confirmation",
        "## EVAL-02 intents (deterministic)",
        "## EVAL-02 intents (LLM fallback)",
        "## EVAL-03 schedule tests",
        "## EVAL-03 drug matcher negative set",
        "## EVAL-04 latency (live path)",
    ]
    assert printed.count("not run: needs --live and a key") == 2


def test_main_exits_1_when_a_deterministic_section_fails(monkeypatch):
    monkeypatch.setattr(eval_script, "tests_section", lambda skip: eval_script.Section("EVAL-03 schedule tests", ["x"], False))
    assert eval_script.main(["--skip-tests"]) == 1


# -- EVAL-02 fallback and EVAL-04 latency, with fakes and no network ---------------------------------------------------

import asyncio  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from app.rx.utterance import parse  # noqa: E402

FALLBACK_FILE = ROOT / "data" / "eval" / "fallback_utterances.json"
DUMMY_KEY = "dummy-eval-key-0123456789"


@pytest.fixture(scope="module")
def fb_entries():
    return eval_script.load_fallback_entries()


def test_the_fallback_set_is_a_real_hold_out_of_the_deterministic_parser(ref, fb_entries):
    meta = json.loads(FALLBACK_FILE.read_text(encoding="utf-8"))["_meta"]
    assert "not native-reviewed" in meta["review"] and "author-written" in meta["review"]
    assert len(fb_entries) >= 15
    assert sum(e["lang"] == "hi" for e in fb_entries) >= 6
    assert sum(e["expect"]["intent"] == "unclear" for e in fb_entries) >= 4
    assert len({e["id"] for e in fb_entries}) == len(fb_entries)
    for entry in fb_entries:
        parsed = parse(entry["text"], eval_script.parse_ctx(ref, entry["ctx"]))
        assert parsed.intent == "unclear", f"{entry['id']} {entry['text']!r} is understood by the parser: {parsed}"


def _model_answer(entry):
    """What a perfect model says for one labelled entry (the label as the closed schema)."""
    expect, ctx = entry["expect"], entry["ctx"]
    intent = expect["intent"]
    if intent == "unclear":
        return {"op": "unclear", "field": None, "value": None}
    if intent == "set":
        return {"op": "set", "field": expect["field"], "value": expect["value"]}
    if intent in ("add_slot", "remove_slot", "set_slots"):
        return {"op": intent, "field": "slots", "value": expect["value"]}
    if intent == "duration":
        return {"op": "set", "field": "duration_days", "value": expect["value"]}
    assert intent == "choose"
    suffix = expect["option_id"].partition(":")[2]
    return {"op": "set", "field": ctx["field"], "value": suffix if ctx["field"] == "food" else int(suffix)}


class FakeLLM:
    name = "fake-llm"
    live = True

    def __init__(self, answer, delay=0.002):
        self.answer, self.delay, self.calls = answer, delay, 0

    async def classify_json(self, *, system, text, schema, redact=(), max_tokens=None):
        self.calls += 1
        await asyncio.sleep(self.delay)
        utterance = text.split("Caregiver said: ", 1)[1]
        return self.answer(utterance)


def _by_text(entries, fn):
    table = {e["text"]: e for e in entries}
    return lambda utterance: fn(table[utterance])


def test_a_model_that_answers_as_labelled_gets_every_entry_correct(ref, fb_entries):
    llm = FakeLLM(_by_text(fb_entries, _model_answer))
    result = asyncio.run(eval_script.run_fallback(llm, fb_entries, ref))
    assert result.n == len(fb_entries) == llm.calls
    assert result.correct == result.n, result.details
    assert len(result.durations_ms) == result.n and result.failures == 0
    assert all(d > 0 for d in result.durations_ms)


def test_invalid_json_counts_every_edit_as_not_understood_and_unclear_as_correct(ref, fb_entries):
    llm = FakeLLM(lambda utterance: {"nonsense": True})
    result = asyncio.run(eval_script.run_fallback(llm, fb_entries, ref))
    edits = sum(e["expect"]["intent"] != "unclear" for e in fb_entries)
    assert result.not_understood == edits
    assert result.correct == result.n - edits
    assert result.wrong == result.invented == 0


def test_a_proposed_edit_for_an_unclear_entry_is_invented(ref, fb_entries):
    llm = FakeLLM(lambda utterance: {"op": "set", "field": "strength", "value": 650})
    result = asyncio.run(eval_script.run_fallback(llm, fb_entries, ref))
    unclear = sum(e["expect"]["intent"] == "unclear" for e in fb_entries)
    assert result.invented == unclear


def test_a_wrong_edit_is_counted_wrong(ref, fb_entries):
    entry = next(e for e in fb_entries if e["id"] == "f03")  # leave out the midday one: remove lunch
    llm = FakeLLM(lambda utterance: {"op": "remove_slot", "field": "slots", "value": ["dinner"]})
    result = asyncio.run(eval_script.run_fallback(llm, [entry], ref))
    assert (result.wrong, result.correct) == (1, 0)


def test_a_call_that_raises_is_a_failed_call_and_the_run_goes_on(ref, fb_entries):
    def boom(utterance):
        raise RuntimeError("503")

    result = asyncio.run(eval_script.run_fallback(FakeLLM(boom), fb_entries[:3], ref))
    assert result.call_failed == 3 and result.failures == 3 and result.durations_ms == []


def test_the_fallback_never_makes_more_calls_than_the_cap(ref, fb_entries):
    llm = FakeLLM(_by_text(fb_entries, _model_answer))
    result = asyncio.run(eval_script.run_fallback(llm, fb_entries * 3, ref))
    assert llm.calls == result.n == eval_script.FALLBACK_CAP
    llm = FakeLLM(_by_text(fb_entries, _model_answer))
    assert asyncio.run(eval_script.run_fallback(llm, fb_entries, ref, cap=4)).n == 4 == llm.calls


def test_the_fallback_section_prints_the_four_counts_and_the_pending_edit_note(ref, fb_entries):
    llm = FakeLLM(_by_text(fb_entries, _model_answer))
    section = eval_script.fallback_section(asyncio.run(eval_script.run_fallback(llm, fb_entries, ref)), len(fb_entries))
    text = "\n".join(section.lines)
    assert section.title == "EVAL-02 intents (LLM fallback)"
    for part in ("n=", "correct=", "wrong=", "not understood=", "invented=", "pending edit", "not native-reviewed"):
        assert part in text
    off = eval_script.fallback_section(None, 19)
    assert "not run: needs --live and a key" in off.lines[0] and "19 labelled" in off.lines[0]


class FakeVision:
    name = "fake-vision"
    live = True

    def __init__(self, response=None, fail=False):
        self.response, self.fail, self.calls = response, fail, 0

    async def extract(self, *, sample_id=None, image_bytes=None):
        self.calls += 1
        await asyncio.sleep(0.002)
        if self.fail:
            raise RuntimeError("down")
        assert image_bytes
        return self.response


class FakeSTT:
    name = "fake-stt"

    def __init__(self, fail=False):
        self.fail, self.calls = fail, []

    async def transcribe(self, audio, *, file_name, content_type, language_code, keyterms=None):
        self.calls.append((file_name, language_code))
        await asyncio.sleep(0.002)
        if self.fail:
            raise RuntimeError("down")
        return SimpleNamespace(text="ok")


def _fake_tts(fail=False, seen=None):
    async def synth(text, lang):
        if seen is not None:
            seen.append((text, lang))
        await asyncio.sleep(0.002)
        if fail:
            raise RuntimeError("down")
        return b"audio"

    return synth


@pytest.fixture
def lat_data(tmp_path):
    data = tmp_path / "data"
    (data / "samples").mkdir(parents=True)
    (data / "audio").mkdir()
    (data / "samples" / "printed.jpg").write_bytes(b"jpeg")
    manifest = {}
    for i, (lang, text) in enumerate(
        [("en", "Thank you. Goodbye."), ("hi", "धन्यवाद"), ("en", "Hello there, this is Nadi."), ("hi", "नमस्ते नादी"),
         ("en", "Take {name} now"), ("en", "x" * 40), ("hi", "शुभ दिन नादी यहाँ है")] * 3
    ):  # fmt: skip
        key = f"{i:016x}"
        manifest[key] = {"lang": lang, "text": text}
        (data / "audio" / f"{key}.mp3").write_bytes(b"mp3")
    (data / "audio" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return data


def _printed_response():
    return json.loads((ROOT / "data" / "samples" / "fixtures" / "printed.json").read_text(encoding="utf-8"))["response"]


def test_latency_returns_n_ok_failed_and_percentiles_per_stage(ref, lat_data):
    providers = SimpleNamespace(vision=FakeVision(_printed_response()), stt=FakeSTT())
    seen = []
    result = asyncio.run(
        eval_script.run_latency(providers, ref, [10.0, 30.0, 20.0], 1, tts_synth=_fake_tts(seen=seen), data_dir=lat_data)
    )
    assert set(result.stages) == {"vision", "stt", "llm", "tts"}
    vision, stt, llm, tts = (result.stages[k] for k in ("vision", "stt", "llm", "tts"))
    assert (vision.n, vision.ok, vision.failed) == (1, 1, 0)
    assert stt.n == stt.ok == eval_script.STT_CAP and stt.failed == 0
    assert (llm.n, llm.ok, llm.failed) == (4, 3, 1)
    assert eval_script.percentile(llm.durations_ms, 50) == 20.0
    assert tts.n == tts.ok == eval_script.TTS_CAP
    assert all("{" not in text for text, _lang in seen)
    assert all(d > 0 for d in vision.durations_ms + stt.durations_ms + tts.durations_ms)
    assert result.live_extraction is not None and result.live_extraction.source_kinds == ["live"]


def test_latency_picks_english_and_hindi_clips_with_the_language_code(ref, lat_data):
    providers = SimpleNamespace(vision=FakeVision(_printed_response()), stt=FakeSTT())
    asyncio.run(eval_script.run_latency(providers, ref, [], 0, tts_synth=_fake_tts(), data_dir=lat_data))
    assert {code for _name, code in providers.stt.calls} == {"en-IN", "hi-IN"}


def test_a_provider_that_raises_is_a_failed_row_and_never_crashes_the_run(ref, lat_data):
    providers = SimpleNamespace(vision=FakeVision(fail=True), stt=FakeSTT(fail=True))
    result = asyncio.run(
        eval_script.run_latency(providers, ref, [], 0, tts_synth=_fake_tts(fail=True), data_dir=lat_data)
    )
    for name in ("vision", "stt", "tts"):
        stat = result.stages[name]
        assert stat.n > 0 and stat.ok == 0 and stat.failed == stat.n
    assert result.live_extraction is None
    section = eval_script.latency_section(result)
    assert section.ok  # a failed live call is a failed row, never an exit code by itself


def test_no_photos_is_said_plainly(ref, lat_data):
    (lat_data / "samples" / "printed.jpg").unlink()
    providers = SimpleNamespace(vision=FakeVision(), stt=FakeSTT())
    result = asyncio.run(eval_script.run_latency(providers, ref, [], 0, tts_synth=_fake_tts(), data_dir=lat_data))
    assert result.stages["vision"].n == 0 and providers.vision.calls == 0
    assert "not measured: no sample photos on this machine" in "\n".join(eval_script.latency_section(result).lines)


def test_the_latency_table_names_synthetic_speech_and_the_small_n_rule(ref, lat_data):
    providers = SimpleNamespace(vision=FakeVision(_printed_response()), stt=FakeSTT())
    result = asyncio.run(eval_script.run_latency(providers, ref, [5.0], 0, tts_synth=_fake_tts(), data_dir=lat_data))
    text = "\n".join(eval_script.latency_section(result).lines)
    assert "| stage | n | ok | failed | p50 ms | p95 ms |" in text
    assert "synthetic speech, not a human voice" in text
    assert "p95 is the slowest call" in text
    assert "Live photo accuracy" in text


def test_a_key_in_the_environment_without_live_never_builds_a_provider(monkeypatch, tmp_path):
    monkeypatch.setenv("SARVAM_API_KEY", DUMMY_KEY)

    def boom(*args, **kwargs):
        raise AssertionError("a provider was built without --live")

    monkeypatch.setattr(eval_script, "build_providers", boom)
    monkeypatch.setattr(eval_script, "make_tts_synth", boom)
    assert eval_script.main(["--skip-tests", "--write", str(tmp_path / "r.md")]) == 0


def test_the_report_and_the_written_file_never_carry_the_key(monkeypatch, tmp_path, capsys, fb_entries):
    monkeypatch.setenv("SARVAM_API_KEY", DUMMY_KEY)
    target = tmp_path / "live.md"
    llm = FakeLLM(_by_text(fb_entries, _model_answer))
    monkeypatch.setattr(
        eval_script, "build_providers",
        lambda settings, bus: SimpleNamespace(vision=FakeVision(_printed_response()), stt=FakeSTT(), llm=llm),
    )  # fmt: skip
    monkeypatch.setattr(eval_script, "make_tts_synth", lambda settings, voice: _fake_tts())
    assert eval_script.main(["--live", "--skip-tests", "--write", str(target)]) == 0
    printed = capsys.readouterr().out
    assert DUMMY_KEY not in printed and DUMMY_KEY not in target.read_text(encoding="utf-8")


def test_live_with_a_key_and_fakes_prints_six_headed_sections(monkeypatch, tmp_path, capsys, fb_entries):
    monkeypatch.setenv("SARVAM_API_KEY", DUMMY_KEY)
    llm = FakeLLM(_by_text(fb_entries, _model_answer))
    monkeypatch.setattr(
        eval_script, "build_providers",
        lambda settings, bus: SimpleNamespace(vision=FakeVision(_printed_response()), stt=FakeSTT(), llm=llm),
    )  # fmt: skip
    monkeypatch.setattr(eval_script, "make_tts_synth", lambda settings, voice: _fake_tts())
    target = tmp_path / "live.md"
    assert eval_script.main(["--live", "--skip-tests", "--write", str(target)]) == 0
    printed = capsys.readouterr().out
    heads = [line for line in printed.splitlines() if line.startswith("## EVAL-")]
    assert len(heads) == 6
    assert "## EVAL-02 intents (LLM fallback)" in heads and "## EVAL-04 latency (live path)" in heads
    assert "synthetic speech, not a human voice" in printed
    assert "n=19 correct=19" in printed
    assert target.read_text(encoding="utf-8").splitlines()[1] == "mode: live"
