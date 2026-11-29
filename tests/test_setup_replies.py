"""How the setup call reads a spoken or typed reply at the agreement and the plan question (D-09, CR-01, WR-01).

Pure and offline: the real data directory, no route. A No stops every call for good, so only a plain refusal is a No;
a reply that merely holds a negation word is unclear (asked again, the taps pointed out after two). Only a plain yes
is a Yes.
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
    """What the call did with `said`: 'refused', 'not_now', 'yes' (moved on or agreed) or 'unclear' (asked again)."""
    old = state_at(step, lang)
    new, turn, _ask = apply_text(old, said, None, ctx)
    if new.outcome == "refused":
        return "refused"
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
def test_only_a_plain_refusal_is_a_no(ctx, step, said):
    assert read(ctx, step, said) == "refused"


@pytest.mark.parametrize("step", ["consent", "plan"])
@pytest.mark.parametrize("said", NEGATION_BUT_NOT_A_NO)
def test_a_reply_that_merely_holds_a_negation_is_unclear_not_a_no(ctx, step, said):
    assert read(ctx, step, said) == "unclear"


@pytest.mark.parametrize("step", ["consent", "plan"])
@pytest.mark.parametrize("said", ["abhi nahi", "not now", "baad mein", "later", "अभी नहीं", "phir kabhi"])
def test_not_now_stays_not_now(ctx, step, said):
    assert read(ctx, step, said) == "not_now"


def test_a_hindi_call_reads_the_same_plain_no_and_the_same_unclear(ctx):
    assert read(ctx, "consent", "नहीं", "hi") == "refused"
    assert read(ctx, "consent", "पता नहीं", "hi") == "unclear"
    assert read(ctx, "plan", "nahi", "hi") == "refused"
    assert read(ctx, "plan", "pata nahi", "hi") == "unclear"


PLAIN_YES = ["yes", "Yes.", "okay", "ok", "yeah", "sure", "yes please", "theek hai", "haan", "haan ji", "ji haan", "ji", "haan, theek hai", "haan haan", "bilkul", "हाँ", "जी हाँ", "ठीक है"]
HEDGED = ["okay wait", "wait", "haan lekin", "yes maybe", "haan haan ruko", "yes but", "theek hai lekin", "haan par ruko", "okay hold on", "ruko haan", "हाँ लेकिन"]


@pytest.mark.parametrize("step", ["consent", "plan"])
@pytest.mark.parametrize("said", PLAIN_YES)
def test_a_plain_yes_is_a_yes(ctx, step, said):
    assert read(ctx, step, said) == "yes"


@pytest.mark.parametrize("step", ["consent", "plan"])
@pytest.mark.parametrize("said", HEDGED)
def test_a_hedged_reply_is_unclear_not_a_yes(ctx, step, said):
    assert read(ctx, step, said) == "unclear"


def test_a_hedged_yes_at_the_plan_question_saves_nothing(ctx):
    new, turn, _ask = apply_text(state_at("plan"), "yes maybe", None, ctx)
    assert new.outcome is None and new.step == "plan" and turn.ended is False
