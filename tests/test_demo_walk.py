"""The scripted sample walk: every line a no-key judge hears, and the rule that picks each answer (plan 02-13)."""

import re
from pathlib import Path

import pytest

from app.refdata.loader import get_reference_data
from app.rx.demo_walk import demo_lines, scripted_choice, setup_call_lines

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


# -- the scripted setup call (plan 02.1-07) -------------------------------------------------

PRINTED_PLAN = (
    "I'll call you at 7:30 for Pan 40, before breakfast; at 8:30 for Dolo 650, after breakfast; "
    "and at 21:00 for Dolo 650, after dinner."
)


def _template_matchers(lang):
    phrases = get_reference_data(DATA).phrases[lang]
    return [re.compile("^" + re.sub(r"\\\{\w+\\\}", "(.+)", re.escape(text)) + "$") for text in phrases.values()]


def test_setup_call_lines_open_with_the_automated_assistant_line_and_name_no_medicine_before_the_first_meal():
    ref = get_reference_data(DATA)
    lines = setup_call_lines(DATA, "en")
    assert lines[0] == ref.phrases["en"]["setup_open"]
    first_meal = lines.index(ref.phrases["en"]["setup_ask_breakfast"])
    before = " ".join(lines[:first_meal])
    for brand in ("Dolo", "Pan 40", "Combiflam", "Crocin"):
        assert brand not in before


def test_setup_call_lines_contain_the_printed_plan_line_and_the_agreed_line():
    ref = get_reference_data(DATA)
    lines = setup_call_lines(DATA, "en")
    assert PRINTED_PLAN in lines
    assert ref.phrases["en"]["setup_agreed"] in lines
    assert ref.phrases["en"]["setup_ask_yes"] in lines
    for meal in ("breakfast", "lunch", "dinner", "bedtime"):
        assert ref.phrases["en"][f"setup_ask_{meal}"] in lines


@pytest.mark.parametrize("lang", ["en", "hi"])
def test_setup_call_lines_are_whole_phrases_with_every_slot_filled_and_none_repeat(lang):
    lines = setup_call_lines(DATA, lang)
    assert lines and len(lines) == len(set(lines))
    assert all("{" not in t and "}" not in t for t in lines)
    matchers = _template_matchers(lang)
    for text in lines:
        assert any(m.match(text) for m in matchers), f"{lang}: {text!r} is not built from a phrases_{lang}.json phrase"
    assert not any(t.startswith("chat_") for t in lines)


def test_hindi_setup_call_lines_are_hindi_and_the_walk_is_deterministic():
    hi = setup_call_lines(DATA, "hi")
    assert sum(1 for t in hi if DEVANAGARI.search(t)) > len(hi) // 2
    assert hi[0] == get_reference_data(DATA).phrases["hi"]["setup_open"]
    assert setup_call_lines(DATA, "hi") == hi


def test_the_setup_call_walk_never_says_a_chat_line():
    ref = get_reference_data(DATA)
    for lang in ("en", "hi"):
        chat = {text for pid, text in ref.phrases[lang].items() if pid.startswith("chat_") and "{" not in text}
        assert chat.isdisjoint(setup_call_lines(DATA, lang))
