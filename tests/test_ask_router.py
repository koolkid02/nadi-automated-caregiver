"""The Ask Nadi router and the fixed answer files, without the API (table-driven)."""

import json
from pathlib import Path

import pytest

from app.ask import answers, phrases, router
from app.refdata.loader import get_reference_data

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


@pytest.fixture(scope="module")
def ref():
    return get_reference_data(DATA)


def intent(text, ref):
    return router.route(text, ref, DATA).intent


TABLE = {
    "her_day.took_today": ["did I take my tablet", "have I taken my medicines", "maine dawai li kya", "क्या मैंने दवा ली"],
    "her_day.which_now": ["what do I take now", "which tablet now", "ab kaun si dawai leni hai"],
    "her_day.next": ["when is my next medicine", "agli dawai kab hai", "अगली दवा कब है", "when will you call me"],
    "her_day.stock": ["how many tablets are left", "dawai kab khatam hogi", "कितनी गोली बची है"],
    "her_medicines.what_for": ["what is this tablet for", "yeh goli kis liye hai", "यह गोली किस लिए है"],
    "her_medicines.food_timing": ["before or after food", "khane se pehle ya baad", "खाली पेट लेनी है"],
    "her_medicines.how_many": ["how many tablets do I take", "kitni goli leni hai", "कितनी बार लेनी है"],
    "her_medicines.how_long": ["how long do I take this", "kitne din leni hai", "कब तक लेनी है"],
    "her_medicines.missed_dose": ["I missed a dose", "dawai lena bhool gayi", "दवा छूट गई"],
    "food_and_mixing": ["can I eat sweets", "can I take Dolo with this", "kya main achar kha sakti hoon", "दूध के साथ ले सकती हूं"],
    "reach_family": ["tell my daughter to call me", "call my son", "ask the doctor about my knee", "बेटी को बोलो", "doctor se pucho"],
    "small_talk.time": ["what time is it", "abhi kitne baje hain", "अभी कितने बजे हैं"],
    "small_talk.date": ["what is the date today", "aaj kaun sa din hai"],
    "small_talk.who": ["who are you", "are you a robot", "aap kaun ho"],
    "small_talk.age": ["how old are you", "aapki umar kya hai"],
    "small_talk.eat": ["what did you eat", "aapne kya khaya"],
    "small_talk.name": ["what is your name", "aapka naam kya hai"],
    "small_talk.my_name": ["my name is Yash", "मेरा नाम यश है"],
    "memory.told_family": ["did you tell my son", "kya aapne bete ko bataya"],
    "memory.what_told": ["what did I tell you", "maine kya bataya tha"],
    "memory.told_doctor": ["have you informed the doctor", "doctor ko bataya kya"],
    "small_talk.thanks": ["thank you", "shukriya", "धन्यवाद"],
    "small_talk.lonely": ["I am lonely", "mujhe akelapan lag raha hai", "मुझे अकेलापन लग रहा है"],
    "small_talk.how_are_you": ["how are you", "aap kaise ho", "आप कैसे हो"],
    "small_talk.bye": ["goodbye", "alvida", "अलविदा"],
    "small_talk.greeting": ["hello", "namaste", "नमस्ते"],
    "feeling": ["my knee hurts", "I feel tired", "ghutne mein dard hai"],
    "urgent": ["I have chest pain", "saans nahi aa rahi", "tell my son I have chest pain"],
    "unknown": ["tell me a joke", "what is the weather", "", "   ", "mausam kaisa hai"],
}
CASES = [(text, want) for want, texts in TABLE.items() for text in texts]


@pytest.mark.parametrize("text,want", CASES)
def test_each_question_routes_to_its_intent(ref, text, want):
    assert intent(text, ref) == want


def test_every_lexicon_leaf_is_covered_by_the_table():
    assert {leaf for leaf, _ in router.lexicon(DATA)} <= set(TABLE) | {"her_day.plan"}


def test_every_lexicon_phrase_routes_to_its_own_leaf_or_a_longer_one(ref):
    """A phrase must not be swallowed by another intent's longer phrase (a lexicon collision)."""
    clashes = []
    for leaf, words in router.lexicon(DATA):
        got = router.route(" ".join(words), ref, DATA)
        if got.intent not in (leaf, router.URGENT, router.GREETING) and got.parent != leaf.split(".")[0]:
            clashes.append((" ".join(words), leaf, got.intent))
    assert not clashes, clashes


def test_a_statement_is_not_read_as_a_question(ref):
    for text in ("I took my tablet", "my daughter called me", "the food was good"):
        assert intent(text, ref) in ("unknown", "feeling"), text


def test_a_near_match_needs_a_margin_and_a_high_cutoff(ref):
    assert intent("wen is my next medicin", ref) == "her_day.next"
    assert intent("when is the nxt call", ref) == "her_day.next"
    assert intent("xyz abc next", ref) == "unknown"


def test_urgent_words_win_over_everything(ref):
    assert intent("can I eat sweets, I can't breathe", ref) == "urgent"
    assert router.route("", ref).method == "none"


def test_phrase_files_have_the_same_keys_and_no_diagnosis_wording():
    en, hi = phrases.table("en", DATA), phrases.table("hi", DATA)
    assert set(hi) <= set(en)
    assert set(en) - set(hi) <= {k for k in en if k.startswith("gloss_")}
    for table in (en, hi):
        for key, value in table.items():
            low = value.lower()
            assert "diagnos" not in low and "you have" not in low, key
            assert not any(w in low for w in ("is safe", "not safe", "is unsafe")), key
    for key in ("food_tail", "missed_dose"):
        assert "doctor or pharmacist" in en[key].lower() or "doctor" in en[key].lower()
    assert en["food_tail"].lower().rstrip(".").endswith("check with your doctor or pharmacist")
    assert en["unknown_relay"] == "I'm not sure about that. I've asked your family."
    assert en["no_info_relay"] == "I don't have information on that. I've asked your family."
    assert en["told_family"] == "I've told your family."


def test_food_answers_come_only_from_a_matching_rule(ref):
    profile = {"allergies": [], "conditions": ["Diabetes"], "diet": []}
    assert [f.rule_id for f in answers.food_flags(profile, "can I eat sweets")] == ["food_diabetes_sugar"]
    assert answers.food_flags(profile, "can I eat rice") == []
    assert answers.food_flags({"allergies": [], "conditions": [], "diet": []}, "can I eat sweets") == []
    assert answers.food_flags(profile, "can I take Dolo with this") == []


def test_every_rule_flag_renders_without_diagnosis_wording():
    profile_all = {"allergies": ["penicillin", "sulfa", "aspirin", "peanut", "milk", "egg", "shellfish"],
                   "conditions": ["kidney disease", "ulcer", "asthma", "high blood pressure", "diabetes"], "diet": []}
    seen = 0
    for rule in answers._rules():
        words = [w for lang in ("en", "hinglish") for w in rule["match"].get(lang, [])]
        for word in words[:3]:
            for flag in answers.food_flags(profile_all, f"can I take {word}"):
                seen += 1
                for lang in ("en", "hi"):
                    lead = phrases.line(lang, "food_flag", DATA, subject=flag.subject)
                    assert "diagnos" not in lead.lower() and "you have" not in lead.lower()
    assert seen > 10
