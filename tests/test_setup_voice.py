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
    assert all(call["language_code"] == "en-IN" and call["keyterms"] is None for call in stt.calls)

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


@pytest.mark.parametrize("said", ["theek hai", "okay", "haan ji", "yes", "हाँ", "haan, theek hai"])
def test_a_spoken_yes_at_the_agreement_moves_to_the_meal_questions(rx_open, said):
    client, _stt, call_id, turn = at_agreement(rx_open, said)
    out = speak(client, call_id, turn["version"]).json()
    assert out["say"][0]["phrase_id"] == "setup_ask_breakfast" and out["version"] == turn["version"] + 1
    assert out["heard"] == said and out["ended"] is False


@pytest.mark.parametrize("said", ["nahi", "no", "mat karo", "theek nahi hai", "नहीं"])
def test_a_spoken_no_ends_the_call_and_stops_all_calls(rx_open, said):
    client, _stt, call_id, turn = at_agreement(rx_open, said)
    out = speak(client, call_id, turn["version"]).json()
    assert out["ended"] is True and [s["phrase_id"] for s in out["say"]] == ["setup_refused"]
    assert client.get("/api/setup/status").json()["calls_stopped"] is True


@pytest.mark.parametrize("said", ["abhi nahi", "baad mein", "not now", "later", "अभी नहीं", "बाद में"])
def test_not_now_is_never_a_no_and_saves_nothing(rx_open, said):
    client, _stt, call_id, turn = at_agreement(rx_open, said)
    out = speak(client, call_id, turn["version"]).json()
    assert out["ended"] is True and [s["phrase_id"] for s in out["say"]] == ["setup_not_now"]
    assert client.get("/api/setup/status").json()["calls_stopped"] is False  # a No would have stopped the calls
    assert client.get("/api/chat/state").json()["stage"] == "not_now"  # waiting, with Call again


@pytest.mark.parametrize("said", ["", "   ", "hmm", "achha", "kya bola", "maybe tomorrow I will think", "8 baje"])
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
    client, _stt, call_id, turn = at_agreement(rx_open, "haan", "8", "1", "8", "10", "hmm kya", "nahi nahi samajh", "theek hai")
    for _ in range(5):
        turn = speak(client, call_id, turn["version"]).json()
    assert option_ids(turn) == ["yes", "no", "not_now"] and turn["say"][-1]["phrase_id"] == "setup_ask_yes"
    unclear = speak(client, call_id, turn["version"]).json()
    assert [s["phrase_id"] for s in unclear["say"]] == ["setup_ask_yes"] and unclear["ended"] is False
    refused = speak(client, call_id, unclear["version"]).json()  # "nahi nahi samajh" has a negation: a no
    assert refused["ended"] is True and [s["phrase_id"] for s in refused["say"]] == ["setup_refused"]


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
