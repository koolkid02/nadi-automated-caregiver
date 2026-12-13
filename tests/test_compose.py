"""One utterance, several meanings: the deterministic composer answers every one of them in a fixed order (calls/compose.py)."""

import pytest

from app.alerts import rules
from app.calls import compose
from tests import test_inbound_call as inbound
from tests import test_welcome_checkin as welcome
from tests.test_checkins import ring as ring_with_lunch
from tests.test_dose_flow import agree_setup, next_slot, reach_meds, rows
from tests.test_dose_voice import turns_of, voice
from tests.test_setup_flow import open_chat_client
from tests.test_setup_voice import ScriptedSTT, use_stt

SENTENCE = "Oh, I am feeling good. I took my medicines, and I need to order more medicines."
HINGLISH = "main theek hoon, dawai le li, aur dawai mangwani hai"
HINDI = "मैं ठीक हूँ, मैंने दवा ले ली, और मुझे और दवा मंगवानी है"
ORDER = {"en": "I have asked your family to order more medicines.", "hi": "मैंने आपके परिवार से और दवाइयाँ मँगवाने के लिए कह दिया है।"}
GOOD = {"en": ("I'm glad you're feeling good.", "That's lovely to hear."), "hi": None}


def call(rx_open, text, lang="en"):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT(text))
    agree_setup(client)
    if lang == "hi":
        client.put("/api/patient", json={**client.get("/api/patient").json()["patient"], "language": "hi"})
    call_id = next_slot(client)["call_id"]
    turn = reach_meds(client, call_id)
    return client, call_id, voice(client, call_id, turn["version"]).json()


def texts(body):
    return [s["text"] for s in body["say"]]


def order_alerts(client):
    return rows(client, "SELECT count FROM alerts WHERE type = 'refill_request'")


@pytest.mark.parametrize("sentence,lang", [(SENTENCE, "en"), (HINGLISH, "en"), (HINGLISH, "hi"), (HINDI, "hi")])
def test_dose_feeling_and_order_in_one_breath_are_all_spoken_and_all_recorded(rx_open, sentence, lang):
    client, call_id, body = call(rx_open, sentence, lang)
    said = texts(body)
    assert any(t == ORDER[lang] for t in said), said
    assert said.index(ORDER[lang]) == 1 or (len(said) > 1 and said[0] != ORDER[lang])  # the dose line comes first
    assert body["say"][0]["phrase_id"].startswith("dose_taken")
    assert len(said) == len(set(said)) and len(said) == 3  # dose, order, feeling: no duplicate, nothing else
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "taken"
    assert len(order_alerts(client)) == 1 and order_alerts(client)[0]["count"] == 1  # one card, not two
    intents = {r["intent"] for r in rows(client, "SELECT intent FROM call_events")}
    assert {"took_dose", "order_request", "feeling"} <= intents
    assert rows(client, "SELECT value FROM activity_events WHERE kind = 'feeling'")[0]["value"] == "good"
    logged = [t["text"] for t in turns_of(client, call_id) if t["speaker"] == "nadi" and t["text"] and "Hello" not in t["text"]]
    assert said == logged[-len(said):]  # every spoken line is in call_turns


def test_the_order_line_sits_between_the_dose_line_and_the_feeling_line(rx_open):
    _, _, body = call(rx_open, SENTENCE)
    ids = [s["phrase_id"] for s in body["say"]]
    assert ids[0].startswith("dose_taken") and ids[1] == "ack_order_request" and ids[2].startswith("ack_feeling_good")


def test_taken_and_a_question_gets_the_dose_line_and_one_answer(rx_open):
    client, _, body = call(rx_open, "I took it, and when is my next tablet?")
    assert body["say"][0]["phrase_id"].startswith("dose_taken")
    answers = [s for s in body["say"] if s["phrase_id"] is None]
    assert len(answers) == 1 and answers[0]["text"]
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "taken"
    assert not rows(client, "SELECT 1 FROM alerts WHERE type = 'refill_request'")


def test_feeling_and_a_question_without_a_dose_answer_it_and_ask_the_dose_again(rx_open):
    client, _, body = call(rx_open, "I am fine, when is my next tablet?")
    ids = [s["phrase_id"] for s in body["say"]]
    assert ids[0] is None and ids[1].startswith("ack_feeling_good")  # the answer, then the feeling
    assert ids[-1].startswith("dose_ask") and body["ended"] is False
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] != "taken"


def test_an_unknown_non_health_question_is_not_passed_to_the_family(rx_open):
    client, _, body = call(rx_open, "I took it, and why is the sky blue?")
    assert body["say"][0]["phrase_id"].startswith("dose_taken")
    assert "asked your family" not in " ".join(texts(body)) and "not sure" not in " ".join(texts(body))
    assert not rows(client, "SELECT 1 FROM alerts WHERE type = 'family_message'")


def test_three_meanings_are_trimmed_to_three_sentences_feeling_goes_first(rx_open):
    client, _, body = call(rx_open, "I am feeling good, I took it, I need to order more medicines and when is my next tablet?")
    ids = [s["phrase_id"] for s in body["say"]]
    assert len(ids) == 3 and ids[0].startswith("dose_taken") and ids[1] == "ack_order_request" and ids[2] is None
    assert rows(client, "SELECT value FROM activity_events WHERE kind = 'feeling'")  # not spoken, still recorded


def test_no_order_claim_when_the_card_was_not_made(rx_open, monkeypatch):
    monkeypatch.setattr(rules, "refill_request_alert", lambda *a, **k: None)
    client, _, body = call(rx_open, SENTENCE)
    assert "ack_order_request" not in [s["phrase_id"] for s in body["say"]]
    assert not order_alerts(client)
    assert body["say"][0]["phrase_id"].startswith("dose_taken")


def test_an_urgent_word_short_circuits_everything_else(rx_open):
    client, _, body = call(rx_open, "I took my medicines, I have chest pain and I need to order more medicines")
    assert body["ended"] is True
    assert not any(s["phrase_id"] in ("ack_order_request", "ack_feeling_good") for s in body["say"])
    assert not any("order more" in t for t in texts(body))


def test_a_symptom_keeps_its_flow_and_nothing_else_is_composed(rx_open):
    client, _, body = call(rx_open, "my knee hurts and I need to order more medicines")
    assert [s["phrase_id"] for s in body["say"]][0] == "sym_alert"
    assert "ack_order_request" not in [s["phrase_id"] for s in body["say"]]
    assert [o["id"] for o in body["options"]] == ["esc_doctor", "esc_hospital", "esc_no"]


@pytest.mark.checkins
def test_no_second_dose_question_after_a_taken(rx_open):
    from tests.test_dose_flow import said as said_of

    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT(SENTENCE))
    call_id, turn = ring_with_lunch(client, lunch="00:01")
    body = voice(client, call_id, turn["version"]).json()
    assert body["say"][0]["phrase_id"].startswith("dose_taken")
    assert len({s["text"] for s in body["say"]}) == len(body["say"])
    assert "Have you taken" not in said_of(body) and not any(s["phrase_id"].startswith("dose_ask") for s in body["say"] if s["phrase_id"])
    assert body["say"][-1]["phrase_id"].startswith("checkin_")  # the next question, once, last


# -- the welcome check-in and the inbound call ------------------------------------------------------------------------


@pytest.mark.checkins
def test_the_welcome_check_in_answers_the_order_and_the_feeling(client):
    call_id, _ = welcome.start(client)
    turn = welcome.talk(client, call_id, "I am feeling good and I need to order more medicines")
    said = [s["text"] for s in turn["say"]]
    assert ORDER["en"] in said and any(t in said for t in GOOD["en"])
    assert len(order_alerts(client)) == 1


def test_the_inbound_call_answers_good_order_and_a_question_together(client):
    inbound.setup(client)
    call_id = inbound.dial(client)["call_id"]
    turn = inbound.talk(client, call_id, text="I am fine, I need to order more medicines, and what time is it?")
    ids = [s["phrase_id"] for s in turn["say"]]
    assert ids[0] == "ack_order_request" and len(ids) == 3 and ids[1] is None  # order, the time, then the feeling
    assert len(order_alerts(client)) == 1


def test_the_inbound_call_keeps_a_plain_question_as_it_was(client):
    inbound.setup(client)
    call_id = inbound.dial(client)["call_id"]
    turn = inbound.talk(client, call_id, text="what time is it")
    assert len(turn["say"]) == 1 and turn["say"][0]["phrase_id"] is None


def test_compose_hands_lines_back_untouched_for_an_urgent_text():
    from app.calls.turns import Say

    line = Say(text="x", lang="en")
    out = compose.compose(None, {}, "I have chest pain and order medicines", ref=__import__("app.refdata.loader", fromlist=["x"]).get_reference_data(
        __import__("pathlib").Path("data")), lang="en", now=None, feeling=[line])
    assert out.says == [line] and out.parts == ()


@pytest.mark.checkins
def test_medicines_are_over_in_a_taken_reply_records_the_dose_and_tells_the_family(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("I did take the medicines, but they are over right now."))
    agree_setup(client)
    call_id = next_slot(client)["call_id"]
    turn = reach_meds(client, call_id)
    done = voice(client, call_id, turn["version"]).json()
    spoken = " ".join(s["text"] for s in done["say"])
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "taken"
    assert rows(client, "SELECT 1 FROM alerts WHERE type = 'refill_request'"), "no refill request was raised"
    assert "asked your family to order" in spoken, spoken
