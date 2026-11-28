"""The LLM fallback behind the scrubber: what a key adds, and every way it fails safe (plan 02-10, D-13, SAFE-02).

sarvam-105b is played by httpx.MockTransport: these tests make no live call. The utterance is typed on the
confirmation screen, so the path is the real route -> understand_and_apply -> propose -> reducer.
"""

import asyncio
import dataclasses
import json
import logging
from contextlib import ExitStack

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.privacy import Scrubber, ScrubbedLLM
from app.providers.sarvam.llm import CHAT_PATH, SarvamLLM
from app.rx import llm_fallback
from app.rx.llm_fallback import ALLOWED_OPS, CORRECTION_SCHEMA, build_text, propose
from app.rx.utterance import Parsed, ParseCtx
from tests.conftest import RX_NOW, RX_PROFILE

NOT_CAUGHT = "Sorry, I didn't catch that. Please tap or type your answer."
UNCLEAR_TEXT = "make it the bigger tablet"


class NoTTS:
    """No synthesis: a key would otherwise make the route call Bulbul."""

    name = "no-tts"
    live = False

    async def audio_url(self, text, lang):
        return None


class Chat:
    """Plays POST /v1/chat/completions: answers with `content` (or a status or a delay) and remembers each request."""

    def __init__(self, content=None, status=200, delay=0.0, raw=None):
        self.content = content
        self.status = status
        self.delay = delay
        self.raw = raw
        self.requests = []

    async def __call__(self, request):
        self.requests.append(request)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "boom", "code": "x"}})
        if self.raw is not None:
            return httpx.Response(200, json=self.raw)
        body = self.content if isinstance(self.content, str) else json.dumps(self.content)
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": body}}]})

    def sent(self):
        return json.loads(self.requests[-1].content)


@pytest.fixture
def keyed_env(rx_env):
    return rx_env.model_copy(update={"sarvam_api_key": "sk-test"})


@pytest.fixture
def open_keyed(keyed_env):
    """open(chat) -> a client with a key, the profile saved, Sarvam chat played by `chat`, and no live TTS."""
    with ExitStack() as stack:

        def open_client(chat):
            client = stack.enter_context(TestClient(create_app(keyed_env)))
            client.app.state.clock.jump_to(RX_NOW)
            assert client.put("/api/patient", json=RX_PROFILE).status_code == 200
            llm = ScrubbedLLM(SarvamLLM(keyed_env, transport=httpx.MockTransport(chat)), Scrubber())
            client.app.state.providers = dataclasses.replace(client.app.state.providers, llm=llm, tts=NoTTS())
            return client

        yield open_client


def start_printed(client):
    res = client.post("/api/rx/sample/printed")
    assert res.status_code == 200, res.text
    return res.json()


def post_choice(client, turn, value):
    aw = turn["awaiting"]
    res = client.post(
        f"/api/rx/{turn['prescription_id']}/answer",
        json={"type": "choice", "value": value, "medicine_id": aw["medicine_id"], "expected_version": turn["version"]},
    )
    assert res.status_code == 200, res.text
    return res.json()


def at_dolo_500_read_back(client):
    turn = post_choice(client, start_printed(client), "strength:500")
    assert turn["awaiting"]["kind"] == "confirm"
    assert turn["say"][-1]["text"].startswith("Dolo 500")
    return turn


def type_text(client, turn, text):
    res = client.post(
        f"/api/rx/{turn['prescription_id']}/answer",
        json={"type": "text", "value": text, "expected_version": turn["version"]},
    )
    assert res.status_code == 200, res.text
    return res.json()


def dolo(turn):
    return turn["view"]["medicines"][0]


def say_texts(turn):
    return [s["text"] for s in turn["say"]]


# -- the tracer: a key, a correction the lists miss, a read-back to confirm ----------------------------


def test_a_correction_the_phrase_lists_miss_is_understood_and_read_back_to_confirm(open_keyed):
    chat = Chat({"op": "set", "field": "strength", "value": "650"})
    client = open_keyed(chat)
    turn = at_dolo_500_read_back(client)

    out = type_text(client, turn, UNCLEAR_TEXT + " for Test Patient")

    assert say_texts(out)[-1].startswith("Dolo 650")
    assert [o["id"] for o in out["awaiting"]["options"]] == ["correct", "change", "undo"]
    assert out["awaiting"]["kind"] == "confirm"
    assert dolo(out)["status"] == "pending"  # never confirmed by the model
    assert dolo(out)["fields"]["strength"]["value"] == "650"

    request = chat.requests[0]
    assert request.url.path == CHAT_PATH
    assert request.headers["api-subscription-key"] == "sk-test"
    assert request.headers["authorization"] == "Bearer sk-test"
    body = chat.sent()
    assert body["model"] == "sarvam-105b"
    assert body["temperature"] == 0.1
    assert body["reasoning_effort"] is None
    assert body["max_tokens"] == 512
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["response_format"]["json_schema"]["schema"] == CORRECTION_SCHEMA
    user = body["messages"][-1]["content"]
    assert "Test" not in user and "Patient" not in user  # the patient's name was removed
    assert "<NAME>" in user and "9876543210" not in user and "9123456780" not in user
    assert "Medicine: Dolo." in user  # the canonical drugs.csv name, not the printed brand text


def test_the_proposal_still_needs_an_explicit_yes(open_keyed):
    client = open_keyed(Chat({"op": "set", "field": "strength", "value": 650}))
    out = type_text(client, at_dolo_500_read_back(client), UNCLEAR_TEXT)
    assert dolo(out)["status"] == "pending"
    undone = post_choice(client, out, "undo")
    assert dolo(undone)["fields"]["strength"]["value"] == "500"
    again = type_text(client, undone, UNCLEAR_TEXT)
    confirmed = post_choice(client, again, "correct")
    assert dolo(confirmed)["status"] == "confirmed" and dolo(confirmed)["fields"]["strength"]["value"] == "650"


def test_an_answer_the_parser_understands_never_calls_the_llm(open_keyed):
    chat = Chat({"op": "set", "field": "strength", "value": "650"})
    client = open_keyed(chat)
    out = type_text(client, at_dolo_500_read_back(client), "haan")
    assert dolo(out)["status"] == "confirmed"
    assert chat.requests == []


def test_without_a_key_the_same_text_is_not_caught(rx_client):
    assert rx_client.app.state.providers.llm.name == "null"
    assert rx_client.app.state.providers.llm.live is False
    turn = post_choice(rx_client, start_printed(rx_client), "strength:500")
    out = type_text(rx_client, turn, UNCLEAR_TEXT)
    assert say_texts(out) == [NOT_CAUGHT]
    assert dolo(out)["fields"]["strength"]["value"] == "500"


def test_with_a_key_the_capabilities_report_the_llm_live(keyed_env):
    with TestClient(create_app(keyed_env)) as client:
        body = client.get("/api/capabilities").json()
        names = client.app.state.providers
    assert body["capabilities"]["llm"]["mode"] == "live"
    assert body["capabilities"]["llm"]["detail"] == "Sarvam-105B (correction fallback; personal details removed from the text it receives)"
    assert body["capabilities"]["vision"]["mode"] == "live"  # plan 02-12 wired vision
    assert (body["status"], body["pill"]) == ("live", "Live")
    assert names.llm.name == "scrubbed:sarvam-105b"


# -- every failure is "Sorry, I didn't catch that" and changes nothing -------------------------------------

FAILURES = {
    "http_500": Chat(status=500),
    "http_429": Chat(status=429),
    "empty_content": Chat(content=""),
    "not_json": Chat(content="not json"),
    "not_an_object": Chat(content="[1, 2]"),
    "no_choices": Chat(raw={"choices": []}),
    "confirm": Chat({"op": "confirm", "field": None, "value": None}),
    "confirm_short": Chat({"op": "confirm"}),
    "delete_medicine": Chat({"op": "delete_medicine", "field": None, "value": None}),
    "deny": Chat({"op": "deny", "field": None, "value": None}),
    "unclear": Chat({"op": "unclear", "field": None, "value": None}),
    "strength_not_for_dolo": Chat({"op": "set", "field": "strength", "value": "300"}),
    "pattern_unsupported": Chat({"op": "set", "field": "pattern", "value": "every 2 hours"}),
    "brand_never_set": Chat({"op": "set", "field": "brand", "value": "Crocin"}),
    "extra_property": Chat({"op": "set", "field": "strength", "value": "650", "note": "hi"}),
    "unknown_op": Chat({"op": "prescribe", "field": None, "value": None}),
    "bool_value": Chat({"op": "set", "field": "dose_count", "value": True}),
    "duration_out_of_range": Chat({"op": "set", "field": "duration_days", "value": 4000}),
    "food_unknown": Chat({"op": "set", "field": "food", "value": "with tea"}),
    "slots_unknown_meal": Chat({"op": "add_slot", "field": "slots", "value": ["teatime"]}),
}


@pytest.mark.parametrize("name", list(FAILURES))
def test_every_llm_failure_is_not_caught_and_changes_nothing(open_keyed, name):
    chat = FAILURES[name]
    client = open_keyed(chat)
    turn = at_dolo_500_read_back(client)
    out = type_text(client, turn, UNCLEAR_TEXT)
    assert chat.requests, "the model should have been asked"
    assert say_texts(out) == [NOT_CAUGHT]
    assert dolo(out)["status"] == "pending"
    assert dolo(out)["fields"]["strength"]["value"] == "500"
    assert out["awaiting"]["kind"] == "confirm"
    assert out["awaiting"]["options"] == turn["awaiting"]["options"]


def test_a_slow_model_is_not_waited_for(open_keyed, monkeypatch):
    monkeypatch.setattr(llm_fallback, "LLM_TIMEOUT_SECONDS", 0.05)
    chat = Chat({"op": "set", "field": "strength", "value": "650"}, delay=1.0)
    client = open_keyed(chat)
    out = type_text(client, at_dolo_500_read_back(client), UNCLEAR_TEXT)
    assert say_texts(out) == [NOT_CAUGHT]
    assert dolo(out)["fields"]["strength"]["value"] == "500"


def test_a_server_error_is_not_retried(open_keyed):
    chat = Chat(status=503)
    client = open_keyed(chat)
    type_text(client, at_dolo_500_read_back(client), UNCLEAR_TEXT)
    assert len(chat.requests) == 1


def test_nothing_logs_the_utterance_or_the_prompt(open_keyed, caplog):
    caplog.set_level(logging.DEBUG)
    phrase = "make it the bigger tablet please quokka"
    for chat in (Chat({"op": "set", "field": "strength", "value": "650"}), Chat(content="not json quokka")):
        client = open_keyed(chat)
        type_text(client, at_dolo_500_read_back(client), phrase)
    text = "\n".join(record.getMessage() for record in caplog.records)
    assert "quokka" not in text and "bigger tablet" not in text
    assert "Test Patient" not in text and "9876543210" not in text


def test_a_number_that_survives_scrubbing_is_never_sent(open_keyed):
    chat = Chat({"op": "set", "field": "strength", "value": "650"})
    client = open_keyed(chat)
    turn = at_dolo_500_read_back(client)
    out = type_text(client, turn, "the one on my card 12345678 please")
    assert chat.requests == []
    assert say_texts(out) == [NOT_CAUGHT]


# -- what propose accepts, as a table ---------------------------------------------------------------


class FakeLLM:
    live = True
    name = "fake"

    def __init__(self, answer):
        self.answer = answer
        self.texts = []

    async def classify_json(self, *, system, text, schema, redact=()):
        self.texts.append(text)
        return self.answer


def read_back_ctx(**current):
    return ParseCtx(awaiting="confirm", lexicon={}, intents={}, current=current)


def run(answer, awaiting, validate=lambda parsed: True):
    llm = FakeLLM(answer)
    return asyncio.run(
        propose(llm, utterance="x", awaiting=awaiting, medicine="Dolo 650", redact=(), validate=validate)
    ), llm


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({"op": "set", "field": "strength", "value": 650}, Parsed("set", "strength", "650", source="llm")),
        ({"op": "set", "field": "strength", "value": "650.0"}, Parsed("set", "strength", "650", source="llm")),
        ({"op": "set", "field": "dose_count", "value": "0.5"}, Parsed("set", "dose_count", 0.5, source="llm")),
        ({"op": "set", "field": "food", "value": "PC"}, Parsed("set", "food", "PC", source="llm")),
        ({"op": "set", "field": "duration_days", "value": 5}, Parsed("duration", "duration_days", 5, source="llm")),
        (
            {"op": "set", "field": "duration_days", "value": "Ongoing"},
            Parsed("duration", "duration_days", "ongoing", source="llm"),
        ),
        (
            {"op": "add_slot", "field": "slots", "value": ["lunch"]},
            Parsed("add_slot", "slots", ("lunch",), source="llm"),
        ),
        (
            {"op": "set_slots", "field": "slots", "value": ["dinner", "breakfast"]},
            Parsed("set_slots", "slots", ("breakfast", "dinner"), source="llm"),
        ),
        ({"op": "remove_slot", "field": None, "value": "bedtime"}, Parsed("remove_slot", "slots", ("bedtime",), source="llm")),
        ({"op": "repeat", "field": None, "value": None}, Parsed("repeat", source="llm")),
    ],
)
def test_propose_returns_a_parsed_for_an_allowed_edit(answer, expected):
    parsed, _llm = run(answer, read_back_ctx(strength="500"))
    assert parsed == expected


def test_propose_drops_what_validate_refuses():
    parsed, _llm = run({"op": "set", "field": "strength", "value": 650}, read_back_ctx(), validate=lambda p: False)
    assert parsed is None


def test_the_allowed_ops_never_include_confirm_deny_delete_or_unclear():
    assert ALLOWED_OPS == {"set", "add_slot", "remove_slot", "set_slots", "repeat"}
    for op in ("confirm", "deny", "delete_medicine", "unclear"):
        assert op in CORRECTION_SCHEMA["properties"]["op"]["enum"] and op not in ALLOWED_OPS


def test_at_a_closed_choice_only_an_option_of_the_field_being_asked_is_chosen():
    ctx = ParseCtx(
        awaiting="field",
        lexicon={},
        intents={},
        field="strength",
        options=(("strength:500", "500"), ("strength:650", "650")),
    )
    parsed, _llm = run({"op": "set", "field": "strength", "value": 650}, ctx)
    assert parsed == Parsed("choose", "strength", "650", "strength:650", source="llm")
    assert run({"op": "set", "field": "strength", "value": 300}, ctx)[0] is None  # not an option
    assert run({"op": "set", "field": "food", "value": "PC"}, ctx)[0] is None  # not the field being asked
    assert run({"op": "add_slot", "field": "slots", "value": ["lunch"]}, ctx)[0] is None


@pytest.mark.parametrize("kind", ["summary", "done", "edit", "brand_free", "change_field"])
def test_the_model_is_not_asked_where_nothing_could_be_applied(kind):
    parsed, llm = run({"op": "set", "field": "strength", "value": 650}, ParseCtx(awaiting=kind, lexicon={}, intents={}))
    assert parsed is None and llm.texts == []


def test_the_unsupported_question_is_never_changed_by_the_model():
    ctx = ParseCtx(awaiting="confirm", lexicon={}, intents={}, reason="unsupported")
    parsed, llm = run({"op": "set", "field": "strength", "value": 650}, ctx)
    assert parsed is None and llm.texts == []


def test_the_text_sent_is_the_field_the_medicine_and_the_words_only():
    ctx = ParseCtx(awaiting="confirm", lexicon={}, intents={}, field=None, current={"strength": "500", "brand": "Zed"})
    text = build_text("make it bigger", ctx, "Dolo 650")
    assert text == "Field being discussed: any. Medicine: Dolo 650. Current values: strength 500. Caregiver said: make it bigger"
    assert build_text("x", ParseCtx(awaiting="field", lexicon={}, intents={}, field="food"), None).startswith(
        "Field being discussed: food. Medicine: unknown."
    )
