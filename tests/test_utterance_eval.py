"""The labelled setup-utterance eval set (plan 02-08, D-14): the deterministic parser must stay above its floors.

data/eval/setup_utterances.json is author-written and the Hindi is not native-reviewed. Phase 4's scripts/eval.py reads
the same file for the deck, so the numbers printed here are the ones to quote: n, per-language accuracy and the safety
group. The LLM fallback (plan 02-10) is live-only and is not run here.

Run with `bash scripts/test.sh tests/test_utterance_eval.py -s` to see the printed lines.
"""

import json
from pathlib import Path

import pytest

from app.refdata.loader import get_reference_data
from app.rx.utterance import ParseCtx, parse

ROOT = Path(__file__).resolve().parents[1]
EVAL_FILE = ROOT / "data" / "eval" / "setup_utterances.json"

MIN_N = 70
FLOOR_OVERALL = 0.90
FLOOR_EN = 0.90
FLOOR_HI = 0.85
FLOOR_SAFETY = 1.0


@pytest.fixture(scope="module")
def ref():
    return get_reference_data(ROOT / "data")


@pytest.fixture(scope="module")
def entries():
    data = json.loads(EVAL_FILE.read_text(encoding="utf-8"))
    return data["utterances"]


def parse_ctx(ref, ctx):
    return ParseCtx(
        awaiting=ctx["awaiting"],
        lexicon=ref.lexicon,
        intents=ref.intents,
        field=ctx.get("field"),
        reason=ctx.get("reason"),
        options=tuple((o["id"], o["label"]) for o in ctx.get("options", [])),
        current=ctx.get("current", {}),
    )


def _plain(value):
    if isinstance(value, (list, tuple)):
        return tuple(_plain(v) for v in value)
    return value


def matches(parsed, expect):
    """The intent must be equal; field, value and option_id are compared where the label gives them."""
    if parsed.intent != expect["intent"]:
        return False
    if "field" in expect and parsed.field != expect["field"]:
        return False
    if "option_id" in expect and parsed.option_id != expect["option_id"]:
        return False
    if "value" in expect and _plain(parsed.value) != _plain(expect["value"]):
        return False
    return True


def run(ref, entries):
    results = []
    for entry in entries:
        parsed = parse(entry["text"], parse_ctx(ref, entry["ctx"]))
        results.append((entry, parsed, matches(parsed, entry["expect"])))
    return results


def accuracy(results, keep=lambda entry: True):
    chosen = [ok for entry, _parsed, ok in results if keep(entry)]
    return sum(chosen) / len(chosen) if chosen else 1.0


def test_the_eval_file_is_well_formed(entries):
    ids = [e["id"] for e in entries]
    assert len(ids) == len(set(ids))
    assert len(entries) >= MIN_N
    for entry in entries:
        assert entry["lang"] in ("en", "hi")
        assert entry["script"] in ("latin", "devanagari", "mixed")
        assert entry["ctx"]["awaiting"]
        assert entry["expect"]["intent"]
        assert entry["text"].strip()
    hindi = [e for e in entries if e["lang"] == "hi"]
    assert len(hindi) >= 30
    assert sum(e["script"] == "devanagari" for e in hindi) / len(hindi) >= 0.4  # about half in Devanagari
    assert sum(e["group"] == "safety" for e in entries) >= 10
    assert "not native-reviewed" in json.loads(EVAL_FILE.read_text(encoding="utf-8"))["_meta"]["review"]


def test_the_parser_stays_above_its_floors_and_the_safety_group_is_perfect(ref, entries, capsys):
    results = run(ref, entries)
    n = len(results)
    en = [r for r in results if r[0]["lang"] == "en"]
    hi = [r for r in results if r[0]["lang"] == "hi"]
    safety = [r for r in results if r[0]["group"] == "safety"]
    overall = accuracy(results)
    acc_en = accuracy(results, lambda e: e["lang"] == "en")
    acc_hi = accuracy(results, lambda e: e["lang"] == "hi")
    acc_safety = accuracy(results, lambda e: e["group"] == "safety")
    with capsys.disabled():
        print(f"\nn={n} en={len(en)} hi={len(hi)} safety={len(safety)}")
        print(f"accuracy overall={overall:.3f} en={acc_en:.3f} hi={acc_hi:.3f} safety={acc_safety:.3f}")
        for entry, parsed, ok in results:
            if not ok:
                print(f"  MISS {entry['id']} [{entry['group']}] {entry['text']!r} -> {parsed} expected {entry['expect']}")

    misses = [f"{e['id']} {e['text']!r} -> {p}" for e, p, ok in results if not ok]
    unsafe = [f"{e['id']} {e['text']!r} -> {p}" for e, p, ok in results if not ok and e["group"] == "safety"]
    assert not unsafe, f"safety group must be 100%: {unsafe}"
    assert overall >= FLOOR_OVERALL, misses
    assert acc_en >= FLOOR_EN, misses
    assert acc_hi >= FLOOR_HI, misses


@pytest.mark.parametrize("group", ["safety"])
def test_every_safety_entry_passes_on_its_own(ref, entries, group):
    for entry, parsed, ok in run(ref, [e for e in entries if e["group"] == group]):
        assert ok, f"{entry['id']} {entry['text']!r} -> {parsed}, expected {entry['expect']}"
