"""The scripted sample walk: every line a no-key judge hears, and the rule that picks each answer (plan 02-13)."""

import re
from pathlib import Path

import pytest

from app.refdata.loader import get_reference_data
from app.rx.demo_walk import demo_lines, dose_call_lines, scripted_choice, setup_call_lines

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
    # Nothing is named before the patient's yes: the opening names no medicine. The doubts that follow it (quick-call-doubts)
    # may, because the patient has agreed by then.
    for brand in ("Dolo", "Pan 40", "Combiflam", "Crocin"):
        assert brand not in lines[0]
    assert lines.index(ref.phrases["en"]["setup_ask_breakfast"]) > 0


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


# -- the scripted dose calls (plan 03-08) ---------------------------------------------------

DOSE_MEDS = "Did you take your after-dinner medicines? Dolo 650, one tablet"
DOSE_RECALL = "This is Nadi again. Have you taken your medicines now: Dolo 650, one tablet, after dinner?"
PAN_BEFORE = "Good morning, this is Nadi. Before your breakfast, please take Pan 40, one tablet. Have you taken them?"


def test_english_dose_call_lines_hold_the_printed_samples_calls_and_their_conversation():
    ref = get_reference_data(DATA)
    lines = dose_call_lines(DATA, "en")
    assert lines
    for expected in (
        DOSE_MEDS,  # the medicine line after the meal chat
        DOSE_RECALL,  # the call-back
        "Did you have your dinner?",
        "Have your dinner, I'll call you again in 30 minutes.",
        PAN_BEFORE,  # the Sun 07:30 before-food call
    ):
        assert expected in lines, expected
    generic = ref.drugs_by_brand["dolo 650"].generic_ingredients
    assert f"Dolo 650 is {generic}." in lines  # a medicine's which-one lines
    assert not any("What did you have?" in t or "That sounds good." in t for t in lines)  # the food step is gone


@pytest.mark.parametrize("lang", ["en", "hi"])
def test_dose_call_lines_have_every_slot_filled_none_repeat_and_no_greeting_or_chat_line(lang):
    ref = get_reference_data(DATA)
    lines = dose_call_lines(DATA, lang)
    assert lines and len(lines) == len(set(lines))
    assert all("{" not in t and "}" not in t for t in lines)
    for greet in ("dose_greet", "dose_greet_morning"):
        greeting = re.compile("^" + re.sub(r"\\\{\w+\\\}", "(.+)", re.escape(ref.phrases[lang][greet])) + "$")
        assert not any(greeting.match(t) for t in lines), "the greeting holds the patient's name and is never pregenerated"
    chat = {text for pid, text in ref.phrases[lang].items() if pid.startswith("chat_")}
    assert chat.isdisjoint(lines)
    assert dose_call_lines(DATA, lang) == lines  # deterministic


def test_hindi_dose_call_lines_are_hindi():
    hi = dose_call_lines(DATA, "hi")
    assert sum(1 for t in hi if DEVANAGARI.search(t)) > len(hi) // 2


def _walk_three_rings(client):
    """Every Say of the next three dose calls (greeting left out), walking the meal chat when a call asks one."""
    from tests.test_dose_flow import dose_reply, next_slot

    texts = []
    for _ in range(3):
        ring = next_slot(client)
        assert ring["rang"] is True, ring
        call_id = ring["call_id"]
        res = client.post(f"/api/calls/{call_id}/answer")
        assert res.status_code == 200, res.text
        turn = res.json()
        steps = [turn]
        for option in ("eaten",) if [o["id"] for o in turn["options"]] == ["eaten", "not_eaten"] else ():
            res = dose_reply(client, call_id, option, turn["version"])
            assert res.status_code == 200, res.text
            turn = res.json()
            steps.append(turn)
        texts.extend(s["text"] for step in steps for s in step["say"] if s["phrase_id"] not in ("dose_greet", "dose_greet_morning"))
        assert dose_reply(client, call_id, "taken", turn["version"]).status_code == 200
    return texts


@pytest.mark.parametrize("lang", ["en", "hi"])
def test_the_text_equals_the_runtime_for_the_printed_sample_through_the_api(rx_open, lang):
    from tests.test_dose_flow import agree_setup
    from tests.test_setup_flow import open_chat_client

    client = open_chat_client(rx_open, language=lang)
    agree_setup(client)
    lines = set(dose_call_lines(DATA, lang))
    spoken = _walk_three_rings(client)
    assert len(spoken) >= 5, spoken
    for text in spoken:
        assert text in lines, f"{lang}: the app said {text!r}, which dose_call_lines does not hold"
