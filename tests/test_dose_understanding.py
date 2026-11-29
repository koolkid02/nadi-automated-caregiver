"""D-P7 on the dose call (plan 03-05): sarvam-105b may pick ONE meaning from a closed list for an unclear spoken reply.

A fake live LLM stands in for the model behind the real ScrubbedLLM; nothing here makes a live call. The model never
writes what the patient hears and never records a dose: a model "taken" is only ever a "just to check" question.
"""

import asyncio
import dataclasses
import re

import pytest

from app.calls import dose
from app.privacy import ScrubbedLLM
from app.providers.base import ProviderUnavailable
from app.providers.sarvam.client import SarvamError
from tests.test_dose_conversation import (
    REF,
    ids,
    patient_rows,
    phrases,
    ring_dinner,
    script,
    spoke,
    tap,
)
from tests.test_dose_flow import rows, said
from tests.test_dose_tick import slot
from tests.test_setup_flow import open_chat_client
from tests.test_setup_voice import AUDIO, ScriptedSTT, use_llm, use_stt

ODD = "Test Patient ji bas abhi khatam kiya"  # nothing the word lists read, and it holds the patient's name


class Model:
    """Plays sarvam-105b behind the scrubber: answers what it is told to, remembers what it was sent."""

    live = True
    name = "fake-llm"

    def __init__(self, *answers, error=None):
        self.answers = list(answers)
        self.error = error
        self.texts: list[str] = []
        self.systems: list[str] = []
        self.schemas: list[dict] = []

    async def classify_json(self, *, system, text, schema, redact=()):
        self.texts.append(text)
        self.systems.append(system)
        self.schemas.append(schema)
        if self.error is not None:
            raise self.error
        return self.answers.pop(0)


class RedactSpy:
    """A live LLM in front of the model that records the redact list the route passes (the scrubber's input)."""

    live = True
    name = "spy"

    def __init__(self):
        self.redact: list[list[str]] = []

    async def classify_json(self, *, system, text, schema, redact=()):
        self.redact.append(list(redact))
        return {"meaning": "unclear"}


def at_meal(rx_open, *spoken, llm=None):
    client = open_chat_client(rx_open)
    stt = use_stt(client, ScriptedSTT(*spoken))
    model = use_llm(client, llm) if llm is not None else None
    call_id, turn = ring_dinner(client)
    return client, model, call_id, turn, stt


def at_meds(rx_open, *spoken, llm=None):
    client, model, call_id, turn, stt = at_meal(rx_open, *spoken, llm=llm)
    meds = tap(client, call_id, tap(client, call_id, turn, "eaten"), "skip")
    return client, model, call_id, meds


# -- the pure parts ------------------------------------------------------------------------------------------------


def test_understand_schema_is_a_closed_list_with_no_warning_or_stop():
    meal = dose.understand_schema("meal")
    assert meal["required"] == ["meaning"] and meal["additionalProperties"] is False
    assert meal["properties"]["meaning"]["enum"] == ["eaten", "not_eaten", "repeat", "which_one", "unclear"]
    assert dose.understand_schema("meds")["properties"]["meaning"]["enum"] == ["taken", "not_yet", "repeat", "which_one", "unclear"]
    for step in ("meal", "meds"):
        values = dose.understand_schema(step)["properties"]["meaning"]["enum"]
        assert not {"warning", "stop", "stop_calls", "skip", "food"} & set(values)


def test_the_system_prompt_names_no_medicine_and_asks_for_json_only():
    text = dose.UNDERSTAND_SYSTEM.lower()
    assert "json" in text and "unclear" in text
    assert not [row.brand for row in REF.drugs if row.brand.lower() in text]


@pytest.mark.parametrize(
    ("step", "answer", "expected"),
    [
        ("meal", {"meaning": "eaten"}, "eaten"),
        ("meal", {"meaning": "not_eaten"}, "not_eaten"),
        ("meal", {"meaning": "repeat"}, "repeat"),
        ("meal", {"meaning": "which_one"}, "which_one:all"),
        ("meds", {"meaning": "not_yet"}, "not_yet"),
        ("meds", {"meaning": "taken"}, "taken_check"),  # a model's taken is never taken
        ("meds", {"meaning": "repeat"}, "repeat"),
        ("meal", {"meaning": "unclear"}, None),
        ("meal", {"meaning": "taken"}, None),  # not in the meal list
        ("meds", {"meaning": "eaten"}, None),
        ("meds", {"meaning": "stop_calls"}, None),
        ("meds", {"meaning": "warning"}, None),
        ("meal", {"meaning": "eaten", "extra": 1}, None),
        ("meal", {}, None),
        ("meal", {"meaning": 1}, None),
        ("meal", {"meaning": ["eaten"]}, None),
        ("meal", "eaten", None),
        ("meal", None, None),
        ("meal", ["eaten"], None),
    ],
)
def test_from_model_maps_only_a_valid_closed_answer(step, answer, expected):
    assert dose.from_model(step, answer) == expected


def test_a_model_taken_never_returns_an_outcome_and_a_second_one_points_out_the_taps():
    sc = script()
    meds = dose.replay(sc, ["eaten", "skip"], REF)
    first = dose.advance(meds, "taken_check", sc, REF)
    assert first.outcome is None and first.conv.step == "meds" and first.conv.unclear == 1
    assert [line.phrase_id for line in first.say] == ["dose_confirm_taken"]
    assert first.say[0].text == "Just to check: have you taken them? Please say yes, or tap Taken."
    second = dose.advance(first.conv, "taken_check", sc, REF)
    assert second.outcome is None and [line.phrase_id for line in second.say] == ["dose_confirm_taken", "dose_tap_hint"]
    assert dose.advance(second.conv, "taken", sc, REF).outcome == "taken"  # only the real taken ends it


# -- when the model is asked, and when it never is -----------------------------------------------------------------


def test_the_model_is_asked_once_for_an_unclear_reply_at_each_of_the_two_questions(rx_open):
    model = Model({"meaning": "unclear"}, {"meaning": "unclear"})
    client, model, call_id, turn, _stt = at_meal(rx_open, ODD, ODD, llm=model)
    first = spoke(client, call_id, turn)
    assert len(model.texts) == 1 and phrases(first) == ["dose_meal_ask_again"]
    assert model.texts[0].startswith("Question: Did you have your dinner?. Reply: ")

    meds = tap(client, call_id, tap(client, call_id, first, "eaten"), "skip")
    again = spoke(client, call_id, meds)
    assert len(model.texts) == 2 and phrases(again) == ["dose_ask_again"]
    assert model.texts[1].startswith("Question: Have you taken your medicines? Please say taken, or not yet.. Reply: ")
    assert [s["properties"]["meaning"]["enum"][0] for s in model.schemas] == ["eaten", "taken"]


@pytest.mark.parametrize(
    ("step", "spoken"),
    [
        ("meal", "haan"),
        ("meal", "abhi nahi"),
        ("meal", "chest pain"),
        ("meal", "band karo"),
        ("meal", "phir se"),
        ("meal", "kaun si"),
        ("meds", "haan"),
        ("meds", "abhi nahi"),
        ("meds", "seene mein dard"),
        ("meds", "stop calling me"),
        ("meds", "repeat"),
        ("meds", "Dolo kya hai"),
        ("food", "dal chawal"),
        ("food", ""),
    ],
)
def test_the_model_is_never_asked_for_a_reply_the_words_understand_or_for_safety_or_the_food_question(rx_open, step, spoken):
    model = Model()
    client, model, call_id, turn, _stt = at_meal(rx_open, spoken, llm=model)
    if step == "meds":
        turn = tap(client, call_id, tap(client, call_id, turn, "eaten"), "skip")
    elif step == "food":
        turn = tap(client, call_id, turn, "eaten")
    assert spoke(client, call_id, turn)["voice"] == "ok"
    assert model.texts == []


def test_the_model_is_never_asked_for_a_tap_or_no_speech_or_a_demo_key(rx_open):
    model = Model()
    client, model, call_id, turn, _stt = at_meal(rx_open, llm=model)
    again = tap(client, call_id, turn, "no_speech")
    tap(client, call_id, again, "no_speech")
    assert model.texts == []


def test_with_no_key_an_unclear_spoken_reply_is_the_ordinary_unclear_path(rx_open):
    # The null provider is not live, so the model is never reached.
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT(ODD))
    call_id, turn = ring_dinner(client)
    assert client.app.state.providers.llm.live is False
    assert phrases(spoke(client, call_id, turn)) == ["dose_meal_ask_again"]


# -- what a model answer does at the meal question -------------------------------------------------------------------


def test_meal_question_model_eaten_goes_to_the_food_question_with_source_llm_and_no_text(rx_open):
    client, model, call_id, turn, _stt = at_meal(rx_open, ODD, llm=Model({"meaning": "eaten"}))
    done = spoke(client, call_id, turn)
    assert phrases(done) == ["dose_food_ask"] and ids(done) == ["skip"] and done["heard"] == ODD
    assert [(p["intent"], p["intent_source"], p["text"]) for p in patient_rows(client, call_id)] == [("eaten", "llm", None)]
    assert slot(client)["status"] == "calling"


def test_meal_question_model_not_eaten_ends_with_the_call_back_line(rx_open):
    client, model, call_id, turn, _stt = at_meal(rx_open, ODD, llm=Model({"meaning": "not_eaten"}))
    done = spoke(client, call_id, turn)
    assert done["ended"] is True and phrases(done) == ["dose_not_eaten"]
    assert rows(client, f"SELECT outcome FROM calls WHERE id = {call_id}")[0]["outcome"] == "not_eaten"
    assert slot(client)["status"] == "waiting"
    assert patient_rows(client, call_id)[-1]["intent_source"] == "llm"


def test_meal_question_model_repeat_and_which_one_are_the_ordinary_ones(rx_open):
    client, model, call_id, turn, _stt = at_meal(rx_open, ODD, ODD, llm=Model({"meaning": "repeat"}, {"meaning": "which_one"}))
    again = spoke(client, call_id, turn)
    assert phrases(again) == ["dose_greet", "dose_meal_ask"]
    which = spoke(client, call_id, again)
    assert phrases(which)[0] == "dose_about" and phrases(which)[-1] == "dose_meal_ask"
    assert [p["intent"] for p in patient_rows(client, call_id)] == ["repeat", "which_one:all"]


@pytest.mark.parametrize(
    "result",
    [
        {"meaning": "unclear"},
        {"meaning": "taken"},
        {"meaning": "banana"},
        {"meaning": "eaten", "note": "x"},
        {"answer": "eaten"},
        "eaten",
        ["eaten"],
        {"meaning": 1},
    ],
)
def test_an_unclear_or_invalid_model_answer_is_the_ordinary_unclear_path(rx_open, result):
    client, model, call_id, turn, _stt = at_meal(rx_open, ODD, llm=Model(result))
    out = spoke(client, call_id, turn)
    assert phrases(out) == ["dose_meal_ask_again"] and out["ended"] is False
    assert [(p["intent"], p["intent_source"]) for p in patient_rows(client, call_id)] == [("unclear", "stt")]
    assert len(model.texts) == 1


@pytest.mark.parametrize("error", ["timeout", "unavailable", "sarvam", "runtime"])
def test_a_model_problem_is_the_ordinary_unclear_path(rx_open, error):
    exc = {
        "timeout": asyncio.TimeoutError(),
        "unavailable": ProviderUnavailable("down"),
        "sarvam": SarvamError(503, "x", "down"),
        "runtime": RuntimeError("boom"),
    }[error]
    client, model, call_id, turn, _stt = at_meal(rx_open, ODD, llm=Model(error=exc))
    out = spoke(client, call_id, turn)
    assert phrases(out) == ["dose_meal_ask_again"] and out["ended"] is False and out["voice"] == "ok"
    assert slot(client)["status"] == "calling"


# -- what a model answer does at the medicine question ----------------------------------------------------------------


def test_medicine_question_model_not_yet_ends_the_call_not_yet(rx_open):
    client, model, call_id, meds = at_meds(rx_open, ODD, llm=Model({"meaning": "not_yet"}))
    done = spoke(client, call_id, meds)
    assert done["ended"] is True and phrases(done) == ["dose_not_yet"]
    assert rows(client, f"SELECT outcome FROM calls WHERE id = {call_id}")[0]["outcome"] == "not_yet"
    assert patient_rows(client, call_id)[-1]["intent_source"] == "llm"


def test_a_model_taken_is_never_recorded_and_only_a_deterministic_yes_records_the_dose(rx_open):
    client, model, call_id, meds = at_meds(rx_open, ODD, "haan", llm=Model({"meaning": "taken"}))
    check = spoke(client, call_id, meds)
    assert check["ended"] is False and phrases(check) == ["dose_confirm_taken"] and ids(check) == ["taken", "not_yet"]
    assert said(check) == "Just to check: have you taken them? Please say yes, or tap Taken."
    assert slot(client)["status"] == "calling"
    assert rows(client, f"SELECT outcome FROM calls WHERE id = {call_id}")[0]["outcome"] is None
    last = patient_rows(client, call_id)[-1]
    assert (last["intent"], last["intent_source"], last["text"]) == ("taken_check", "llm", None)

    done = spoke(client, call_id, check)  # "haan": the whitelist reading, no model
    assert done["ended"] is True and said(done) == "Thank you."
    assert slot(client)["status"] == "taken" and len(model.texts) == 1
    assert patient_rows(client, call_id)[-1]["intent_source"] == "stt"


def test_a_second_model_taken_points_out_the_taps_and_the_tap_records_the_dose(rx_open):
    client, model, call_id, meds = at_meds(rx_open, ODD, ODD, llm=Model({"meaning": "taken"}, {"meaning": "taken"}))
    first = spoke(client, call_id, meds)
    second = spoke(client, call_id, first)
    assert phrases(second) == ["dose_confirm_taken", "dose_tap_hint"] and second["ended"] is False
    assert slot(client)["status"] == "calling"
    assert tap(client, call_id, second, "taken")["ended"] is True
    assert slot(client)["status"] == "taken"


# -- what the model is sent ----------------------------------------------------------------------------------------------


def test_the_model_sees_no_name_or_phone_and_the_route_passes_the_redact_list(rx_open):
    spy = RedactSpy()
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT(ODD + " 9876543210"))
    client.app.state.providers = dataclasses.replace(client.app.state.providers, llm=spy)
    call_id, turn = ring_dinner(client)
    spoke(client, call_id, turn)
    assert spy.redact == [["Test Patient", "Care Giver", "+919876543210", "+919123456780"]]


def test_the_scrubber_removes_the_name_and_the_text_holds_no_medicine_name(rx_open):
    inner = Model({"meaning": "unclear"})
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT(ODD))
    use_llm(client, inner)
    assert isinstance(client.app.state.providers.llm, ScrubbedLLM)
    call_id, turn = ring_dinner(client)
    spoke(client, call_id, turn)
    sent = inner.texts[0]
    assert "Test" not in sent and "Patient" not in sent and "Dolo" not in sent
    assert not [row.brand for row in REF.drugs if row.brand.lower() in inner.systems[0].lower()]


# -- timing ------------------------------------------------------------------------------------------------------------------

TIMING = re.compile(r"^stt;dur=\d+(\.\d+)?, total;dur=\d+(\.\d+)?$")


def voice_response(client, call_id, turn):
    return client.post(f"/api/calls/{call_id}/dose-voice", files=AUDIO, data={"expected_version": str(turn["version"])})


def test_every_voice_response_carries_a_server_timing_header_of_durations_only(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("hmm okay then", "haan"))
    call_id, turn = ring_dinner(client)
    ok = voice_response(client, call_id, turn)
    assert ok.status_code == 200 and ok.json()["voice"] == "ok"
    assert TIMING.match(ok.headers["Server-Timing"]), ok.headers["Server-Timing"]
    assert "okay" not in ok.headers["Server-Timing"] and "hmm" not in ok.headers["Server-Timing"]
    next_turn = ok.json()
    second = voice_response(client, call_id, next_turn)
    assert second.status_code == 200 and TIMING.match(second.headers["Server-Timing"])


def test_the_demo_voice_path_also_reports_timing(rx_open):
    client = open_chat_client(rx_open)  # no key: no speech-to-text
    call_id, turn = ring_dinner(client)
    note = voice_response(client, call_id, turn)
    assert note.status_code == 200 and note.json()["voice"] == "demo" and TIMING.match(note.headers["Server-Timing"])


def test_the_failed_voice_path_also_reports_timing(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT(""))
    call_id, turn = ring_dinner(client)
    failed = voice_response(client, call_id, turn)
    assert failed.status_code == 200 and failed.json()["voice"] == "failed"
    assert TIMING.match(failed.headers["Server-Timing"])
