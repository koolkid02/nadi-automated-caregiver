"""The patient's thread has no greeting at all (quick-call-doubts).

The old "Namaste {name}, this is Nadi. You went to the doctor, right? ..." bubble, and its spoken version, are gone: the thread
starts empty (only the composer and the sample button), after a sample, a photo, a refresh and a reset. The one Nadi line that
follows a prescription is the "you'll get a call shortly" line, and it occurs once.
"""

import json
from pathlib import Path

from tests.test_chat_upload import poll, send_photo
from tests.test_patient_app import CALLING_EN, app_state
from tests.test_rx_upload import FakeVision, swap_vision
from tests.test_setup_flow import open_chat_client

FIXTURES = Path("data/samples/fixtures")


def _no_greeting(state) -> None:
    assert all(m["id"] != "greeting" for m in state["messages"])
    assert not any("went to the doctor" in m["text"] for m in state["messages"])
    ids = [m["id"] for m in state["messages"]]
    assert len(ids) == len(set(ids))  # no bubble of the thread appears twice


def test_no_greeting_after_a_sample_then_a_photo_then_a_refresh(rx_open, rx_env):
    client = open_chat_client(rx_open)
    state = app_state(client)
    assert state["messages"] == []

    assert client.post("/api/chat/sample/neat?surface=app").status_code == 200
    _no_greeting(app_state(client))

    response = json.loads((FIXTURES / "printed.json").read_text(encoding="utf-8"))["response"]
    swap_vision(client, FakeVision(response=response))
    rx_id = send_photo(client).json()["prescription_id"]
    assert poll(client, rx_id)["state"] == "done"

    for _ in range(3):  # a refresh is a fresh read of the same state: the one line never grows
        state = app_state(client)
        _no_greeting(state)
        assert [m["text"] for m in state["messages"]].count(CALLING_EN) <= 1


def test_no_greeting_after_a_reset(rx_open):
    client = open_chat_client(rx_open)
    assert client.post("/api/chat/sample/printed?surface=app").status_code == 200
    assert client.post("/api/demo/reset").status_code == 200
    _no_greeting(app_state(client))
    assert client.post("/api/demo/reset").status_code == 200
    _no_greeting(app_state(client))
