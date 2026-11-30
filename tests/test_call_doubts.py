"""The setup call asks the prescription's open doubts by voice (quick-call-doubts).

A prescription sent from the patient's own screen (?surface=app) is not asked about in the chat: the chat shows one Nadi line,
the setup call rings at once, and after the opening yes the call asks each doubt the rx machine holds, through the same
reducer as the chat's answer route. Fake STT only: no live call.
"""

import json
from pathlib import Path

from tests.test_chat_upload import jpeg_with_exif, poll
from tests.test_patient_app import CALLING_EN, app_state
from tests.test_rx_upload import FakeVision, swap_vision
from tests.test_setup_flow import open_chat_client
from tests.test_setup_voice import ScriptedSTT, speak, use_stt

FIXTURES = Path("data/samples/fixtures")


def texts(turn):
    return [s["text"] for s in turn["say"]]


def ids(turn):
    return [o["id"] for o in turn["options"]]


def photo_to_call(client):
    """Send the printed prescription as a photo from the patient's screen; returns (call_id, ringing state)."""
    response = json.loads((FIXTURES / "printed.json").read_text(encoding="utf-8"))["response"]
    swap_vision(client, FakeVision(response=response))
    sent = client.post(
        "/api/chat/upload?surface=app", files={"photo": ("rx.jpg", jpeg_with_exif(), "image/jpeg")}
    )
    assert sent.status_code == 200, sent.text
    rx_id = sent.json()["prescription_id"]
    for _ in range(100):
        body = client.get(f"/api/chat/{rx_id}/extraction?surface=app").json()
        if body["state"] != "running":
            break
    assert body["state"] == "done", body
    chat = body["chat"]
    return chat["call"]["call_id"], chat, rx_id


def test_photo_then_call_asks_the_doubts_by_voice_then_meal_times_then_saves(rx_open, rx_env):
    client = open_chat_client(rx_open)
    stt = use_stt(client, ScriptedSTT(
            "haan", "six fifty 650", "pan", "pan 40", "saadhe saat", "dedh baje", "saadhe aath", "das baje", "yes"
        ))
    call_id, chat, rx_id = photo_to_call(client)

    # The chat: ONE Nadi line, no doubt bubble and no tap chip.
    state = app_state(client)
    assert state["stage"] == "calling"
    assert [m["who"] for m in state["messages"]] == ["sender", "nadi"]
    assert state["messages"][-1]["text"] == CALLING_EN
    assert state["quick_replies"] == [] and chat["quick_replies"] == []

    turn = client.post(f"/api/calls/{call_id}/answer").json()
    assert turn["say"][0]["phrase_id"] == "setup_open"

    res = speak(client, call_id, turn["version"])  # haan: the agreement
    assert res.status_code == 200, res.text
    turn = res.json()
    assert "Which strength: 500 or 650?" in texts(turn) and ids(turn) == ["strength:500", "strength:650"]

    turn = speak(client, call_id, turn["version"]).json()  # "six fifty 650": the strength
    assert turn["heard"] == "six fifty 650"
    assert "Which medicine is it: Pan 40 or Pan-D?" in texts(turn)

    turn = speak(client, call_id, turn["version"]).json()  # "pan": the word both options share is not a choice
    assert "Which medicine is it: Pan 40 or Pan-D?" in texts(turn)  # asked once more, nothing picked
    assert ids(turn)[:2] == ["brand:pan", "brand:pan d"]
    assert "You can also tap an answer on the screen." not in texts(turn)  # only after the second unclear one

    turn = speak(client, call_id, turn["version"]).json()  # "pan 40"
    assert "What time do you usually have breakfast?" in texts(turn)  # the doubts are done: meal times next

    for _ in range(4):  # 7:30, 1:30, 8:30, 10:00
        turn = speak(client, call_id, turn["version"]).json()
    assert "Shall I save this plan?" in texts(turn)
    turn = speak(client, call_id, turn["version"]).json()  # yes
    assert turn["ended"] is True
    assert stt.texts == []

    assert app_state(client)["stage"] == "agreed"
    plan = next(m for m in app_state(client)["messages"] if m["kind"] == "plan")
    assert "Dolo" in plan["text"] and "Pan" in plan["text"]  # the plan was built from the spoken answers
    assert client.get("/api/chat/state").json()["stage"] == "agreed"


def test_an_unclear_answer_asks_again_then_points_out_the_taps_and_never_picks(rx_open, rx_env):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("haan", "hmm what", "I am not sure", "the white one"))
    call_id, _chat, rx_id = photo_to_call(client)
    turn = client.post(f"/api/calls/{call_id}/answer").json()
    turn = speak(client, call_id, turn["version"]).json()
    assert ids(turn) == ["strength:500", "strength:650"]
    turn = speak(client, call_id, turn["version"]).json()  # first unclear: asked again, no hint yet
    assert "Which strength: 500 or 650?" in texts(turn)
    assert "You can also tap an answer on the screen." not in texts(turn)
    turn = speak(client, call_id, turn["version"]).json()  # second unclear: the taps are pointed out
    assert "Which strength: 500 or 650?" in texts(turn)
    assert turn["say"][-1]["phrase_id"] == "setup_tap_doubt_hint"
    assert ids(turn) == ["strength:500", "strength:650"]
    turn = speak(client, call_id, turn["version"]).json()  # still unclear: nothing was ever picked
    assert ids(turn) == ["strength:500", "strength:650"]
    # a tap answers it through the same reducer
    turn = client.post(
        f"/api/calls/{call_id}/setup-reply", json={"option_id": "strength:500", "expected_version": turn["version"]}
    ).json()
    assert "Which medicine is it: Pan 40 or Pan-D?" in texts(turn)


def test_stop_calling_me_at_a_doubt_is_not_now_and_a_warning_word_comes_first(rx_open, rx_env):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("haan", "I have chest pain", "stop calling me"))
    call_id, _chat, rx_id = photo_to_call(client)
    turn = client.post(f"/api/calls/{call_id}/answer").json()
    turn = speak(client, call_id, turn["version"]).json()
    turn = speak(client, call_id, turn["version"]).json()  # the warning: the 108 line, the same question again
    assert "108" in " ".join(texts(turn)) and "Which strength: 500 or 650?" in texts(turn)
    assert client.get("/api/alerts").json()["alerts"]
    turn = speak(client, call_id, turn["version"]).json()
    assert turn["ended"] is True
    state = client.get("/api/setup/status").json()
    assert state["status"] == "not_now" and state["calls_stopped"] is False


def test_the_caregiver_setup_chat_still_asks_its_doubts_in_the_chat(rx_open):
    client = open_chat_client(rx_open)
    chat = client.post("/api/chat/sample/printed").json()  # no ?surface=app: the caregiver's /setup flow
    assert chat["stage"] == "doubts"
    assert [r["id"] for r in chat["quick_replies"]] == ["strength:500", "strength:650"]
    assert chat["call"] is None
