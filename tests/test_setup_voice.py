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
