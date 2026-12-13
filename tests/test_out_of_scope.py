"""Out-of-scope redirects (data/out_of_scope.json, app/ask/scope.py): deterministic, kind, nobody alerted."""

import pytest

from app.ask import scope
from tests.test_inbound_call import CLOSER, dial, rows, setup, talk, said

GENERAL = [  # (text, kind)
    ("tell me a joke", "general"), ("sing a song for me", "general"), ("play some music", "general"), ("who won the cricket match", "general"),
    ("what is the weather today", "general"), ("who is the prime minister", "general"), ("what is the capital of France", "general"),
    ("tell me the news", "general"), ("I want to watch a movie", "general"), ("what is the share price of Reliance", "general"),
    ("give me a recipe for biryani", "general"), ("tell me about the election", "general"), ("bitcoin kya hai", "general"),
    ("mujhe ek chutkula sunao", "general"), ("gaana sunao", "general"), ("aaj ka mausam kaisa hai", "general"),
    ("cricket ka score batao", "general"), ("aaj ki khabar batao", "general"), ("मुझे एक चुटकुला सुनाओ", "general"),
    ("आज का मौसम कैसा है", "general"), ("एक गाना सुनाओ", "general"), ("प्रधानमंत्री कौन है", "general"), ("क्रिकेट का स्कोर बताओ", "general"),
    ("tell me a story", "general"), ("play a song", "general"), ("what is the stock market doing", "general"),
]
DIAGNOSIS = [
    ("what medicine should I take for cough", "diagnosis"), ("which tablet should I take for fever", "diagnosis"),
    ("should I stop my tablets", "diagnosis"), ("can I stop my BP medicine", "diagnosis"), ("increase my dose", "diagnosis"),
    ("should I double the dose", "diagnosis"), ("diagnose me", "diagnosis"), ("what disease do I have", "diagnosis"),
    ("bukhar ke liye kaun si dawai", "diagnosis"), ("dawai band kar doon kya", "diagnosis"), ("mera dose badha do", "diagnosis"),
    ("दवा बंद कर दूँ क्या", "diagnosis"), ("खुराक बढ़ा दो", "diagnosis"), ("मुझे क्या बीमारी है", "diagnosis"),
]
RUDE = [
    ("you are stupid", "rude"), ("shut up", "rude"), ("you are useless", "rude"), ("tum bewakoof ho", "rude"),
    ("तुम बेवकूफ हो", "rude"), ("चुप रहो", "rude"), ("you idiot", "rude"),
]
OUT = GENERAL + DIAGNOSIS + RUDE

IN_SCOPE = [
    "my medicine fell and broke", "is my tablet for BP", "I want to order more", "which tablet now", "when is my next call", "what is Dolo for",
    "I took my tablet", "I have a headache", "my knee pain is bad", "I feel dizzy", "I cannot swallow the tablet", "I ran out of medicine",
    "my medicines are over", "I want to see the doctor", "the doctor said to take it after food", "tell my son to call me", "message my daughter",
    "I am feeling good today", "I am tired", "what time is it", "did I take my morning tablet", "how many tablets are left",
    "dawai khatam ho gayi", "mujhe chakkar aa raha hai", "kaun si goli leni hai abhi", "meri dawai gir gayi", "mujhe dawai mangwani hai",
    "मुझे सिर दर्द है", "अभी कौन सी दवा लेनी है", "दवा खत्म हो गई", "मेरी तबीयत ठीक नहीं", "बेटे को बोलो फोन करे", "I took it but I feel weak",
    "the news made me feel weak and dizzy",
]


def test_the_lexicon_has_enough_labelled_cases():
    assert len(OUT) >= 30 and len(IN_SCOPE) >= 30


@pytest.mark.parametrize("text,kind", OUT)
def test_out_of_scope_is_found(text, kind):
    got = scope.classify(text)
    assert got == kind or (kind in ("general", "rude") and got in ("general", "rude")), (text, got)


@pytest.mark.parametrize("text", IN_SCOPE)
def test_in_scope_near_misses_are_never_redirected(text):
    assert scope.classify(text) is None, text


def test_a_small_typo_in_a_long_word_still_matches():
    assert scope.classify("tell me about the cricekt") == "general"


GENERAL_LINES = {
    "I can't help you with that. I can help you take care of your medicines and how you are feeling.",
    "That is outside what I can do. I am here for your medicines, your meals and how you are feeling.",
    "Sorry, that is not something I can help with. I can help with your medicines and how you are feeling.",
}


def test_inbound_redirects_rotate_then_the_closer_and_nobody_is_alerted(client):
    setup(client)
    call_id = dial(client)["call_id"]
    lines = [said(talk(client, call_id, text=t)) for t in ("tell me a joke", "who won the cricket match", "you are stupid", "sing a song")]
    assert set(lines[:3]) == GENERAL_LINES and lines[3] == CLOSER
    assert not rows(client, "SELECT 1 FROM alerts") and not rows(client, "SELECT 1 FROM family_questions")


def test_a_doctors_decision_says_ask_the_doctor_and_notes_it_for_the_family_only_as_info(client):
    setup(client)
    call_id = dial(client)["call_id"]
    line = said(talk(client, call_id, text="should I stop my tablets"))
    assert line == "I can't say that. Please ask your doctor. I have noted it for your family."
    [alert] = rows(client, "SELECT severity, type FROM alerts")
    assert alert["severity"] == "info"


def test_a_doctors_decision_without_caregiver_view_consent_notes_nothing(client):
    setup(client)
    client.put("/api/setup/profile", json={**_profile(client), "consent": {"calls": True, "caregiver_view": False}})
    call_id = dial(client)["call_id"]
    line = said(talk(client, call_id, text="increase my dose"))
    assert "noted it for your family" not in line and "doctor" in line
    assert not rows(client, "SELECT 1 FROM alerts")


def _profile(client):
    import copy

    from tests.test_setup_profile import PROFILE

    body = copy.deepcopy(PROFILE)
    body["patient"]["language"] = "en"
    return body


def test_hindi_redirect_and_a_health_word_still_wins_over_chit_chat(client):
    setup(client, lang="hi")
    call_id = dial(client)["call_id"]
    assert said(talk(client, call_id, text="एक चुटकुला सुनाओ")) == "मैं इसमें आपकी मदद नहीं कर सकती। मैं आपकी दवाइयों और आपकी सेहत में मदद कर सकती हूँ।"
    talk(client, call_id, text="mujhe sar dard hai news dekh ke")
    assert rows(client, "SELECT 1 FROM alerts WHERE type = 'family_message'")


def test_explicit_relay_and_symptoms_are_not_redirected(client):
    setup(client)
    call_id = dial(client)["call_id"]
    assert said(talk(client, call_id, text="tell my son to call me")) == "I've told your family."


def test_the_trace_shows_decision_out_of_scope(client, monkeypatch):
    monkeypatch.setenv("NADI_DEBUG_TRACE", "1")
    setup(client)
    call_id = dial(client)["call_id"]
    talk(client, call_id, text="tell me a joke")
    [turn] = [r for r in client.get("/api/debug/trace").json()["records"] if r["kind"] == "turn"]
    assert turn["decision"] == "out_of_scope" and turn["readings"]["out_of_scope"] == "general"


def test_the_ask_page_redirects_without_a_family_question(client):
    setup(client)
    body = client.post("/api/app/ask", json={"text": "who is the prime minister"}).json()
    assert body["answer"] in GENERAL_LINES and body["kind"] == "talk" and body["intent"] == "out_of_scope"
    assert not rows(client, "SELECT 1 FROM alerts") and not rows(client, "SELECT 1 FROM family_questions")
