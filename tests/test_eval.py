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
