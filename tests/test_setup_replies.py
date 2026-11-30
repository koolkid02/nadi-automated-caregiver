"""How the setup call reads a spoken or typed reply at the agreement and the plan question (D-09, CR-01, WR-01).

Pure and offline: the real data directory, no route. Since D-P6 a plain refusal is Not now (the call ends, nothing is
stopped); only a plain refusal is read that way, and a reply that merely holds a negation word is unclear (asked again,
the taps pointed out after two). "Stop calling me" at any setup question is Not now too. Only a plain yes is a Yes.
"""

from datetime import datetime
from pathlib import Path

import pytest

from app.calls.setup import SetupState, apply_text
from app.calls.slots import DEFAULT_MEAL_TIMES
from app.clock import IST
from app.refdata.loader import get_reference_data
from app.rx.machine import Ctx
from app.rx.matcher import BrandMatcher

DATA = Path("data")
NOW = datetime(2026, 11, 28, 15, 0, tzinfo=IST)
PLAN_MEALS = {"breakfast": "08:00", "lunch": "13:30", "dinner": "20:30", "bedtime": "22:00"}


@pytest.fixture(scope="module")
def ctx():
    ref = get_reference_data(DATA)
    return Ctx(ref=ref, matcher=BrandMatcher(ref), now=NOW, meals=dict(DEFAULT_MEAL_TIMES))


def state_at(step, lang="en"):
    meals = PLAN_MEALS if step == "plan" else {}
    return SetupState(prescription_id="a" * 32, lang=lang, step=step, meals=meals)


def read(ctx, step, said, lang="en"):
    """What the call did with `said`: 'not_now', 'yes' (moved on or agreed) or 'unclear' (asked again)."""
    old = state_at(step, lang)
    new, turn, _ask = apply_text(old, said, None, ctx)
    assert new.outcome != "refused"  # nothing writes the old refusal outcome any more (D-P6)
    if new.outcome == "not_now":
        return "not_now"
    if new.outcome == "agreed" or new.step != old.step:
        return "yes"
    assert new.unclear == old.unclear + 1 and not turn.ended  # nothing is decided, the question is asked again
    return "unclear"


PLAIN_NO = ["no", "No.", "nope", "nahi", "nahin", "na", "no thanks", "no thank you", "nahi chahiye", "mat karo", "नहीं", "ना", "नहीं चाहिए", "मत करो"]
NEGATION_BUT_NOT_A_NO = [
    "no problem",
    "no worries",
    "yes, no problem",
    "I don't know",
    "I can't hear you",
    "I didn't understand",
    "pata nahi",
    "kuch pata nahi",
    "nahi samjha",
    "nahi sunai diya",
    "haan nahi to",
    "theek nahi hai",
    "nahi nahi samajh",
    "पता नहीं",
]


@pytest.mark.parametrize("step", ["consent", "plan"])
@pytest.mark.parametrize("said", PLAIN_NO)
def test_only_a_plain_refusal_is_read_as_a_no_and_a_no_is_not_now(ctx, step, said):
    assert read(ctx, step, said) == "not_now"


@pytest.mark.parametrize("step", ["consent", "plan"])
@pytest.mark.parametrize("said", NEGATION_BUT_NOT_A_NO)
def test_a_reply_that_merely_holds_a_negation_is_unclear_not_a_no(ctx, step, said):
    assert read(ctx, step, said) == "unclear"


@pytest.mark.parametrize("step", ["consent", "plan"])
@pytest.mark.parametrize("said", ["abhi nahi", "not now", "baad mein", "later", "अभी नहीं", "phir kabhi"])
def test_not_now_stays_not_now(ctx, step, said):
    assert read(ctx, step, said) == "not_now"


STOP_PHRASES = ["stop calling me", "band karo", "call mat karo"]


@pytest.mark.parametrize("step", ["consent", "plan"])
@pytest.mark.parametrize("said", STOP_PHRASES)
def test_stop_calling_me_at_the_agreement_or_the_plan_is_not_now(ctx, step, said):
    assert read(ctx, step, said) == "not_now"


@pytest.mark.parametrize("said", STOP_PHRASES)
def test_stop_calling_me_at_a_meal_question_ends_the_call_as_not_now_and_sets_no_meal(ctx, said):
    old = state_at("meal")
    new, turn, ask = apply_text(old, said, None, ctx)
    assert new.outcome == "not_now" and new.step == "done" and turn.ended is True
    assert [s.phrase_id for s in turn.say] == ["setup_not_now"]
    assert new.meals == {} and ask is False


@pytest.mark.parametrize("said", ["stop calling me", "band karo", "बंद करो"])
def test_stop_calling_me_in_hindi_is_not_now_too(ctx, said):
    assert read(ctx, "consent", said, "hi") == "not_now"
    assert apply_text(state_at("meal", "hi"), said, None, ctx)[0].outcome == "not_now"


@pytest.mark.parametrize("step", ["consent", "meal", "plan"])
@pytest.mark.parametrize("said", ["band", "stop", "call me later please", "call"])
def test_a_lone_stop_word_is_not_a_stop_phrase(ctx, step, said):
    """Exact phrases only: no fuzzy match, so "band" or "stop" alone ask the question again (except "later", which is
    Not now already at the agreement and the plan question)."""
    old = state_at(step)
    new, turn, _ask = apply_text(old, said, None, ctx)
    if said.startswith("call me later") and step != "meal":
        assert new.outcome == "not_now"
    else:
        assert new.outcome is None and new.step == old.step and turn.ended is False
        assert new.unclear == old.unclear + 1


def test_a_hindi_call_reads_the_same_plain_no_and_the_same_unclear(ctx):
    assert read(ctx, "consent", "नहीं", "hi") == "not_now"
    assert read(ctx, "consent", "पता नहीं", "hi") == "unclear"
    assert read(ctx, "plan", "nahi", "hi") == "not_now"
    assert read(ctx, "plan", "pata nahi", "hi") == "unclear"


PLAIN_YES = ["yes", "Yes.", "okay", "ok", "yeah", "sure", "yes please", "theek hai", "haan", "haan ji", "ji haan", "ji", "haan, theek hai", "haan haan", "bilkul", "हाँ", "जी हाँ", "ठीक है"]
HEDGED = ["okay wait", "wait", "haan lekin", "yes maybe", "haan haan ruko", "yes but", "theek hai lekin", "haan par ruko", "okay hold on", "ruko haan", "हाँ लेकिन"]


@pytest.mark.parametrize("step", ["consent", "plan"])
@pytest.mark.parametrize("said", PLAIN_YES)
def test_a_plain_yes_is_a_yes(ctx, step, said):
    assert read(ctx, step, said) == "yes"


# A yes-signal and no hedge or negation word is a yes, whatever filler is around it (fix(quick-yes): live Saaras "Yes, you can. Haan.").
NATURAL_YES = [
    "Yes, you can. Haan.", "you can go ahead", "sure, please do", "haan ji bilkul", "हाँ जी ज़रूर", "yes that is fine", "yes, you can",
    "go ahead", "please do", "of course", "of course you can", "do it", "haan zaroor", "bilkul ji", "जी बिल्कुल", "Yeah, go ahead please.",
    "Okay, haan, do it.",
]
HEDGED_NATURAL = [
    "no problem", "pata nahi", "haan nahi to", "I don't know", "not sure", "yes you can but wait", "you can't", "maybe you can",
    "go ahead later", "haan baad mein", "शायद हाँ", "hello", "Dolo 650",
]


@pytest.mark.parametrize("step", ["consent", "plan"])
@pytest.mark.parametrize("said", NATURAL_YES)
def test_a_natural_yes_with_filler_is_a_yes(ctx, step, said):
    assert read(ctx, step, said) == "yes"


@pytest.mark.parametrize("step", ["consent", "plan"])
@pytest.mark.parametrize("said", HEDGED_NATURAL)
def test_a_natural_reply_with_a_hedge_or_without_a_yes_is_not_a_yes(ctx, step, said):
    assert read(ctx, step, said) != "yes"


@pytest.mark.parametrize("step", ["consent", "plan"])
@pytest.mark.parametrize("said", HEDGED)
def test_a_hedged_reply_is_unclear_not_a_yes(ctx, step, said):
    assert read(ctx, step, said) == "unclear"


def test_a_hedged_yes_at_the_plan_question_saves_nothing(ctx):
    new, turn, _ask = apply_text(state_at("plan"), "yes maybe", None, ctx)
    assert new.outcome is None and new.step == "plan" and turn.ended is False


def test_the_refusal_phrases_are_gone_and_the_stop_goodbye_is_kept():
    """D-P6 removed the setup refusal's alert and chat lines; setup_refused stays because a dose-call stop says it."""
    import json

    for lang in ("en", "hi"):
        entries = json.loads((DATA / f"phrases_{lang}.json").read_text(encoding="utf-8"))
        for gone in ("alert_setup_refused", "chat_refused", "chat_calls_stopped"):
            assert gone not in entries, (lang, gone)
        for kept in ("setup_refused", "setup_not_now", "chat_calls_stopped_asked", "alert_stop_calls"):
            assert kept in entries, (lang, kept)
    ref = get_reference_data(DATA)  # the loader still loads both languages with equal phrase ids
    assert ref.phrases["en"].keys() == ref.phrases["hi"].keys()


# -- the exact shapes Saaras returns (a trailing stop or question mark, mixed case, a danda, filler, a greeting) ----------

STT_YES_SHAPES = [
    "Haan.", "haan.", "HAAN", "Haan!", "Haan?", "haan...", "  haan  ", "\nHaan.\n", "Haan ji.", "Haan, ji.", "haan-ji",
    "Ji haan.", "Yes.", "YES", "Yes!", "Yes, please.", "Yes please.", "Yes, haan.", "Yeah.", "Okay.", "OK.", "Ok?", "Okay, okay.",
    "Theek hai.", "Theek hai!", "Haan, theek hai.", "haan haan", "Haan, haan.", "Haan.Haan", "Haan haan haan.",
    "Ha.", "Ha", "Haa.", "Han.", "Hanji.", "Haanji.",
    "हाँ।", "हां।", "हाँ", "हां", "हाँ!", "हाँ?", "हाँ…", "हां जी", "हाँ जी।", "हांजी", "हांजी।", "जी।", "जी हाँ।", "ठीक है।",
    "हां, ठीक है।", "हाँ हाँ।", "हाँ, हाँ।", "हा", "हा।", "ओके", "ओके।", "यस",
    "Hello, haan.", "Hello. Haan.", "हेलो, हाँ।", "Namaste, haan ji.",
    "Yes, you can. Haan.", "You can go ahead.", "Sure, please do.", "Haan ji, bilkul.", "हाँ जी, ज़रूर।",
]
STT_STILL_UNCLEAR = [
    "No problem.", "no problem", "Haan, lekin.", "haan lekin", "Haan lekin...", "हाँ, लेकिन।", "हाँ लेकिन", "Pata nahi.",
    "pata nahi", "पता नहीं।", "Okay, wait.", "Yes, maybe.", "Haan haan, ruko.", "Hello?", "Hello.", "हेलो?", "Namaste.",
    "", ".", "।", "...", "Hmm.", "Pan.", "Dolo 650.",
]


@pytest.mark.parametrize("step", ["consent", "plan"])
@pytest.mark.parametrize("said", STT_YES_SHAPES)
def test_the_shapes_saaras_returns_for_a_plain_yes_are_a_yes(ctx, step, said):
    assert read(ctx, step, said) == "yes"


@pytest.mark.parametrize("step", ["consent", "plan"])
@pytest.mark.parametrize("said", STT_STILL_UNCLEAR)
def test_the_shapes_saaras_returns_for_a_hedge_or_noise_stay_unclear(ctx, step, said):
    assert read(ctx, step, said) == "unclear"


@pytest.mark.parametrize("said", ["No.", "Nahi.", "Nahi!", "No, thanks.", "नहीं।", "नहीं।", "Na."])
def test_a_plain_no_with_stt_punctuation_is_still_not_now(ctx, said):
    assert read(ctx, "consent", said) == "not_now"


def test_a_spoken_time_with_dots_is_still_read_at_a_meal_question(ctx):
    """The yes/no word-break rule must not touch the meal-time reading ("8.30", "7 a.m.")."""
    for said, expected in (("8.30", "08:30"), ("Saadhe aath.", "08:30"), ("8:30 a.m.", "08:30")):
        new, _turn, _ask = apply_text(state_at("meal"), said, None, ctx)
        assert new.meals.get("breakfast") == expected, said
