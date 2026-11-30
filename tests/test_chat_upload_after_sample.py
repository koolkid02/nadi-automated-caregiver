"""A photo sent after a sample, or with none first, opens in the chat and the patient page shows it.

Regression for the patient page that showed only the greeting after an upload: the app clock had been moved forward
for a demo (Next slot) while a plan was saved, and was then put back (Reset). The saved plan carried a created_at in the
future, so "the newest chat prescription" (ordered by created_at) was that old plan, never the photo just read.
"""

import json
from datetime import timedelta
from pathlib import Path

import pytest

from tests.conftest import RX_NOW
from tests.test_chat_upload import poll, send_photo
from tests.test_rx_upload import FakeVision, row_of, swap_vision
from tests.test_setup_flow import open_chat_client, tap

FIXTURES = Path("data/samples/fixtures")


def _response(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))["response"]


def _save_a_plan(client):
    """Sample, its doubts by tap, the setup call answered with Yes: the plan is saved (the row is 'confirmed')."""
    chat = client.post("/api/chat/sample/printed").json()
    chat = tap(client, chat, "strength:650")
    while chat["stage"] == "doubts":
        chat = tap(client, chat)
    call_id = chat["call"]["call_id"]
    turn = client.post(f"/api/calls/{call_id}/answer").json()
    for option in ("yes", "time:08:00", "time:13:30", "time:20:30", "time:22:00", "yes"):
        res = client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": option, "expected_version": turn["version"]})
        assert res.status_code == 200, res.text
        turn = res.json()
    assert turn["ended"] is True
    return chat["prescription_id"]


@pytest.mark.parametrize("samples", [[], ["neat"], ["neat", "printed"]])
@pytest.mark.parametrize("fixture", ["neat", "printed", "messy"])
def test_a_read_photo_shows_in_app_state_and_chat_state(rx_open, rx_env, samples, fixture):
    client = open_chat_client(rx_open)
    for sample in samples:
        assert client.post(f"/api/chat/sample/{sample}").status_code == 200
    swap_vision(client, FakeVision(response=_response(fixture)))

    rx_id = send_photo(client).json()["prescription_id"]
    assert poll(client, rx_id)["state"] == "done"
    assert json.loads(row_of(rx_env, rx_id)["session_json"])["mode"] == "chat"

    chat_state = client.get("/api/chat/state").json()
    app_state = client.get("/api/app/state").json()
    assert chat_state["stage"] != "empty" and chat_state["prescription_id"] == rx_id
    assert app_state["stage"] != "empty" and app_state["prescription_id"] == rx_id
    assert len(app_state["messages"]) > 1  # more than the greeting


def test_a_photo_after_the_clock_was_moved_forward_and_back_still_shows(rx_open, rx_env):
    client = open_chat_client(rx_open)
    clock = client.app.state.clock
    clock.jump_to(RX_NOW + timedelta(hours=7))  # Demo > Next slot
    saved_id = _save_a_plan(client)
    assert row_of(rx_env, saved_id)["status"] == "confirmed"
    clock.jump_to(RX_NOW)  # Demo > Reset: the saved plan is now stamped in the future

    # A sample, then a photo, each shown by the state endpoints the page reads.
    chat = client.post("/api/chat/sample/neat").json()
    state = client.get("/api/app/state").json()
    assert state["prescription_id"] == chat["prescription_id"] != saved_id and state["stage"] != "empty"

    swap_vision(client, FakeVision(response=_response("printed")))
    rx_id = send_photo(client).json()["prescription_id"]
    assert poll(client, rx_id)["state"] == "done"
    for path in ("/api/chat/state", "/api/app/state"):
        shown = client.get(path).json()
        assert shown["prescription_id"] == rx_id and shown["stage"] != "empty", path
    assert client.get("/api/rx/active").json()["prescription_id"] == rx_id
