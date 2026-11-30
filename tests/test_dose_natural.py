"""Natural speech on a dose call (fix(quick-natural)): signal phrases plus a veto list, in English, Hindi and Hinglish.

A live test showed the reader was too strict: "I had my dinner" at the meal question and "I had my medicines. I'm feeling
better." at the medicine question were asked again. Taken (eaten) needs a signal and NO veto word; filler never blocks; a
negation, a "later", a hedge, a doubt or a question never gives taken (eaten). The reader is pure, so these are table tests.
"""

import pytest

from app.calls.dose import dose_meaning, find_warning, meal_meaning
from app.refdata.loader import get_reference_data

REF = get_reference_data("data")

TAKEN = [
    "I had my medicines. I'm feeling better.",  # the live-test sentence
    "I had my medicines", "I had my tablets", "I have had my pills", "I had the dose", "I just had my medicine",
    "I had all of my medicines this morning", "I had them", "I took them", "I took my tablet, thank you", "I took it already",
    "I have taken them", "I have taken my medicine and I feel fine", "taken, I am feeling much better", "yes I did", "I did",
    "yes, I took them. Feeling better today.", "yes doctor sahab", "Yes, thanks for calling",
    "haan maine dawai le li", "dawai le li hai", "le li, ab theek lag raha hai", "maine tablet le li", "haan le liya",
    "kha li dawai", "dawai kha li hai", "haan ji, kha liya", "mene dawai le li, tabiyat theek hai",
    "हाँ मैंने दवाई ले ली", "दवाई ले ली है", "ले लिया", "खा ली दवा", "हाँ, मैंने ले लिया, अब ठीक लग रहा है",
    "haan ji bilkul", "yes yes", "Haan, le li, thank you",
    # fix(quick-confident): "but", "lekin", "maybe" and "ruko" are filler, not vetoes, when a positive signal is there
    "haan lekin", "yes but", "yes maybe", "maybe I took them", "shayad le li", "ruko, le li", "I took them, but", "ले ली लेकिन",
    "शायद ले ली",
]
NOT_YET = [
    "I haven't had my medicines yet", "I have not had my medicines", "I haven't taken them", "I didn't take them",
    "not yet", "not yet, I am eating first", "I will take them after dinner", "I'll take them later", "I will take them",
    "I am going to take them", "I'm about to take them", "I will have them soon", "later please",
    "no, I forgot", "I forgot to take my medicines", "I want to skip it", "I took one but I did not take the other",
    "abhi nahi li", "abhi nahi", "nahi li dawai", "baad mein lunga", "khane ke baad lunga", "dawai bhool gaya",
    "bhool gayi, abhi leti hoon", "nahin, abhi nahi", "haan abhi nahi",
    "अभी नहीं ली", "बाद में लूंगा", "नहीं ली दवाई", "मैं दवाई भूल गया", "खाने के बाद लूंगी", "no", "nahi", "mat bolo, abhi nahi",
]
UNCLEAR = [
    "", "   ", "ok", "okay", "theek hai", "ji", "ठीक है", "hmm", "hello", "thank you", "what", "repeat", "kaun si dawai",
    "I'm feeling better", "I am feeling very well today", "the weather is nice",
    "I took them but I am not sure", "I don't remember", "I am not sure if I had my medicines", "pata nahi", "yaad nahi hai",
    "okay wait", "wait a minute", "maybe", "I think so", "ruko",
    "did I take my medicines", "have I taken them", "should I take them", "kya maine le li", "पता नहीं",
    # fix(quick-confident): "after I eat" has no positive signal and no hard veto word, so it is unclear, not not_yet
    "after I eat",
]

EATEN = [
    "I had my dinner", "I had my lunch", "I had my breakfast", "I had dinner", "I have had my meal", "I had my food",
    "I ate", "I ate already", "just ate", "I just ate, thank you", "already had", "I already had my dinner",
    "I finished", "I have finished my meal", "I have eaten", "yes I ate", "yes", "haan", "yes, I had my dinner and I feel fine",
    "khana kha liya", "haan khana kha liya", "maine khana kha liya", "kha liya", "kha li", "nashta kar liya", "kha chuka hoon",
    "ho gaya", "खाना खा लिया", "हाँ, मैंने खाना खा लिया", "खा लिया", "नाश्ता कर लिया", "खा चुकी हूं", "ok", "theek hai",
    # fix(quick-confident): a medicine word, "but", "lekin" and "maybe" are filler at the meal question when a signal is there
    "le li", "I took my medicines", "haan lekin", "yes but", "yes maybe", "maybe I had dinner", "shayad kha liya",
    "kha liya lekin", "खा लिया लेकिन", "शायद खा लिया",
]
NOT_EATEN = [
    "I haven't had my dinner", "I have not eaten", "I haven't eaten yet", "not yet", "no", "I will eat later",
    "I will have my lunch after some time", "I am going to eat soon", "I am about to eat", "I forgot to eat",
    "I want to skip dinner", "later", "not yet, I am cooking",
    "abhi nahi khaya", "nahi khaya", "khana nahi khaya", "baad mein khaunga", "abhi khana nahi khaya", "khana bhool gaya",
    "नहीं खाया", "अभी नहीं", "खाना बाद में खाऊंगा", "नहीं", "nahi", "haan abhi nahi",
]
UNCLEAR_MEAL = [
    "", "   ", "hmm", "hello", "what", "thank you", "the weather is nice",
    "okay wait", "wait", "I had dinner but I am not sure", "maybe", "I think so",
    "I don't remember", "not sure", "pata nahi", "yaad nahi", "ruko",
    "did I have dinner", "have I eaten", "क्या मैंने खाया", "पता नहीं",
    # fix(quick-confident): "after some time" has no positive signal and no hard veto word, so it is unclear, not not_eaten
    "after some time",
]


@pytest.mark.parametrize("text", TAKEN)
def test_natural_taken(text):
    assert dose_meaning(text, REF) == "taken"


@pytest.mark.parametrize("text", NOT_YET)
def test_natural_not_yet(text):
    assert dose_meaning(text, REF) == "not_yet"


@pytest.mark.parametrize("text", UNCLEAR)
def test_natural_unclear_is_never_taken(text):
    assert dose_meaning(text, REF) == "unclear"


@pytest.mark.parametrize("text", EATEN)
def test_natural_eaten(text):
    assert meal_meaning(text, REF) == "eaten"


@pytest.mark.parametrize("text", NOT_EATEN)
def test_natural_not_eaten(text):
    assert meal_meaning(text, REF) == "not_eaten"


@pytest.mark.parametrize("text", UNCLEAR_MEAL)
def test_natural_unclear_meal_is_never_eaten(text):
    assert meal_meaning(text, REF) == "unclear"


def test_the_live_test_sentences():
    assert meal_meaning("I had my dinner", REF) == "eaten"
    assert dose_meaning("I had my medicines. I'm feeling better.", REF) == "taken"
    assert dose_meaning("I haven't had my medicines yet", REF) == "not_yet"
    assert dose_meaning("I will take them after dinner", REF) == "not_yet"


def test_every_bucket_holds_twenty_sentences():
    for table in (TAKEN, NOT_YET, UNCLEAR, EATEN, NOT_EATEN, UNCLEAR_MEAL):
        assert len(table) >= 20


@pytest.mark.parametrize("text", ["I took them, but I have chest pain", "le li, seene mein dard hai", "I had my medicines and I cannot breathe"])
def test_a_warning_word_still_wins(text):
    """The route checks warning words before any meaning (D-04): a taken-sounding reply that names a warning is a warning."""
    assert find_warning(text, REF) is not None
