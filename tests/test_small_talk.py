"""Small talk before a prescription (quick task quick-chat-home): the decision table, the fixed replies and the routes.

The table is hand-written from what a patient might say when they open Nadi, before the module it tests. Pure and
offline for the table (the real data directory); the routes run in demo mode with a saved profile and no plan.
"""

import json
from datetime import datetime
from pathlib import Path

import pytest

from app.calls import small_talk
from app.calls.slots import DEFAULT_MEAL_TIMES
from app.clock import IST
from app.db.connection import connect
from app.refdata.loader import get_reference_data
from app.rx.machine import Ctx
from app.rx.matcher import BrandMatcher
from tests.test_setup_flow import open_chat_client

DATA = Path("data")
NOW = datetime(2026, 11, 28, 15, 0, tzinfo=IST)

EN = {
    small_talk.GREETING: "Hi Asha! I'm Nadi. How can I help you today?",
    small_talk.HEALTH: "I hope you feel better soon. Please send me a photo of your prescription.",
    small_talk.OTHER: "I can help with your medicines. Please send a photo of your prescription, or type the medicine names.",
}


@pytest.fixture(scope="module")
def ref():
    return get_reference_data(DATA)


@pytest.fixture(scope="module")
def ctx(ref):
    return Ctx(ref=ref, matcher=BrandMatcher(ref), now=NOW, meals=dict(DEFAULT_MEAL_TIMES))


# (what the patient types or says, what it is)
TABLE = [
    # greetings, every word of the brief, in either script
    ("hi", small_talk.GREETING),
    ("Hi", small_talk.GREETING),
    ("Hi!", small_talk.GREETING),
    ("hello", small_talk.GREETING),
    ("Hey", small_talk.GREETING),
    ("hey there", small_talk.GREETING),
    ("namaste", small_talk.GREETING),
    ("Namaskar", small_talk.GREETING),
    ("good morning", small_talk.GREETING),
    ("Good Morning, Nadi", small_talk.GREETING),
    ("hello nadi ji", small_talk.GREETING),
    ("नमस्ते", small_talk.GREETING),
    ("नमस्कार।", small_talk.GREETING),
    ("हेलो", small_talk.GREETING),
    ("सुप्रभात", small_talk.GREETING),
    # the doctor, the prescription or medicines: the get-well line
    ("I went to the doctor", small_talk.HEALTH),
    ("doctor ne dawai di", small_talk.HEALTH),
    ("I have a prescription", small_talk.HEALTH),
    ("I need my medicine", small_talk.HEALTH),
    ("dawai", small_talk.HEALTH),
    ("मैं डॉक्टर के पास गया था", small_talk.HEALTH),
    ("मेरी दवाई कहाँ है", small_talk.HEALTH),
    ("मेरे पास पर्ची है", small_talk.HEALTH),
    # a real drugs.csv brand is a medicine line, with or without other words
    ("Dolo 650", small_talk.MEDICINES),
    ("Dolo 650 1-0-1 after food 5 days", small_talk.MEDICINES),
    ("dolo", small_talk.MEDICINES),
    ("Dolo 650\nPan 40", small_talk.MEDICINES),
    # anything else is the fixed help line, never a medicine
    ("what is the weather", small_talk.OTHER),
    ("tell me a joke", small_talk.OTHER),
    ("which tablet now", small_talk.OTHER),
    ("1-0-1 after food 5 days", small_talk.OTHER),
    ("thanks", small_talk.OTHER),
    ("ok", small_talk.OTHER),
    ("", small_talk.OTHER),
    ("   ", small_talk.OTHER),
    ("!!!", small_talk.OTHER),
]


@pytest.mark.parametrize(("text", "expected"), TABLE)
def test_route_text_table(ctx, text, expected):
    assert small_talk.route_text(text, ctx) == expected


def test_a_greeting_followed_by_a_real_sentence_is_not_a_bare_greeting():
    assert small_talk.is_greeting("hi nadi")
    assert not small_talk.is_greeting("hi how are you doing today")
    assert not small_talk.is_greeting("say hi")


def test_the_english_replies_are_the_fixed_lines(ref):
    for kind, line in EN.items():
        assert small_talk.reply(kind, "en", "Asha Devi", ref) == line


def test_the_greeting_uses_the_first_name_only(ref):
    assert small_talk.reply(small_talk.GREETING, "en", "Yashasva Swapank", ref) == "Hi Yashasva! I'm Nadi. How can I help you today?"
    assert small_talk.reply(small_talk.GREETING, "en", "", ref) == "Hi there! I'm Nadi. How can I help you today?"


def test_the_hindi_replies_are_fixed_and_the_file_says_not_native_reviewed(ref):
    assert small_talk.reply(small_talk.GREETING, "hi", "Asha Devi", ref) == "नमस्ते Asha! मैं Nadi हूँ। आज मैं आपकी कैसे मदद कर सकती हूँ?"
    for kind in (small_talk.HEALTH, small_talk.OTHER):
        line = small_talk.reply(kind, "hi", "Asha", ref)
        assert line and line != small_talk.reply(kind, "en", "Asha", ref)
        assert "{" not in line
    assert json.loads((DATA / "phrases_hi.json").read_text(encoding="utf-8"))["_meta"]["review"] == "not native-reviewed"


def test_every_small_talk_phrase_exists_in_both_languages(ref):
    for phrase_id in (small_talk.GREETING_ID, small_talk.HEALTH_ID, small_talk.OTHER_ID, "app_type_message", "app_busy"):
        assert ref.phrases["en"][phrase_id].strip()
        assert ref.phrases["hi"][phrase_id].strip()


# -- the routes -------------------------------------------------------------------------------------------


def ask(client, text):
    res = client.post("/api/app/ask", json={"text": text})
    assert res.status_code == 200, res.text
    return res.json()


def rows(client, sql):
    conn = connect(client.app.state.settings.db_path)
    try:
        return [dict(r) for r in conn.execute(sql).fetchall()]
    finally:
        conn.close()


def test_hi_before_any_prescription_is_answered_and_creates_nothing(rx_open):
    client = open_chat_client(rx_open)
    body = ask(client, "Hi")
    assert body["kind"] == "talk" and body["lang"] == "en"
    assert body["answer"] == "Hi Test! I'm Nadi. How can I help you today?"  # the fixture patient is "Test Patient"
    assert rows(client, "SELECT id FROM prescriptions") == []
    assert rows(client, "SELECT id FROM medicines") == []
    assert rows(client, "SELECT id FROM alerts") == []


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("I went to the doctor", EN[small_talk.HEALTH]),
        ("dawai", EN[small_talk.HEALTH]),
        ("what is the weather", EN[small_talk.OTHER]),
        ("1-0-1 after food", EN[small_talk.OTHER]),
    ],
)
def test_the_other_lines_before_a_prescription(rx_open, text, line):
    client = open_chat_client(rx_open)
    body = ask(client, text)
    assert (body["kind"], body["answer"]) == ("talk", line)
    assert rows(client, "SELECT id FROM prescriptions") == []


def test_a_hindi_patient_gets_the_hindi_greeting(rx_open):
    client = open_chat_client(rx_open, language="hi")
    body = ask(client, "नमस्ते")
    assert body["kind"] == "talk" and body["lang"] == "hi"
    assert body["answer"].startswith("नमस्ते Test!")


def test_a_medicine_line_is_handed_on_to_the_typed_flow(rx_open):
    client = open_chat_client(rx_open)
    body = ask(client, "Dolo 650 1-0-1 after food 5 days")
    assert (body["kind"], body["answer"]) == ("medicines", "")
    assert rows(client, "SELECT id FROM prescriptions") == []  # the page sends it on; the ask route never creates one


def test_a_warning_word_comes_first_even_before_a_prescription(rx_open):
    client = open_chat_client(rx_open)
    body = ask(client, "I have chest pain")
    assert (body["kind"], body["answer"]) == ("warning", "Please see a doctor right now. If it is serious, call 108.")
    alerts = rows(client, "SELECT kind, acknowledged_at FROM alerts")
    assert [a["kind"] for a in alerts] == ["warning"]
    ask(client, "chest pain again")
    assert len(rows(client, "SELECT id FROM alerts")) == 1  # one alert while one is unacknowledged


def test_hi_on_the_old_setup_chat_typed_path_is_small_talk_not_a_medicine(rx_open):
    client = open_chat_client(rx_open)
    res = client.post("/api/chat/typed", json={"text": "Hi"})
    assert res.status_code == 422
    assert res.json()["detail"] == "Hi Test! I'm Nadi. How can I help you today?"
    res = client.post("/api/chat/typed", json={"text": "I went to the doctor"})
    assert res.status_code == 422 and res.json()["detail"] == EN[small_talk.HEALTH]
    assert rows(client, "SELECT id FROM prescriptions") == []
    assert rows(client, "SELECT id FROM medicines") == []


def test_a_warning_on_the_typed_path_gets_the_108_line_and_an_alert(rx_open):
    client = open_chat_client(rx_open)
    res = client.post("/api/chat/typed", json={"text": "I cannot breathe"})
    assert res.status_code == 422
    assert res.json()["detail"] == "Please see a doctor right now. If it is serious, call 108."
    assert [a["kind"] for a in rows(client, "SELECT kind FROM alerts")] == ["warning"]
    assert rows(client, "SELECT id FROM prescriptions") == []


def test_a_real_medicine_on_the_typed_path_is_unchanged(rx_open):
    client = open_chat_client(rx_open)
    res = client.post("/api/chat/typed", json={"text": "Dolo 650 1-0-1 after food 5 days"})
    assert res.status_code == 200, res.text
    assert res.json()["stage"] == "calling"


def test_the_ask_config_offers_the_composer_before_a_plan(rx_open):
    client = open_chat_client(rx_open)
    config = client.get("/api/app/ask-config").json()
    assert config["enabled"] is False and config["chips"] == []  # no plan yet: no plan chips
    assert config["talk"] is True
    assert config["type_hint"] == "Type a message" and config["busy"] == "Please finish the prescription we are on first."


def test_the_ask_config_has_no_composer_without_a_profile(client):
    config = client.get("/api/app/ask-config").json()
    assert config["talk"] is False


def test_a_bare_greeting_after_a_saved_plan_greets_back_and_other_questions_stay_plan_scoped(rx_open):
    from tests.test_dose_flow import agree_setup

    client = open_chat_client(rx_open)
    agree_setup(client)
    body = ask(client, "Hi")
    assert (body["kind"], body["answer"]) == ("talk", "Hi Test! I'm Nadi. How can I help you today?")
    fixed = ask(client, "tell me about the weather")
    assert (fixed["kind"], fixed["answer"]) == ("relay", "I'm not sure about that. I've asked your family.")
