"""The patient answers the setup call by voice (plan 02.1-06, D-09, D-10, SETUP-03 to SETUP-05, CALL-02, CALL-03).

A scripted fake STT stands in for Saaras and a fake LLM for the live model: these tests make no live call. Demo mode
(no key) says plainly that voice needs a key and changes nothing; taps always work.
"""

import dataclasses

import pytest

from app.providers.sarvam.stt import Transcript
from tests.test_setup_flow import open_chat_client, tap

PAYLOAD = b"RIFF-distinct-voice-bytes-" * 40
AUDIO = {"audio": ("rec.webm", PAYLOAD, "audio/webm;codecs=opus")}
DEMO_LINE = "Voice isn't available in demo mode — please type or tap."
FAILED_LINE = "Sorry, I couldn't hear that. Please type or tap."


class ScriptedSTT:
    """Plays Saaras: hands back the next scripted transcript, remembers what it was asked."""

    name = "fake-stt"

    def __init__(self, *texts, error=None):
        self.texts = list(texts)
        self.error = error
        self.calls = []

    async def transcribe(self, audio, *, file_name, content_type, language_code, keyterms=None):
        self.calls.append({"size": len(audio), "language_code": language_code, "keyterms": keyterms})
        if self.error is not None:
            raise self.error
        return Transcript(text=self.texts.pop(0), language_code=language_code, request_id="r1", latency_ms=1)


def use_stt(client, stt):
    client.app.state.providers = dataclasses.replace(client.app.state.providers, stt=stt)
    return stt


def ring_and_answer(client, language="en"):
    """Send the printed sample, answer its two doubts by tap and answer the setup call; returns (call_id, opening turn)."""
    chat = client.post("/api/chat/sample/printed").json()
    chat = tap(client, chat, "strength:650")
    chat = tap(client, chat)
    call_id = chat["call"]["call_id"]
    opened = client.post(f"/api/calls/{call_id}/answer")
    assert opened.status_code == 200, opened.text
    return call_id, opened.json()


def speak(client, call_id, version, **form):
    return client.post(f"/api/calls/{call_id}/setup-voice", files=AUDIO, data={"expected_version": str(version), **form})


def say_texts(turn):
    return [s["text"] for s in turn["say"]]


def option_ids(turn):
    return [o["id"] for o in turn["options"]]


# -- the tracer: hold the mic, say haan and the meal times, reach the plan ------------------------------------------


def test_the_tracer_haan_and_four_spoken_times_reach_the_plan(rx_open, rx_env):
    client = open_chat_client(rx_open)
    stt = use_stt(client, ScriptedSTT("haan", "saadhe aath", "dedh baje", "saadhe aath", "das baje"))
    call_id, turn = ring_and_answer(client)
    assert turn["say"][0]["phrase_id"] == "setup_open"

    for expected_phrase in ("setup_ask_breakfast", "setup_ask_lunch", "setup_ask_dinner", "setup_ask_bedtime"):
        res = speak(client, call_id, turn["version"])
        assert res.status_code == 200, res.text
        turn = res.json()
        assert turn["voice"] == "ok" and turn["ended"] is False
        assert turn["say"][0]["phrase_id"] == expected_phrase
    res = speak(client, call_id, turn["version"])  # "das baje" at bedtime: the plan
    turn = res.json()
    assert turn["heard"] == "das baje" and turn["voice"] == "ok"
    assert option_ids(turn) == ["yes", "no", "not_now"]
    plan = next(text for text in say_texts(turn) if text.startswith("I'll call you"))
    assert "at 8:00 for Pan 40, before breakfast" in plan and "at 9:00 for Dolo 650, after breakfast" in plan
    # An English profile sends language "unknown" (it may answer "haan") and no brand names: nothing here is a brand.
    assert all(call["language_code"] == "unknown" and call["keyterms"] is None for call in stt.calls)

    stt.texts.append("haan ji")
    done = speak(client, call_id, turn["version"]).json()
    assert done["ended"] is True and [s["phrase_id"] for s in done["say"]] == ["setup_agreed"]

    from app.db.connection import connect

    conn = connect(rx_env.db_path)
    try:
        patient = conn.execute("SELECT breakfast, lunch, dinner, bedtime FROM patients WHERE id = 1").fetchone()
        assert tuple(patient) == ("08:30", "13:30", "20:30", "22:00")
        assert conn.execute("SELECT outcome FROM setup_calls WHERE call_id = ?", (call_id,)).fetchone()[0] == "agreed"
    finally:
        conn.close()


def test_with_no_key_voice_says_so_and_nothing_changes(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring_and_answer(client)
    assert client.app.state.providers.stt.name == "none"
    res = speak(client, call_id, turn["version"])
    assert res.status_code == 200, res.text
    out = res.json()
    assert say_texts(out) == [DEMO_LINE] and out["voice"] == "demo" and out["heard"] is None
    assert out["version"] == turn["version"] and option_ids(out) == option_ids(turn)
    # The same version still takes a tap: nothing was saved.
    tapped = client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": "yes", "expected_version": turn["version"]})
    assert tapped.status_code == 200 and tapped.json()["say"][0]["phrase_id"] == "setup_ask_breakfast"


# -- the agreement and the plan question: yes, no and not now are read, anything else is never a yes -------------------


def at_agreement(rx_open, *texts, language="en"):
    client = open_chat_client(rx_open, language=language)
    stt = use_stt(client, ScriptedSTT(*texts))
    call_id, turn = ring_and_answer(client, language)
    return client, stt, call_id, turn


@pytest.mark.parametrize("said", ["theek hai", "okay", "haan ji", "yes", "हाँ", "haan, theek hai", "Yes, you can. Haan.", "you can go ahead", "sure, please do", "haan ji bilkul", "हाँ जी ज़रूर"])
def test_a_spoken_yes_at_the_agreement_moves_to_the_meal_questions(rx_open, said):
    client, _stt, call_id, turn = at_agreement(rx_open, said)
    out = speak(client, call_id, turn["version"]).json()
    assert out["say"][0]["phrase_id"] == "setup_ask_breakfast" and out["version"] == turn["version"] + 1
    assert out["heard"] == said and out["ended"] is False


@pytest.mark.parametrize("said", ["okay wait", "haan lekin", "yes maybe", "haan haan ruko", "pata nahi", "haan nahi to", "no problem"])
def test_a_hedged_yes_at_the_agreement_is_unclear_and_does_not_start_the_interview(rx_open, said):
    client, _stt, call_id, turn = at_agreement(rx_open, said)
    out = speak(client, call_id, turn["version"]).json()
    assert out["ended"] is False and out["say"][0]["phrase_id"] == "setup_open"  # asked again, nothing decided
    assert option_ids(out) == ["yes", "no", "not_now"]


@pytest.mark.parametrize("said", ["nahi", "no", "mat karo", "no thanks", "nahin", "na", "नहीं"])
def test_a_spoken_no_ends_the_call_as_not_now_and_stops_nothing(rx_open, said):
    client, _stt, call_id, turn = at_agreement(rx_open, said)
    out = speak(client, call_id, turn["version"]).json()
    assert out["ended"] is True and [s["phrase_id"] for s in out["say"]] == ["setup_not_now"]
    status = client.get("/api/setup/status").json()
    assert status["calls_stopped"] is False and status["alert"] is None and status["status"] == "not_now"
    assert client.get("/api/chat/state").json()["stage"] == "not_now"  # waiting, with Call again


@pytest.mark.parametrize("said", ["stop calling me", "band karo", "call mat karo"])
def test_stop_calling_me_on_the_setup_call_is_not_now_with_no_stop(rx_open, said):
    client, _stt, call_id, turn = at_agreement(rx_open, said)
    out = speak(client, call_id, turn["version"]).json()
    assert out["ended"] is True and [s["phrase_id"] for s in out["say"]] == ["setup_not_now"]
    status = client.get("/api/setup/status").json()
    assert status["calls_stopped"] is False and status["alert"] is None


def test_band_karo_at_a_meal_question_ends_the_call_as_not_now(rx_open):
    client, _stt, call_id, turn = at_agreement(rx_open, "haan", "band karo")
    asked = speak(client, call_id, turn["version"]).json()
    assert asked["say"][0]["phrase_id"] == "setup_ask_breakfast"
    out = speak(client, call_id, asked["version"]).json()
    assert out["ended"] is True and [s["phrase_id"] for s in out["say"]] == ["setup_not_now"]
    status = client.get("/api/setup/status").json()
    assert status["calls_stopped"] is False and status["alert"] is None and status["status"] == "not_now"


@pytest.mark.parametrize(
    "said", ["no problem", "I don't know", "I can't hear you", "pata nahi", "nahi samjha", "theek nahi hai", "haan nahi to"]
)
def test_a_negation_inside_a_longer_reply_is_unclear_and_never_stops_the_calls(rx_open, said):
    client, _stt, call_id, turn = at_agreement(rx_open, said)
    out = speak(client, call_id, turn["version"]).json()
    assert out["ended"] is False and out["say"][0]["phrase_id"] == "setup_open"  # asked again, nothing decided
    assert option_ids(out) == ["yes", "no", "not_now"]
    assert client.get("/api/setup/status").json()["calls_stopped"] is False


@pytest.mark.parametrize("said", ["abhi nahi", "baad mein", "not now", "later", "अभी नहीं", "बाद में"])
def test_not_now_is_never_a_no_and_saves_nothing(rx_open, said):
    client, _stt, call_id, turn = at_agreement(rx_open, said)
    out = speak(client, call_id, turn["version"]).json()
    assert out["ended"] is True and [s["phrase_id"] for s in out["say"]] == ["setup_not_now"]
    assert client.get("/api/setup/status").json()["calls_stopped"] is False  # a No would have stopped the calls
    assert client.get("/api/chat/state").json()["stage"] == "not_now"  # waiting, with Call again


@pytest.mark.parametrize("said", ["", "   ", "hmm", "achha", "arre waah", "maybe tomorrow I will think", "8 baje"])  # "kya bola" is a repeat since plan 03-05
def test_silence_and_unclear_replies_are_never_a_yes(rx_open, said):
    client, _stt, call_id, turn = at_agreement(rx_open, said)
    out = speak(client, call_id, turn["version"]).json()
    assert out["ended"] is False and out["say"][0]["phrase_id"] == "setup_open"  # asked again, nothing decided
    assert option_ids(out) == ["yes", "no", "not_now"] and out["version"] == turn["version"] + 1
    assert "setup_tap_hint" not in [s["phrase_id"] for s in out["say"]]  # the first unclear reply has no hint


def test_after_two_unclear_replies_the_taps_are_pointed_out_and_a_tap_still_works(rx_open):
    client, _stt, call_id, turn = at_agreement(rx_open, "hmm", "", "hmm")
    first = speak(client, call_id, turn["version"]).json()
    second = speak(client, call_id, first["version"]).json()
    assert [s["phrase_id"] for s in second["say"]] == ["setup_open", "setup_tap_hint"]
    assert say_texts(second)[-1] == "You can also tap Yes or No on the screen."
    third = speak(client, call_id, second["version"]).json()
    assert third["say"][-1]["phrase_id"] == "setup_tap_hint" and third["ended"] is False
    tapped = client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": "yes", "expected_version": third["version"]})
    assert tapped.status_code == 200 and tapped.json()["say"][0]["phrase_id"] == "setup_ask_breakfast"


def test_an_unclear_meal_answer_changes_nothing_and_the_time_taps_are_pointed_out_after_two(rx_open):
    client, _stt, call_id, turn = at_agreement(rx_open, "haan", "kuch pata nahi", "pata nahi")
    asked = speak(client, call_id, turn["version"]).json()
    again = speak(client, call_id, asked["version"]).json()
    assert [s["phrase_id"] for s in again["say"]] == ["setup_ask_breakfast"]
    assert option_ids(again) == option_ids(asked)
    last = speak(client, call_id, again["version"]).json()
    assert [s["phrase_id"] for s in last["say"]] == ["setup_ask_breakfast", "setup_tap_time_hint"]
    assert say_texts(last)[-1] == "You can also tap a time on the screen."


def test_a_meal_time_not_after_the_meal_before_asks_again_with_the_options(rx_open):
    client, _stt, call_id, turn = at_agreement(rx_open, "haan", "11 baje", "11 baje")
    out = speak(client, call_id, turn["version"]).json()
    lunch = speak(client, call_id, out["version"]).json()  # breakfast 11:00; lunch is asked
    assert lunch["say"][0]["phrase_id"] == "setup_ask_lunch"
    again = speak(client, call_id, lunch["version"]).json()  # lunch at 11:00 is not after breakfast
    assert [s["phrase_id"] for s in again["say"]] == ["setup_meal_again"]
    assert "for lunch" in again["say"][0]["text"] and option_ids(again) == option_ids(lunch)


def test_a_yes_at_the_plan_question_by_voice_saves_and_unclear_does_not(rx_open):
    client, _stt, call_id, turn = at_agreement(rx_open, "haan", "8", "1", "8", "10", "hmm kya", "nahi", "theek hai")
    for _ in range(5):
        turn = speak(client, call_id, turn["version"]).json()
    assert option_ids(turn) == ["yes", "no", "not_now"] and turn["say"][-1]["phrase_id"] == "setup_ask_yes"
    unclear = speak(client, call_id, turn["version"]).json()
    assert [s["phrase_id"] for s in unclear["say"]] == ["setup_ask_yes"] and unclear["ended"] is False
    refused = speak(client, call_id, unclear["version"]).json()  # "nahi" is a plain refusal: Not now (D-P6)
    assert refused["ended"] is True and [s["phrase_id"] for s in refused["say"]] == ["setup_not_now"]


# -- the route is checked before the audio is trusted, and nothing spoken is stored --------------------------------


def test_the_voice_route_refuses_what_it_must_and_never_calls_the_stt(rx_open):
    client = open_chat_client(rx_open)
    stt = use_stt(client, ScriptedSTT("haan", "haan", "haan"))
    chat = client.post("/api/chat/sample/printed").json()
    chat = tap(client, chat, "strength:650")
    chat = tap(client, chat)
    call_id = chat["call"]["call_id"]
    assert speak(client, call_id, 0).status_code == 409  # still ringing: no audio is read
    turn = client.post(f"/api/calls/{call_id}/answer").json()
    big = {"audio": ("rec.webm", b"x" * (2 * 1024 * 1024 + 10), "audio/webm")}
    assert client.post(f"/api/calls/{call_id}/setup-voice", files=big, data={"expected_version": "0"}).status_code == 413
    odd = {"audio": ("rec.txt", PAYLOAD, "text/plain")}
    assert client.post(f"/api/calls/{call_id}/setup-voice", files=odd, data={"expected_version": "0"}).status_code == 415
    assert client.post(f"/api/calls/{call_id}/setup-voice", files=AUDIO).status_code == 422  # no expected_version
    assert client.post(f"/api/calls/{call_id}/setup-voice", data={"expected_version": "0"}).status_code == 422  # no audio
    assert speak(client, call_id, turn["version"] + 5).status_code == 409  # a stale or wrong version
    assert client.post("/api/calls/999/setup-voice", files=AUDIO, data={"expected_version": "0"}).status_code == 404
    assert stt.calls == []


def _failures():
    from app.providers.base import ProviderUnavailable
    from app.providers.sarvam.client import SarvamError

    return [
        lambda: ScriptedSTT(error=SarvamError(503, "x", "down")),
        lambda: ScriptedSTT(error=ProviderUnavailable("no key")),
        lambda: ScriptedSTT("haan " * 60),  # 300 characters: not something an answer can be
    ]


@pytest.mark.parametrize("make_stt", _failures(), ids=["sarvam-error", "provider-unavailable", "over-long"])
def test_a_provider_error_or_an_over_long_transcript_is_voice_failed_and_changes_nothing(rx_open, make_stt):
    client = open_chat_client(rx_open)
    use_stt(client, make_stt())
    call_id, turn = ring_and_answer(client)
    out = speak(client, call_id, turn["version"]).json()
    assert say_texts(out) == [FAILED_LINE] and out["voice"] == "failed" and out["heard"] is None
    assert out["version"] == turn["version"] and out["ended"] is False and option_ids(out) == option_ids(turn)


def test_the_audio_and_the_transcript_are_never_stored(rx_open, rx_env):
    client, _stt, call_id, turn = at_agreement(rx_open, "haan", "saadhe aath")
    turn = speak(client, call_id, turn["version"]).json()
    turn = speak(client, call_id, turn["version"]).json()
    assert turn["heard"] == "saadhe aath"

    from app.db.connection import connect

    conn = connect(rx_env.db_path)
    try:
        dump = []
        for table in ("call_turns", "setup_calls", "calls", "alerts"):
            dump.extend(str(tuple(row)) for row in conn.execute(f"SELECT * FROM {table}"))
        joined = "\n".join(dump).lower()
        assert "saadhe" not in joined and "haan" not in joined
        patient_turns = conn.execute("SELECT intent, intent_source, text FROM call_turns WHERE speaker = 'patient' ORDER BY seq").fetchall()
        assert [tuple(t) for t in patient_turns] == [("yes", "stt", None), ("time:08:30", "stt", None)]
    finally:
        conn.close()
    stray = [p for p in rx_env.nadi_runtime_dir.rglob("*") if p.is_file() and p.suffix in {".webm", ".ogg", ".m4a", ".wav", ".mp3"}]
    assert stray == []


# -- a Hindi profile hears the whole call in Hindi ----------------------------------------------------------------------

import json  # noqa: E402
import re  # noqa: E402

from app.privacy import ScrubbedLLM  # noqa: E402
from app.refdata.loader import get_reference_data  # noqa: E402

DEVANAGARI = re.compile("[ऀ-ॿ]")
PLAN_TIMES = ["7:30", "8:30", "21:00"]  # the English walk of tests/test_setup_flow.py, with the same taps


def assert_all_hindi(turn, ref):
    for say in turn["say"]:
        assert say["lang"] == "hi" and say["phrase_id"] in ref.phrases["hi"], say
        assert DEVANAGARI.search(say["text"]), say  # the words are Hindi, not the English template


def test_a_hindi_profile_walks_the_whole_call_by_tap_in_hindi(rx_open):
    ref = get_reference_data("data")
    client = open_chat_client(rx_open, language="hi")
    call_id, turn = ring_and_answer(client, "hi")
    texts = []
    assert_all_hindi(turn, ref)
    for option in ("yes", "time:08:00", "time:13:30", "time:20:30", "time:22:00"):
        res = client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": option, "expected_version": turn["version"]})
        assert res.status_code == 200, res.text
        turn = res.json()
        assert_all_hindi(turn, ref)
        texts += say_texts(turn)
    assert [o["label"] for o in turn["options"]] == ["हाँ", "नहीं", "अभी नहीं"]
    plan = next(s["text"] for s in turn["say"] if s["phrase_id"] == "setup_plan")
    assert re.findall(r"\d{1,2}:\d{2}", plan) == PLAN_TIMES  # the same call times as the English plan
    assert "यह एसिडिटी के लिए है।" in texts  # Pan 40: the Hindi purpose from purposes_hi.json
    assert "यह बुखार या दर्द के लिए है।" in texts  # Dolo 650
    state = client.get("/api/chat/state").json()
    assert re.findall(r"\d{1,2}:\d{2}", state["plan_message"]) == PLAN_TIMES
    assert all(DEVANAGARI.search(m["text"]) for m in state["messages"] if m["who"] == "nadi")


def test_a_hindi_profile_answers_by_voice_in_hindi(rx_open, rx_env):
    ref = get_reference_data("data")
    client = open_chat_client(rx_open, language="hi")
    stt = use_stt(client, ScriptedSTT("हाँ", "साढ़े आठ", "डेढ़ बजे", "रात साढ़े आठ", "दस बजे", "हाँ जी"))
    call_id, turn = ring_and_answer(client, "hi")
    for _ in range(5):
        turn = speak(client, call_id, turn["version"]).json()
        assert_all_hindi(turn, ref)
    assert option_ids(turn) == ["yes", "no", "not_now"]
    done = speak(client, call_id, turn["version"]).json()
    assert done["ended"] is True and [s["phrase_id"] for s in done["say"]] == ["setup_agreed"]
    assert {call["language_code"] for call in stt.calls} == {"hi-IN"}

    from app.db.connection import connect

    conn = connect(rx_env.db_path)
    try:
        patient = conn.execute("SELECT breakfast, lunch, dinner, bedtime FROM patients WHERE id = 1").fetchone()
        assert tuple(patient) == ("08:30", "13:30", "20:30", "22:00")
    finally:
        conn.close()


def test_a_purpose_with_no_hindi_wording_or_a_sensitive_medicine_is_as_advised(rx_open):
    ref = get_reference_data("data")
    assert {d.sensitivity for d in ref.drugs} >= {"none", "sensitive"}
    sensitive = next(d for d in ref.drugs if d.sensitivity == "sensitive")
    assert sensitive.patient_purpose == "as advised by your doctor"
    # The sensitive row's purpose is never told, even though a wording exists for the shared phrase.
    from dataclasses import replace

    from app.calls.setup import _purpose
    from app.rx.machine import new_session
    from app.rx.model import Ctx

    class _Med:
        matched_brand = sensitive.brand

    ctx = Ctx(ref=ref, matcher=None, now=None, meals={})  # type: ignore[arg-type]
    assert _purpose(_Med(), "hi", ctx).phrase_id == "setup_advised"  # type: ignore[arg-type]
    gap = replace(ref, purposes={})  # no Hindi wording at all
    none_row = next(d for d in ref.drugs if d.sensitivity == "none")
    _Med.matched_brand = none_row.brand
    assert _purpose(_Med(), "hi", Ctx(ref=gap, matcher=None, now=None, meals={})).phrase_id == "setup_advised"  # type: ignore[arg-type]
    assert _purpose(_Med(), "en", Ctx(ref=gap, matcher=None, now=None, meals={})).phrase_id == "setup_purpose"  # type: ignore[arg-type]
    assert new_session  # imported only to prove the pure module path loads


# -- the live-only meal-time fallback ---------------------------------------------------------------------------------


class InnerLLM:
    """Plays sarvam-105b behind the scrubber: returns what it is told to, remembers the text it was sent."""

    live = True
    name = "fake-llm"

    def __init__(self, answer=None, error=None, then=None):
        self.answer = answer
        self.error = error
        self.then = then  # what it answers from the second question on, when given
        self.texts = []

    async def classify_json(self, *, system, text, schema, redact=()):
        self.texts.append(text)
        if self.error is not None:
            raise self.error
        return self.then if self.then is not None and len(self.texts) > 1 else self.answer


def use_llm(client, inner):
    client.app.state.providers = dataclasses.replace(client.app.state.providers, llm=ScrubbedLLM(inner))
    return inner


def setup_state(rx_env, call_id):
    from app.db.connection import connect

    conn = connect(rx_env.db_path)
    try:
        return json.loads(conn.execute("SELECT state_json FROM setup_calls WHERE call_id = ?", (call_id,)).fetchone()[0])
    finally:
        conn.close()


def at_breakfast(rx_open, *texts, llm=None):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("haan", *texts))
    inner = use_llm(client, llm) if llm is not None else None
    call_id, turn = ring_and_answer(client)
    turn = speak(client, call_id, turn["version"]).json()  # "haan"
    assert turn["say"][0]["phrase_id"] == "setup_ask_breakfast"
    return client, inner, call_id, turn


def test_the_fallback_proposes_a_time_and_only_the_patients_yes_stores_it(rx_open, rx_env):
    client, llm, call_id, turn = at_breakfast(rx_open, "Test Patient nashte ke time", "haan", llm=InnerLLM({"time": "08:15"}))
    asked = speak(client, call_id, turn["version"]).json()
    assert say_texts(asked) == ["Did you say 8:15?"] and asked["say"][0]["phrase_id"] == "setup_heard_time"
    assert option_ids(asked)[:2] == ["time:08:15", "yes"] and "time:08:00" in option_ids(asked)
    assert setup_state(rx_env, call_id)["meals"] == {} and setup_state(rx_env, call_id)["pending_time"] == "08:15"
    assert len(llm.texts) == 1 and "Test" not in llm.texts[0] and "Patient" not in llm.texts[0]  # the scrubber ran
    assert "<NAME>" in llm.texts[0] and "Meal: breakfast" in llm.texts[0]

    yes = speak(client, call_id, asked["version"]).json()  # "haan": now it is applied
    assert yes["say"][0]["phrase_id"] == "setup_ask_lunch"
    state = setup_state(rx_env, call_id)
    assert state["meals"] == {"breakfast": "08:15"} and state["pending_time"] is None
    assert len(llm.texts) == 1  # the model was not asked about the yes


@pytest.mark.parametrize("reply, stored", [("Yes, you can. Haan.", "08:15"), ("sure, please do", "08:15"), ("haan, 9 baje", "09:00")])
def test_a_natural_yes_accepts_the_proposed_time_unless_it_names_another(rx_open, rx_env, reply, stored):
    """fix(quick-yes): filler is allowed in a yes, but a clock time spoken beside it is the time the patient means."""
    client, _llm, call_id, turn = at_breakfast(rx_open, "nashte ke time", reply, llm=InnerLLM({"time": "08:15"}))
    asked = speak(client, call_id, turn["version"]).json()
    speak(client, call_id, asked["version"])
    state = setup_state(rx_env, call_id)
    assert state["meals"] == {"breakfast": stored} and state["pending_time"] is None


def test_the_proposed_time_can_be_accepted_by_tap_and_another_tap_replaces_it(rx_open, rx_env):
    client, _llm, call_id, turn = at_breakfast(rx_open, "nashte ke time", llm=InnerLLM({"time": "08:15"}))
    asked = speak(client, call_id, turn["version"]).json()
    tapped = client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": "yes", "expected_version": asked["version"]})
    assert tapped.status_code == 200 and tapped.json()["say"][0]["phrase_id"] == "setup_ask_lunch"
    assert setup_state(rx_env, call_id)["meals"] == {"breakfast": "08:15"}


def test_another_tap_while_a_time_waits_stores_that_tap_not_the_proposal(rx_open, rx_env):
    client, _llm, call_id, turn = at_breakfast(rx_open, "nashte ke time", llm=InnerLLM({"time": "08:15"}))
    asked = speak(client, call_id, turn["version"]).json()
    tapped = client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": "time:08:00", "expected_version": asked["version"]})
    assert tapped.status_code == 200
    state = setup_state(rx_env, call_id)
    assert state["meals"] == {"breakfast": "08:00"} and state["pending_time"] is None
    # An option that was never offered is still refused.
    bad = client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": "time:03:00", "expected_version": tapped.json()["version"]})
    assert bad.status_code == 422


@pytest.mark.parametrize("reply", ["kuch pata nahi", "hmm", "nahi", "abhi nahi", "9 baje"])
def test_any_reply_but_a_yes_drops_the_proposed_time(rx_open, rx_env, reply):
    client, _llm, call_id, turn = at_breakfast(rx_open, "nashte ke time", reply, llm=InnerLLM({"time": "08:15"}, then={"time": None}))
    asked = speak(client, call_id, turn["version"]).json()
    after = speak(client, call_id, asked["version"]).json()
    state = setup_state(rx_env, call_id)
    assert state["pending_time"] is None and "08:15" not in state["meals"].values()
    if reply == "9 baje":  # a readable time replaces it, deterministically
        assert state["meals"] == {"breakfast": "09:00"}
    else:
        assert after["say"][0]["phrase_id"] == "setup_ask_breakfast" and state["meals"] == {}


@pytest.mark.parametrize(
    "answer",
    [
        {"time": "20:00"},  # outside the breakfast window
        {"time": "8:15"},  # not HH:MM
        {"time": None},
        {"time": "08:15", "note": "x"},  # an extra key
        {"hour": 8},
        "08:15",
        ["08:15"],
        {"time": 815},
    ],
)
def test_a_proposal_that_is_not_a_usable_time_is_the_ordinary_unclear_path(rx_open, rx_env, answer):
    client, llm, call_id, turn = at_breakfast(rx_open, "nashte ke time", llm=InnerLLM(answer))
    out = speak(client, call_id, turn["version"]).json()
    assert out["say"][0]["phrase_id"] == "setup_ask_breakfast"
    state = setup_state(rx_env, call_id)
    assert state["pending_time"] is None and state["meals"] == {} and state["unclear"] == 1
    assert len(llm.texts) == 1


def test_a_proposal_not_after_the_meal_before_is_dropped(rx_open, rx_env):
    client, llm, call_id, turn = at_breakfast(rx_open, "11 baje", "dopahar ka time", llm=InnerLLM({"time": "11:00"}))
    lunch = speak(client, call_id, turn["version"]).json()  # breakfast 11:00
    assert lunch["say"][0]["phrase_id"] == "setup_ask_lunch"
    out = speak(client, call_id, lunch["version"]).json()
    assert out["say"][0]["phrase_id"] == "setup_ask_lunch" and setup_state(rx_env, call_id)["pending_time"] is None


@pytest.mark.parametrize("error", ["timeout", "unavailable", "sarvam"])
def test_a_model_problem_is_the_ordinary_unclear_path(rx_open, rx_env, error):
    import asyncio

    from app.providers.base import ProviderUnavailable
    from app.providers.sarvam.client import SarvamError

    exc = {"timeout": asyncio.TimeoutError(), "unavailable": ProviderUnavailable("down"), "sarvam": SarvamError(503, "x", "down")}[error]
    client, _llm, call_id, turn = at_breakfast(rx_open, "nashte ke time", llm=InnerLLM(error=exc))
    out = speak(client, call_id, turn["version"]).json()
    assert out["say"][0]["phrase_id"] == "setup_ask_breakfast" and out["ended"] is False
    assert setup_state(rx_env, call_id)["meals"] == {}


def test_the_model_is_never_asked_about_yes_no_not_now_or_the_agreement(rx_open, rx_env):
    llm = InnerLLM({"time": "08:15"})
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("hmm", "kya", "haan", "8", "1", "8", "10", "hmm kya", "kuch bhi", "nahi"))
    use_llm(client, llm)
    call_id, turn = ring_and_answer(client)
    for _ in range(9):  # two unclear at the agreement, a yes, four readable times, two unclear at the plan question
        turn = speak(client, call_id, turn["version"]).json()
    assert turn["say"][-1]["phrase_id"] in ("setup_ask_yes", "setup_tap_hint")
    assert llm.texts == []  # not once: no unreadable meal time was asked about
    refused = speak(client, call_id, turn["version"]).json()
    assert refused["ended"] is True and llm.texts == []


def test_a_meal_answer_that_is_a_yes_no_or_not_now_is_not_sent_to_the_model(rx_open):
    client, llm, call_id, turn = at_breakfast(rx_open, "haan", "nahi", "abhi nahi", llm=InnerLLM({"time": "08:15"}))
    for _ in range(3):
        turn = speak(client, call_id, turn["version"]).json()
        assert turn["ended"] is False and turn["say"][0]["phrase_id"] == "setup_ask_breakfast"
    assert llm.texts == []


def test_in_demo_mode_an_unreadable_meal_answer_is_asked_again_and_no_model_exists(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("haan", "nashte ke time"))
    assert client.app.state.providers.llm.live is False
    call_id, turn = ring_and_answer(client)
    turn = speak(client, call_id, turn["version"]).json()
    out = speak(client, call_id, turn["version"]).json()
    assert out["say"][0]["phrase_id"] == "setup_ask_breakfast"


# -- what Saaras returns for a real recording: language hint, no brand names, the shapes it writes -----------------------


@pytest.mark.parametrize("said", ["Haan.", "हाँ।", "Yes, haan.", "Okay.", "हां जी", "Haan haan.", "Theek hai.", "Yes, you can. Haan.", "You can go ahead."])
def test_a_spoken_yes_in_the_shape_saaras_writes_it_starts_the_interview(rx_open, said):
    client, stt, call_id, turn = at_agreement(rx_open, said)
    out = speak(client, call_id, turn["version"]).json()
    assert out["say"][0]["phrase_id"] == "setup_ask_breakfast" and out["heard"] == said
    assert [c["language_code"] for c in stt.calls] == ["unknown"] and stt.calls[0]["keyterms"] is None


def test_a_400_for_unknown_is_retried_with_the_profile_language_on_the_setup_call(rx_open):
    from app.providers.sarvam.client import SarvamError

    class RefuseUnknown(ScriptedSTT):
        async def transcribe(self, audio, *, file_name, content_type, language_code, keyterms=None):
            if language_code == "unknown":
                self.calls.append({"size": len(audio), "language_code": language_code, "keyterms": keyterms})
                raise SarvamError(400, "bad", "language not supported")
            return await super().transcribe(
                audio, file_name=file_name, content_type=content_type, language_code=language_code, keyterms=keyterms
            )

    client = open_chat_client(rx_open)
    stt = use_stt(client, RefuseUnknown("haan"))
    call_id, turn = ring_and_answer(client)
    out = speak(client, call_id, turn["version"]).json()
    assert out["voice"] == "ok" and out["say"][0]["phrase_id"] == "setup_ask_breakfast"
    assert [c["language_code"] for c in stt.calls] == ["unknown", "en-IN"]


def test_the_setup_route_logs_length_language_and_script_never_the_words(rx_open, caplog, monkeypatch):
    import logging

    monkeypatch.delenv("NADI_DEBUG_VOICE", raising=False)
    client, _stt, call_id, turn = at_agreement(rx_open, "Haan ji.")
    with caplog.at_level(logging.INFO, logger="nadi"):
        speak(client, call_id, turn["version"])
    assert "stt setup-voice sent=unknown returned=unknown chars=8 script=latin bytes=%d mime=audio/webm" % len(PAYLOAD) in caplog.text
    assert "setup-voice read step=consent intent=yes unclear=0" in caplog.text
    assert "Haan" not in caplog.text


BROWSER_AUDIO = {"audio": ("rec.webm", b"\x1aE\xdf\xa3" + b"opus-frames" * 300, "audio/webm")}  # what recorder.js uploads


@pytest.mark.parametrize("said", ["haan.", "Haan.", "haan", "हाँ।"])
def test_a_browser_recording_answered_haan_with_a_stop_moves_to_the_first_meal_question_not_setup_open(rx_open, said):
    """The exact request recorder.js and call_overlay.js send (multipart `audio` as rec.webm, audio/webm, and the turn's
    expected_version), a fake Saaras answering "haan." with its trailing full stop: the next question comes back."""
    client, stt, call_id, turn = at_agreement(rx_open, said)
    assert turn["say"][0]["phrase_id"] == "setup_open"
    res = client.post(
        f"/api/calls/{call_id}/setup-voice", files=BROWSER_AUDIO, data={"expected_version": str(turn["version"])}
    )
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["voice"] == "ok" and out["heard"] == said
    assert out["say"][0]["phrase_id"] == "setup_ask_breakfast"  # the first meal-time question, not setup_open again
    assert out["version"] == turn["version"] + 1 and out["ended"] is False
    assert all(o["id"].startswith("time:") for o in out["options"])
    assert stt.calls[0]["size"] == len(BROWSER_AUDIO["audio"][1])  # the whole recording reached the speech-to-text
