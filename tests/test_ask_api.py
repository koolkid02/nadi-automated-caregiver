"""Ask Nadi through POST /api/app/ask: answers from records and rules, the family relay, consent and the family's switches."""

import copy
import json

import pytest

from app.db.connection import connect
from tests.test_ask_eval import PROFILE, _ready
from tests.test_dose_flow import agree_setup, rows
from tests.test_setup_flow import open_chat_client


def ask(client, text):
    res = client.post("/api/app/ask", json={"text": text})
    assert res.status_code == 200, res.text
    return res.json()


def cards(client):
    return rows(client, "SELECT id, type, severity, title, title_hi, body, quote, quote_lang, quote_en, count, status FROM alerts WHERE type = 'family_message' ORDER BY id")


def questions(client):
    return rows(client, "SELECT text, created_at FROM family_questions ORDER BY id")


@pytest.fixture
def en(rx_open):
    return _ready(rx_open, "en")


@pytest.fixture
def hi(rx_open):
    return _ready(rx_open, "hi")


def put_rules(client, **rules):
    body = copy.deepcopy(PROFILE)
    body["patient"]["language"] = client.get("/api/patient").json()["patient"]["language"]
    body["meals"] = client.get("/api/setup/profile").json()["meals"]
    body["rules"].update(rules)
    res = client.put("/api/setup/profile", json=body)
    assert res.status_code == 200, res.text


# -- her_day and her_medicines: the patient's own records ---------------------------------------------------------


def test_next_and_stock_come_from_the_records(en):
    assert ask(en, "when is my next medicine")["answer"] == "I will call you next at 9:00 PM for Dolo 650, after dinner."
    body = ask(en, "how many tablets are left")
    assert body["intent"] == "her_day.stock" and body["source"] == "record"
    assert body["answer"] == "Dolo 650: about 10 days left, until about 8 December."


def test_the_stock_question_with_no_count_goes_to_the_family(en):
    conn = connect(en.app.state.settings.db_path)
    conn.execute("UPDATE medicines SET stock_left = NULL, daily_qty = NULL")
    conn.commit()
    conn.close()
    body = ask(en, "how many tablets are left")
    assert body["answer"] == "I don't have a tablet count for your medicines. I've told your family."
    assert len(cards(en)) == 1


def test_took_today_reads_the_dose_slots(en):
    assert ask(en, "did I take my morning tablet")["answer"] == "I have no dose record for breakfast yet today."
    en.post("/api/demo/time-travel")  # the next ring group is a dose slot
    conn = connect(en.app.state.settings.db_path)
    conn.execute("UPDATE dose_slots SET status = 'taken', day = ?", ("2026-11-28",))
    conn.commit()
    conn.close()
    body = ask(en, "did I take my tablets today")
    assert body["source"] == "record" and "taken" in body["answer"]


def test_medicine_facts_from_the_prescription_rows(en):
    assert ask(en, "should I take this before or after food")["answer"].startswith("Dolo 650: take it after food.")
    assert ask(en, "how many tablets do I take")["answer"].startswith("Dolo 650: 1 at breakfast, 1 at dinner.")
    assert "until 2 December" in ask(en, "how long do I take this")["answer"]
    assert ask(en, "what is Dolo 650 for?")["answer"].startswith("Dolo 650:")


def test_a_missed_dose_gets_the_standard_line_and_no_timing_advice(en):
    body = ask(en, "I missed a dose, what now")
    assert body["answer"] == "Please do not take two doses together to make up for it. Please ask your doctor or pharmacist what to do."
    assert body["source"] == "phrase"


def test_hindi_answers_use_the_hindi_lines(hi):
    assert ask(hi, "कितनी गोली बची है")["answer"].startswith("Dolo 650: लगभग 10 दिन की बची है")
    assert ask(hi, "दवा लेना भूल गई")["answer"].startswith("कृपया छूटी हुई खुराक")


# -- food and mixing: only from the sourced rules ------------------------------------------------------------------


def test_a_matching_rule_gives_the_fixed_line_that_ends_with_the_check(en):
    body = ask(en, "can I eat sweets")
    assert body["source"] == "rules" and body["kind"] == "rules"
    assert body["answer"].endswith("Please check with your doctor or pharmacist.")
    assert "sweet" in body["answer"] and cards(en) == []


def test_no_matching_rule_says_so_and_asks_the_family(en):
    body = ask(en, "can I take paracetamol with this")
    assert body["answer"] == "I don't have information on that. I've asked your family."
    assert body["intent"] == "food_and_mixing" and body["source"] == "relay"
    assert len(cards(en)) == 1 and len(questions(en)) == 1


def test_no_health_notes_means_no_rule_answers(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    body = ask(client, "can I eat sweets")
    assert body["source"] == "relay" and "I don't have information on that" in body["answer"]


# -- the relay: family_questions and one info alert, once per day --------------------------------------------------


def test_reach_family_writes_the_question_and_one_info_alert(en):
    body = ask(en, "tell my daughter to call me")
    assert body["answer"] == "I've told your family." and body["intent"] == "reach_family"
    [card] = cards(en)
    assert card["severity"] == "info" and card["status"] == "open"
    assert card["title"] == "Amma asked" and card["body"] == 'Amma asked: "tell my daughter to call me"'
    assert card["quote"] == "tell my daughter to call me" and card["quote_lang"] == "en"
    assert questions(en)[0]["text"] == "Amma: tell my daughter to call me"


def test_a_hindi_quote_keeps_the_words_and_an_english_gloss(hi):
    ask(hi, "मेरी बेटी को बोलो फोन करे")
    [card] = cards(hi)
    assert card["quote"] == "मेरी बेटी को बोलो फोन करे" and card["quote_lang"] == "hi"
    assert card["quote_en"] == "Asked the family to get in touch or to pass on a message."
    assert card["title_hi"] == "Amma ने पूछा"


def test_the_same_question_twice_in_a_day_makes_one_card_and_one_question(en):
    for _ in range(3):
        assert ask(en, "the doctor was rude to me yesterday")["answer"] == "I'm not sure about that. I've asked your family."
    [card] = cards(en)
    assert card["count"] == 3 and len(questions(en)) == 1
    ask(en, "the doctor was rude to me today")
    assert len(cards(en)) == 2 and len(questions(en)) == 2


def test_the_caregiver_alerts_screen_lists_the_card_in_needs_now(en):
    ask(en, "the doctor was rude to me yesterday")
    listed = en.get("/api/alerts").json()
    assert any(a["type"] == "family_message" and a["tab"] == "alerts" for a in listed["alerts"])


def test_phone_numbers_are_removed_from_the_stored_words(en):
    ask(en, "tell my son to call me on 9876501234")
    [card] = cards(en)
    assert "9876501234" not in json.dumps(card) and "9876501234" not in json.dumps(questions(en))


def test_without_the_caregiver_view_consent_nothing_is_written_and_nothing_is_promised(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    conn = connect(client.app.state.settings.db_path)
    conn.execute("UPDATE patients SET consent_caregiver_view = 0")
    conn.commit()
    conn.close()
    body = ask(client, "tell my daughter to call me")
    assert body["answer"].startswith("I can't reach your family from here")
    assert cards(client) == [] and questions(client) == []
    assert ask(client, "the doctor was rude to me yesterday")["answer"] == "I'm not sure about that. Please ask your family or your doctor."


# -- small talk, feelings, urgent ------------------------------------------------------------------------------------


def test_time_and_date_come_from_the_app_clock(en):
    assert ask(en, "what time is it")["answer"] == "It is 3:00 PM."
    assert ask(en, "what day is it")["answer"] == "Today is Saturday, 28 November."


def test_who_are_you_says_it_is_automated(en):
    assert ask(en, "who are you")["answer"].startswith("I'm Nadi, an automated assistant.")


def test_loneliness_is_answered_warmly_and_the_family_is_told_when_the_feeling_switch_is_on(en):
    body = ask(en, "I am lonely")
    assert body["answer"].endswith("I've let your family know.")
    [card] = cards(en)
    assert card["title"] == "Amma feels lonely" and card["severity"] == "info"


def test_loneliness_with_the_feeling_switch_off_tells_no_one(en):
    put_rules(en, feeling=False)
    body = ask(en, "I am lonely")
    assert "let your family know" not in body["answer"] and cards(en) == []


def test_a_feeling_gets_one_line_and_is_not_diagnosed(en):
    body = ask(en, "my knee hurts")
    assert body["intent"] == "feeling" and "diagnos" not in body["answer"].lower()


def test_urgent_words_are_never_answered_casually(en):
    body = ask(en, "I have chest pain, can I eat sweets")
    assert body["kind"] == "warning" and body["answer"].startswith("I'm alerting") and body["answer"].endswith("call 108.")
    assert rows(en, "SELECT COUNT(*) AS n FROM alerts WHERE kind = 'warning'")[0]["n"] == 1
    assert cards(en) == []


def test_no_plan_yet_the_family_message_and_small_talk_still_work(rx_open):
    client = open_chat_client(rx_open)
    client.put("/api/patient", json={**client.get("/api/patient").json()["patient"], "consent_calls": True, "consent_caregiver_view": True})
    assert ask(client, "what time is it")["intent"] == "small_talk.time"
    assert ask(client, "tell my daughter to call me")["answer"] == "I've told your family."
    assert ask(client, "when is my next medicine")["kind"] == "talk"  # no plan: the help line, not an invented answer


def test_the_reply_names_its_intent_and_source(en):
    body = ask(en, "who are you")
    assert body["intent"] == "small_talk.who" and body["source"] == "phrase"


def test_the_public_entry_for_other_callers(en):
    from app.ask import ask as ask_text

    state = en.app.state
    conn = connect(state.settings.db_path)
    try:
        patient = dict(conn.execute("SELECT * FROM patients WHERE id = 1").fetchone())
        reply = ask_text(conn, patient, "what time is it", now=state.clock.now(), ref=state.ref)
        assert reply.text == "It is 3:00 PM." and reply.source == "clock"
        assert ask_text(conn, patient, "I have chest pain", now=state.clock.now(), ref=state.ref) is None
    finally:
        conn.close()
