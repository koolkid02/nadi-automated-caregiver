"""The patient's greeting is one message (quick-confident): the first of the conversation, never a second copy.

The user saw "Namaste {name}, this is Nadi. You went to the doctor, right? ..." again after each upload, refresh or reset. The
server's thread (app/api/patient_app.py patient_thread) was checked first: it builds exactly one bubble with id "greeting" at the
head of every state read and no other line holds that text, so the repeat came from the page, which wiped the thread and re-read
the greeting aloud for every new prescription (tests/test_patient_app_js.py pins that rule). These tests pin the server side: after a
sample, then a photo, then a refresh, and after a reset, the greeting occurs at most once and is always the first message.
"""

import json
from pathlib import Path

from tests.test_chat_upload import poll, send_photo
from tests.test_patient_app import GREETING_EN, app_state
from tests.test_rx_upload import FakeVision, swap_vision
from tests.test_setup_flow import open_chat_client

FIXTURES = Path("data/samples/fixtures")


def _greetings(state) -> list[dict]:
    return [m for m in state["messages"] if m["id"] == "greeting" or m["text"] == GREETING_EN]


def _once_and_first(state) -> None:
    assert len(_greetings(state)) <= 1
    if state["messages"]:
        assert state["messages"][0]["id"] == "greeting"
    ids = [m["id"] for m in state["messages"]]
    assert len(ids) == len(set(ids))  # no bubble of the thread appears twice


def test_the_greeting_occurs_at_most_once_after_a_sample_then_a_photo_then_a_refresh(rx_open, rx_env):
    client = open_chat_client(rx_open)
    state = app_state(client)
    assert len(_greetings(state)) == 1
    _once_and_first(state)

    assert client.post("/api/chat/sample/neat").status_code == 200
    _once_and_first(app_state(client))

    response = json.loads((FIXTURES / "printed.json").read_text(encoding="utf-8"))["response"]
    swap_vision(client, FakeVision(response=response))
    rx_id = send_photo(client).json()["prescription_id"]
    assert poll(client, rx_id)["state"] == "done"

    for _ in range(3):  # a refresh is a fresh read of the same state: the greeting never grows
        state = app_state(client)
        assert state["prescription_id"] == rx_id
        _once_and_first(state)
        assert len(_greetings(state)) == 1


def test_the_greeting_occurs_once_after_a_reset(rx_open):
    client = open_chat_client(rx_open)
    assert client.post("/api/chat/sample/printed").status_code == 200
    assert client.post("/api/demo/reset").status_code == 200
    state = app_state(client)
    _once_and_first(state)
    assert len(_greetings(state)) == 1
    assert client.post("/api/demo/reset").status_code == 200
    assert len(_greetings(app_state(client))) == 1
