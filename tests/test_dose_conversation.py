"""The scripted dose-call conversation of D-P5 (plan 03-05): the meal question, the food question, the 30-minute call-back.

Demo mode, the app clock at Sat 28 Nov 2026 15:00 IST, the printed sample agreed at the profile times (Pan 40 before
breakfast 07:30, Dolo 650 after breakfast 08:30 and after dinner 21:00). Everything is tapped; no provider is called.
The pure table tests at the bottom run advance and replay on their own.
"""

from datetime import timedelta

import pytest

from app.calls import dose
from app.calls.dose_store import CALLBACK_AFTER
from app.refdata.loader import get_reference_data
from tests.test_dose_flow import agree_setup, dose_reply, next_slot, rows, said
from tests.test_dose_tick import slot, when
from tests.test_setup_flow import open_chat_client


def answer(client, call_id: int) -> dict:
    res = client.post(f"/api/calls/{call_id}/answer")
    assert res.status_code == 200, res.text
    return res.json()


def ids(turn: dict) -> list[str]:
    return [option["id"] for option in turn["options"]]


def phrases(turn: dict) -> list[str]:
    return [line["phrase_id"] for line in turn["say"]]


def tap(client, call_id: int, turn: dict, option_id: str) -> dict:
    res = dose_reply(client, call_id, option_id, turn["version"])
    assert res.status_code == 200, res.text
    return res.json()


def ring_dinner(client) -> tuple[int, dict]:
    """Agree the setup, ring the 21:00 after-dinner call and answer it; returns (call_id, the meal question's turn)."""
    agree_setup(client)
    ring = next_slot(client)
    assert ring["rang"] is True
    return ring["call_id"], answer(client, ring["call_id"])


# -- the tracer: greeting, meal question, Eaten, Skip, the medicines, Taken ---------------------------------------


def test_the_after_dinner_call_asks_about_dinner_and_eaten_then_skip_lead_to_the_medicines(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring_dinner(client)

    assert phrases(turn) == ["dose_greet", "dose_meal_ask"]
    assert turn["say"][0]["text"].startswith("Namaste ") and "Did you have your dinner?" == turn["say"][1]["text"]
    patient = client.get("/api/patient").json()["patient"]
    assert patient["name"] in turn["say"][0]["text"]
    assert "dinner" in said(turn) and ids(turn) == ["eaten", "not_eaten"] and turn["version"] == 0

    food = tap(client, call_id, turn, "eaten")
    assert phrases(food) == ["dose_food_ask"] and said(food) == "What did you have?"
    assert ids(food) == ["skip"] and food["ended"] is False and food["version"] == 1

    meds = tap(client, call_id, food, "skip")
    assert phrases(meds) == ["dose_meds"]
    text = said(meds)
    assert "Dolo 650" in text and "one tablet" in text and "after dinner" in text
    assert text == "It's time for your medicines: Dolo 650, one tablet, after dinner. Have you taken them?"
    assert ids(meds) == ["taken", "not_yet"] and meds["version"] == 2

    done = tap(client, call_id, meds, "taken")
    assert said(done) == "Thank you." and done["ended"] is True and done["options"] == []
    assert slot(client)["status"] == "taken"
    patients = rows(client, f"SELECT intent, intent_source, text FROM call_turns WHERE call_id = {call_id} AND speaker = 'patient' ORDER BY seq")
    assert [(p["intent"], p["intent_source"], p["text"]) for p in patients] == [
        ("eaten", "tap", "Eaten"), ("skip", "tap", "Skip"), ("taken", "tap", "Taken"),
    ]


# -- Not yet at the meal question: one call-back 30 minutes later --------------------------------------------------


def test_not_yet_at_the_meal_question_ends_the_call_and_brings_one_call_back_30_minutes_later(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring_dinner(client)

    done = tap(client, call_id, turn, "not_eaten")
    assert phrases(done) == ["dose_not_eaten"] and said(done) == "Have your dinner, I'll call you again in 30 minutes."
    assert done["ended"] is True and done["options"] == []
    call = rows(client, f"SELECT outcome, ended_at FROM calls WHERE id = {call_id}")[0]
    assert call["outcome"] == "not_eaten"
    waiting = slot(client)
    assert waiting["status"] == "waiting"  # the not-eaten call is never a miss
    assert when(waiting["recall_at"]) == when(call["ended_at"]) + CALLBACK_AFTER
    assert CALLBACK_AFTER == timedelta(minutes=30)

    jump = next_slot(client)
    assert jump["jumped_to"]["label"] == "Call-back" and jump["rang"] is True
    back = answer(client, jump["call_id"])
    assert phrases(back) == ["dose_recall_open"] and ids(back) == ["taken", "not_yet"]  # no meal question again
    assert said(back) == "This is Nadi again. Have you taken your medicines now: Dolo 650, one tablet, after dinner?"
    assert tap(client, jump["call_id"], back, "taken")["ended"] is True
    assert slot(client)["status"] == "taken"
    assert [c["attempt_no"] for c in rows(client, "SELECT attempt_no FROM calls WHERE kind = 'dose' ORDER BY id")] == [1, 2]


def test_a_call_back_that_also_ends_without_taken_makes_the_slot_missed(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring_dinner(client)
    tap(client, call_id, turn, "not_eaten")
    assert slot(client)["status"] == "waiting"

    jump = next_slot(client)
    back = answer(client, jump["call_id"])
    done = tap(client, jump["call_id"], back, "not_yet")
    assert phrases(done) == ["dose_not_yet_final"]
    assert slot(client)["status"] == "missed"  # only now: the call-back is the slot's one re-call
    assert len(rows(client, "SELECT id FROM calls WHERE kind = 'dose'")) == 2


# -- before-food and other calls with no meal question -------------------------------------------------------------


def test_the_before_food_call_opens_with_the_before_line_and_asks_no_meal_question(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring_dinner(client)
    meds = tap(client, call_id, tap(client, call_id, turn, "eaten"), "skip")
    tap(client, call_id, meds, "taken")

    ring = next_slot(client)  # Sun 07:30, before breakfast: Pan 40
    assert ring["rang"] is True and ring["jumped_to"]["label"] == "Before breakfast"
    before = answer(client, ring["call_id"])
    assert phrases(before) == ["dose_before_open"] and ids(before) == ["taken", "not_yet"]
    assert said(before) == "Hello, this is Nadi. Before your breakfast, please take Pan 40, one tablet. Have you taken them?"
    tap(client, ring["call_id"], before, "taken")

    after = next_slot(client)  # Sun 08:30, after breakfast: Dolo 650 asks about breakfast
    assert after["jumped_to"]["label"] == "After breakfast"
    turn = answer(client, after["call_id"])
    assert phrases(turn) == ["dose_greet", "dose_meal_ask"] and "breakfast" in said(turn)


# -- no_speech and the taps of the current question ----------------------------------------------------------------


def test_no_speech_twice_at_the_meal_question_goes_on_to_the_medicines(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring_dinner(client)
    first = tap(client, call_id, turn, "no_speech")
    assert phrases(first) == ["dose_meal_ask_again"] and ids(first) == ["eaten", "not_eaten"] and first["ended"] is False
    assert said(first) == "Sorry, I didn't catch that. Did you have your dinner? Please say yes, or not yet."
    second = tap(client, call_id, first, "no_speech")
    assert phrases(second) == ["dose_meds"] and ids(second) == ["taken", "not_yet"]
    assert slot(client)["status"] == "calling"
    patients = rows(client, f"SELECT intent, intent_source, text FROM call_turns WHERE call_id = {call_id} AND speaker = 'patient' ORDER BY seq")
    assert [(p["intent"], p["intent_source"], p["text"]) for p in patients] == [("no_speech", "silence", None)] * 2


def test_no_speech_at_the_food_question_goes_on_and_at_the_medicine_question_is_never_taken(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring_dinner(client)
    food = tap(client, call_id, turn, "eaten")
    meds = tap(client, call_id, food, "no_speech")
    assert phrases(meds) == ["dose_meds"] and ids(meds) == ["taken", "not_yet"]  # the food question is never asked again

    again = tap(client, call_id, meds, "no_speech")
    assert phrases(again) == ["dose_ask_again"] and again["ended"] is False and ids(again) == ["taken", "not_yet"]
    assert slot(client)["status"] == "calling"
    hint = tap(client, call_id, again, "no_speech")
    assert phrases(hint) == ["dose_ask_again", "dose_tap_hint"]
    assert slot(client)["status"] == "calling"
    assert rows(client, f"SELECT outcome FROM calls WHERE id = {call_id}")[0]["outcome"] is None


def test_a_tap_the_current_question_does_not_offer_is_refused(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring_dinner(client)
    for option in ("taken", "not_yet", "skip", "nonsense"):
        assert dose_reply(client, call_id, option, turn["version"]).status_code == 422, option
    food = tap(client, call_id, turn, "eaten")
    for option in ("eaten", "not_eaten", "taken", "not_yet"):
        assert dose_reply(client, call_id, option, food["version"]).status_code == 422, option
    meds = tap(client, call_id, food, "skip")
    for option in ("eaten", "not_eaten", "skip"):
        assert dose_reply(client, call_id, option, meds["version"]).status_code == 422, option
    assert slot(client)["status"] == "calling"


def reloaded_matches(client, expected: dict) -> None:
    state = client.get("/api/phone/state").json()["call"]["turn"]
    assert [line["phrase_id"] for line in state["say"]] == phrases(expected)
    assert [line["text"] for line in state["say"]] == [line["text"] for line in expected["say"]]
    assert state["options"] == expected["options"] and state["version"] == expected["version"]


def test_a_reload_mid_conversation_shows_the_same_lines_and_taps(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring_dinner(client)
    reloaded_matches(client, turn)
    food = tap(client, call_id, turn, "eaten")
    reloaded_matches(client, food)
    meds = tap(client, call_id, food, "skip")
    reloaded_matches(client, meds)
    unclear = tap(client, call_id, meds, "no_speech")
    reloaded_matches(client, unclear)


# -- the pure conversation table ------------------------------------------------------------------------------------

REF = get_reference_data("data")


def item(name="Dolo 650", food="PC", brand="Dolo 650"):
    return dose.DoseItem(name=name, count=1, form="tablet", food=food, matched_brand=brand)


def script(*items, meal="dinner", phase="after", attempt=1, lang="en", name="Savitri"):
    return dose.Script(items=tuple(items or (item(),)), meal=meal, phase=phase, attempt=attempt, lang=lang, name=name)


def ph(lines) -> list[str]:
    return [line.phrase_id for line in lines]


def step(conv, intent, sc):
    return dose.advance(conv, intent, sc, REF)


def test_first_step_and_start_for_every_kind_of_group():
    asks = script()
    assert dose.first_step(asks) == "meal" and ph(dose.start(asks, REF).last) == ["dose_greet", "dose_meal_ask"]
    for meal in ("breakfast", "lunch"):
        assert dose.first_step(script(meal=meal)) == "meal"
    # A bedtime group and a food-independent-only after group start at the medicines with dose_open.
    bedtime = script(item(food=None), meal="bedtime", phase="at")
    independent = script(item(food=None))
    for sc in (bedtime, independent):
        assert dose.first_step(sc) == "meds" and ph(dose.start(sc, REF).last) == ["dose_open"]
    # Before food: its own opening, never a meal question; the call-back and re-call open with dose_recall_open.
    before = script(item(food="AC"), meal="breakfast", phase="before")
    assert dose.first_step(before) == "meds" and ph(dose.start(before, REF).last) == ["dose_before_open"]
    for attempt_script in (script(attempt=2), script(item(food="AC"), meal="breakfast", phase="before", attempt=2)):
        assert dose.first_step(attempt_script) == "meds" and ph(dose.start(attempt_script, REF).last) == ["dose_recall_open"]
    # One after-food medicine among others is enough to ask.
    assert dose.first_step(script(item(food="AC"), item("Pan 40", food="PC"))) == "meal"


def test_the_table_row_by_row():
    sc = script()
    meal = dose.start(sc, REF)

    eaten = step(meal, "eaten", sc)
    assert eaten.conv.step == "food" and ph(eaten.say) == ["dose_food_ask"] and eaten.outcome is None

    gone = step(meal, "not_eaten", sc)
    assert gone.outcome == "not_eaten" and ph(gone.say) == ["dose_not_eaten"]

    first = step(meal, "unclear", sc)
    assert first.conv.step == "meal" and first.conv.unclear == 1 and ph(first.say) == ["dose_meal_ask_again"]
    second = step(first.conv, "no_speech", sc)
    assert second.conv.step == "meds" and second.conv.unclear == 0 and ph(second.say) == ["dose_meds"]

    food = eaten.conv
    spoken = step(food, "food", sc)
    assert spoken.conv.step == "meds" and ph(spoken.say) == ["dose_food_reply", "dose_meds"]
    for intent in ("skip", "no_speech", "unclear"):
        went = step(food, intent, sc)
        assert went.conv.step == "meds" and ph(went.say) == ["dose_meds"] and went.outcome is None, intent

    meds = spoken.conv
    assert step(meds, "taken", sc).outcome == "taken" and ph(step(meds, "taken", sc).say) == ["dose_taken"]
    assert step(meds, "not_yet", sc).outcome == "not_yet" and ph(step(meds, "not_yet", sc).say) == ["dose_not_yet"]
    again = step(meds, "unclear", sc)
    assert again.conv.unclear == 1 and ph(again.say) == ["dose_ask_again"] and again.outcome is None
    hint = step(again.conv, "no_speech", sc)
    assert hint.conv.unclear == 2 and ph(hint.say) == ["dose_ask_again", "dose_tap_hint"]
    # An intent the question does not offer is unclear, never an outcome.
    assert step(meal, "taken", sc).outcome is None and step(meds, "eaten", sc).outcome is None


def test_the_final_goodbye_after_not_yet_on_the_second_call():
    sc = script(attempt=2)
    meds = dose.start(sc, REF)
    done = step(meds, "not_yet", sc)
    assert done.outcome == "not_yet" and ph(done.say) == ["dose_not_yet_final"]


def test_repeat_says_the_last_lines_again_and_changes_nothing_else():
    sc = script()
    meal = dose.start(sc, REF)
    said_again = step(meal, "repeat", sc)
    assert said_again.conv == meal and ph(said_again.say) == ["dose_greet", "dose_meal_ask"]
    unclear = step(meal, "unclear", sc).conv
    repeated = step(unclear, "repeat", sc)
    assert repeated.conv == unclear and ph(repeated.say) == ["dose_meal_ask_again"]


def test_which_one_explains_the_medicine_then_asks_the_current_question_again():
    sc = script(item("Dolo 650"), item("Pan 40", food="AC", brand="Pan 40"))
    meal = dose.start(sc, REF)
    one = step(meal, "which_one:0", sc)
    assert one.conv.step == "meal" and one.outcome is None
    assert ph(one.say) == ["dose_about", "setup_purpose", "dose_meal_ask"]
    assert one.say[0].text == "Dolo 650 is paracetamol 650 mg." and one.say[1].text == "It is for fever or pain."
    both = step(meal, "which_one:all", sc)
    assert ph(both.say)[0] == "dose_about" and ph(both.say).count("dose_about") == 2 and ph(both.say)[-1] == "dose_meal_ask"
    # The next repeat says the explanation again (every new conv.last is the say just produced).
    assert ph(step(one.conv, "repeat", sc).say) == ph(one.say)
    # The question that follows is the current one: at the medicine question it is dose_ask_again.
    meds = step(step(meal, "eaten", sc).conv, "skip", sc).conv
    assert ph(step(meds, "which_one:0", sc).say)[-1] == "dose_ask_again"
    food = step(meal, "eaten", sc).conv
    assert ph(step(food, "which_one:all", sc).say)[-1] == "dose_food_ask"


def test_an_unmatched_medicine_gets_no_more_details_and_a_sensitive_one_no_purpose():
    unknown = script(item("Zetaflox", brand=None))
    lines = step(dose.start(unknown, REF), "which_one:0", unknown).say
    assert ph(lines)[:2] == ["dose_about_unknown", "setup_advised"]
    assert lines[0].text == "I don't have more details about Zetaflox."
    assert lines[1].text == "Take it as advised by your doctor."
    sensitive = [row for row in REF.drugs if row.sensitivity != "none" and row.generic_ingredients]
    assert sensitive, "the reference data has no sensitive medicine to test with"
    brand = sensitive[0]
    sc = script(item(brand.brand, brand=brand.brand))
    said_lines = step(dose.start(sc, REF), "which_one:0", sc).say
    assert ph(said_lines)[:3] == ["dose_about", "setup_advised", "dose_meal_ask"]
    assert said_lines[1].text == "Take it as advised by your doctor."


def test_replay_rebuilds_the_conversation_from_the_stored_meanings():
    sc = script()
    conv = dose.replay(sc, [], REF)
    assert conv == dose.start(sc, REF)
    assert dose.replay(sc, ["eaten"], REF).step == "food"
    assert dose.replay(sc, ["eaten", "skip"], REF).step == "meds"
    assert dose.replay(sc, ["no_speech", "unclear"], REF).step == "meds"
    assert dose.replay(sc, ["unclear", "repeat"], REF).unclear == 1  # a repeat changes nothing
    assert dose.replay(sc, ["eaten", "food", "unclear", "which_one:0"], REF).unclear == 1
    # Rows written by the safety path (03-02) change nothing; the intents of an ended call end in the closing lines.
    assert dose.replay(sc, ["warning"], REF) == dose.start(sc, REF)
    ended = dose.replay(sc, ["eaten", "skip", "taken"], REF)
    assert ph(ended.last) == ["dose_taken"]


def test_step_options_and_labels():
    assert [o.id for o in dose.step_options("meal", "en")] == ["eaten", "not_eaten"]
    assert [o.label for o in dose.step_options("meal", "en")] == ["Eaten", "Not yet"]
    assert [o.label for o in dose.step_options("food", "en")] == ["Skip"]
    assert [o.label for o in dose.step_options("meds", "en")] == ["Taken", "Not yet"]
    assert [o.label for o in dose.step_options("meal", "hi")] == ["खा लिया", "अभी नहीं"]
    assert [o.label for o in dose.step_options("food", "hi")] == ["आगे बढ़ें"]
    assert dose.NO_SPEECH == "no_speech"


@pytest.mark.parametrize("lang", ["en", "hi"])
def test_every_conversation_phrase_exists_in_both_languages_with_the_same_slots(lang):
    import re

    en, other = REF.phrases["en"], REF.phrases[lang]
    for phrase_id in (
        "dose_greet", "dose_meal_ask", "dose_meal_ask_again", "dose_not_eaten", "dose_food_ask", "dose_food_reply",
        "dose_meds", "dose_before_open", "dose_about", "dose_about_unknown", "dose_confirm_taken",
        "meal_plain_breakfast", "meal_plain_lunch", "meal_plain_dinner",
    ):
        assert phrase_id in other, phrase_id
        assert set(re.findall(r"\{(\w+)\}", en[phrase_id])) == set(re.findall(r"\{(\w+)\}", other[phrase_id])), phrase_id
