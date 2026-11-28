"""The scripted sample walk: every line a no-key judge hears, and the rule that picks each answer (plan 02-13)."""

import re
from pathlib import Path

import pytest

from app.rx.demo_walk import demo_lines, scripted_choice

DATA = Path("data")
DEVANAGARI = re.compile(r"[ऀ-ॿ]")


def test_english_lines_include_the_strength_question_and_the_paracetamol_caution():
    lines = demo_lines(DATA, "en")
    assert "Which strength: 500 or 650?" in lines
    assert "Two medicines contain paracetamol — please confirm with your doctor." in lines


def test_hindi_lines_are_devanagari_and_cover_the_same_walk():
    en, hi = demo_lines(DATA, "en"), demo_lines(DATA, "hi")
    assert hi and all(DEVANAGARI.search(t) for t in hi if not t.isascii())
    # The same questions are asked in both languages, so the counts are close (medicine names stay Latin).
    assert abs(len(en) - len(hi)) <= 3
    assert sum(1 for t in hi if DEVANAGARI.search(t)) > len(hi) // 2


@pytest.mark.parametrize("lang", ["en", "hi"])
def test_no_line_has_an_unfilled_slot_and_none_repeat(lang):
    lines = demo_lines(DATA, lang)
    assert lines
    assert all("{" not in t and "}" not in t for t in lines)
    assert len(lines) == len(set(lines))


def test_the_walk_is_deterministic():
    assert demo_lines(DATA, "en") == demo_lines(DATA, "en")


def _aw(kind, ids, **extra):
    return {"kind": kind, "medicine_id": "m1", "options": [{"id": i} for i in ids], **extra}


def test_scripted_choice_follows_the_rx_walk_rule():
    assert scripted_choice(_aw("confirm", ["correct", "change"]), None).value == "correct"
    assert scripted_choice(_aw("confirm", ["keep", "remove"], reason="unsupported"), None).value == "keep"
    assert scripted_choice(_aw("brand_free", ["keep", "remove"]), None).value == "keep"
    assert scripted_choice(_aw("duration", ["duration:5", "duration:7"]), None).value == "duration:5"
    card = {"fields": {"strength": {"value": 650}}}
    field = _aw("field", ["strength:500", "strength:650"], field="strength")
    assert scripted_choice(field, card).value == "strength:650"
    odd = {"fields": {"strength": {"value": 999}}}
    assert scripted_choice(field, odd).value == "strength:500"
    assert scripted_choice(field, {"fields": {"strength": {"value": None}}}).value == "strength:500"
    chosen = scripted_choice(field, card)
    assert chosen.type == "choice" and chosen.medicine_id == "m1" and chosen.source == "tap"
