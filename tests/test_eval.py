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


def test_main_prints_the_four_deterministic_sections_in_order(capsys):
    assert eval_script.main(["--skip-tests"]) == 0
    printed = capsys.readouterr().out
    heads = [line for line in printed.splitlines() if line.startswith("## EVAL-")]
    assert [h.split(" (")[0] for h in heads][:4] == [
        "## EVAL-01 extraction accuracy before and after confirmation",
        "## EVAL-02 intents",
        "## EVAL-03 schedule tests",
        "## EVAL-03 drug matcher negative set",
    ]


def test_main_exits_1_when_a_deterministic_section_fails(monkeypatch):
    monkeypatch.setattr(eval_script, "tests_section", lambda skip: eval_script.Section("EVAL-03 schedule tests", ["x"], False))
    assert eval_script.main(["--skip-tests"]) == 1
