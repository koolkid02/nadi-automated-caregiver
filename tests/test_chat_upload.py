"""A prescription photo sent in the chat (plan 02.1-05: SETUP-01 photo half, D-02, T-02.1-12, T-02.1-13), through the API.

Same harness as the other chat tests: demo mode, the app clock at Sat 28 Nov 2026 15:00 IST, a saved profile with call
consent. Document AI is played by a fake live vision provider swapped into the running app; no network, no key.
"""

import hashlib
import json
import time
from pathlib import Path

import pytest

from app.db.connection import connect
from app.providers.base import ProviderUnavailable
from tests.test_photo_prep import jpeg_with_exif
from tests.test_rx_upload import FakeVision, row_of, stored_photos, swap_vision
from tests.test_setup_flow import open_chat_client, tap

DEMO_MESSAGE = "Reading new photos needs a Sarvam key — try one of the 3 sample prescriptions."
PRINTED = json.loads(Path("data/samples/fixtures/printed.json").read_text(encoding="utf-8"))["response"]


def send_photo(client, data=None):
    return client.post("/api/chat/upload", files={"photo": ("rx.jpg", data or jpeg_with_exif(), "image/jpeg")})


def poll(client, rx_id, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get(f"/api/chat/{rx_id}/extraction").json()
        if body["state"] != "running":
            return body
        time.sleep(0.05)
    raise AssertionError("the reading never settled")


def count(client, sql, *args):
    conn = connect(client.app.state.settings.db_path)
    try:
        return conn.execute(sql, args).fetchone()[0]
    finally:
        conn.close()


# -- no key: nothing is faked, nothing is stored (D-11, T-02.1-12) ------------------------------------------


def test_no_key_a_photo_in_the_chat_says_it_needs_a_sarvam_key_and_stores_nothing(rx_open, rx_env):
    client = open_chat_client(rx_open)
    res = send_photo(client)
    assert res.status_code == 200, res.text
    chat = res.json()
    assert chat["stage"] == "empty" and chat["prescription_id"] is None and chat["quick_replies"] == []
    assert DEMO_MESSAGE in [m["text"] for m in chat["messages"]]
    assert all(m["who"] == "nadi" for m in chat["messages"])  # no medicine, no extraction invented
    assert count(client, "SELECT COUNT(*) FROM prescriptions") == 0
    assert stored_photos(rx_env) == []
    # Sending a second photo says it again (the line has a fresh id each time).
    again = send_photo(client).json()
    assert {m["id"] for m in chat["messages"] if m["text"] == DEMO_MESSAGE}.isdisjoint(
        m["id"] for m in again["messages"] if m["text"] == DEMO_MESSAGE
    )


def test_no_key_the_exact_bytes_of_a_recorded_sample_open_it_in_the_chat(rx_open, rx_env):
    photo = jpeg_with_exif((60, 40), orientation=1)
    path = rx_env.nadi_data_dir / "samples" / "fixtures" / "printed.json"
    fixture = json.loads(path.read_text(encoding="utf-8"))
    fixture["provenance"]["image_sha256"] = hashlib.sha256(photo).hexdigest()
    path.write_text(json.dumps(fixture), encoding="utf-8")
    client = open_chat_client(rx_open)

    chat = send_photo(client, photo).json()
    assert chat["stage"] == "doubts" and chat["prescription_id"]
    assert chat["messages"][0]["who"] == "sender"
    assert all("audio_url" not in m for m in chat["messages"])  # chat lines are text only
    conn = connect(client.app.state.settings.db_path)
    try:
        session = json.loads(conn.execute("SELECT session_json FROM prescriptions").fetchone()[0])
    finally:
        conn.close()
    assert session["mode"] == "chat"


def test_a_photo_before_the_profile_is_saved_is_refused_with_409(rx_env):
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app(rx_env)) as client:  # no profile saved
        res = send_photo(client)
        assert res.status_code == 409, res.text
        assert count(client, "SELECT COUNT(*) FROM prescriptions") == 0


# -- a live reading continues in the chat's doubt flow (D-02) -----------------------------------------------


def test_a_read_photo_continues_in_the_chat_and_asks_only_the_doubtful_strength(rx_open, rx_env):
    client = open_chat_client(rx_open)
    fake = swap_vision(client, FakeVision(response=PRINTED))

    res = send_photo(client)
    assert res.status_code == 200, res.text
    reading = res.json()
    rx_id = reading["prescription_id"]
    assert reading["stage"] == "reading" and rx_id
    assert [m["text"] for m in reading["messages"]] == ["I'm reading the prescription, this takes about a minute."]
    assert all("audio_url" not in m for m in reading["messages"])

    settled = poll(client, rx_id)
    assert settled["state"] == "done" and settled["chat"] is not None
    chat = settled["chat"]
    assert chat["stage"] == "doubts" and chat["call"] is None
    assert chat["messages"][0]["who"] == "sender"
    assert chat["messages"][0]["label"] == "Read by Sarvam Document AI from your photo"
    assert [r["id"] for r in chat["quick_replies"]] == ["strength:500", "strength:650"]
    assert len(fake.calls) == 1
    row = row_of(rx_env, rx_id)
    assert row["status"] == "confirming" and row["source"] == "upload" and row["version"] == 1
    assert json.loads(row["session_json"])["mode"] == "chat"

    # A second poll after the conversion shows the same chat and does not move the version again.
    again = client.get(f"/api/chat/{rx_id}/extraction").json()
    assert again["state"] == "done" and again["chat"]["version"] == 1 and again["chat"]["stage"] == "doubts"
    assert row_of(rx_env, rx_id)["version"] == 1

    # The doubts are answered by tap in the chat, and the setup call follows.
    chat = tap(client, again["chat"], "strength:650")
    while chat["stage"] == "doubts":
        chat = tap(client, chat)
    assert chat["stage"] == "calling" and chat["call"]["placed"] is True
    assert count(client, "SELECT COUNT(*) FROM calls WHERE kind = 'setup'") == 1
    assert count(client, "SELECT COUNT(*) FROM medicines") == 0  # nothing is scheduled before the patient's Yes


def test_the_old_confirm_route_refuses_a_chat_prescription_and_saves_nothing(rx_open, rx_env):
    """MUST-FIX carry-over from 02.1-02: one setup path. /api/rx/active shows a chat-mode prescription, but only the
    patient's Yes on the setup call may save it (it carries the call consent and the meal times)."""
    client = open_chat_client(rx_open)
    chat = client.post("/api/chat/sample/printed").json()
    while chat["stage"] == "doubts":
        chat = tap(client, chat)
    rx_id = chat["prescription_id"]
    assert client.get("/api/rx/active").json()["prescription_id"] == rx_id  # the Phase 2 route still sees it

    res = client.post(f"/api/rx/{rx_id}/confirm", json={"expected_version": chat["version"]})
    assert res.status_code == 409, res.text
    assert "chat" in res.json()["detail"]
    assert row_of(rx_env, rx_id)["status"] == "confirming"
    assert count(client, "SELECT COUNT(*) FROM medicines") == 0
    assert stored_photos(rx_env) != []  # the photo copy is untouched until the patient's Yes


# -- a photo Nadi cannot read (D-09, D-18) -----------------------------------------------------------------


def failed_photo(client, rx_env):
    swap_vision(client, FakeVision(error=ProviderUnavailable("no")))
    rx_id = send_photo(client).json()["prescription_id"]
    return rx_id, poll(client, rx_id)


def test_a_photo_that_cannot_be_read_offers_retake_and_typing_in_the_chat(rx_open, rx_env):
    client = open_chat_client(rx_open)
    rx_id, settled = failed_photo(client, rx_env)
    assert settled["state"] == "failed"
    chat = settled["chat"]
    assert chat["stage"] == "failed" and chat["prescription_id"] == rx_id
    assert [m["text"] for m in chat["messages"]] == ["I couldn't read the photo."]
    assert [(r["kind"], r["label"]) for r in chat["quick_replies"]] == [("retake", "Retake photo"), ("type", "Type the medicines")]
    assert row_of(rx_env, rx_id)["status"] == "failed"


def test_typing_after_a_failed_photo_abandons_it_and_removes_its_copy(rx_open, rx_env):
    client = open_chat_client(rx_open)
    rx_id, _ = failed_photo(client, rx_env)
    assert stored_photos(rx_env) != []  # the photo copy waits until the sender decides

    typed = client.post("/api/chat/typed", json={"text": "Dolo 650 1-0-1 after food 5 days"})
    assert typed.status_code == 200, typed.text
    assert typed.json()["prescription_id"] != rx_id
    assert row_of(rx_env, rx_id)["status"] == "abandoned"
    assert stored_photos(rx_env) == []


def test_a_second_photo_after_a_failure_replaces_the_first(rx_open, rx_env):
    client = open_chat_client(rx_open)
    first, _ = failed_photo(client, rx_env)
    swap_vision(client, FakeVision(response=PRINTED))
    second = send_photo(client).json()["prescription_id"]
    assert poll(client, second)["state"] == "done"
    assert row_of(rx_env, first)["status"] == "abandoned"
    assert len(stored_photos(rx_env)) == 1


@pytest.mark.parametrize(
    "bad,status",
    [(b"", 422), (b"not an image", 415)],
    ids=["no-photo-part", "not-an-image"],
)
def test_a_bad_upload_keeps_the_phase_2_status_and_stores_nothing(rx_open, rx_env, bad, status):
    client = open_chat_client(rx_open)
    swap_vision(client, FakeVision(response=PRINTED))
    if bad == b"":
        res = client.post("/api/chat/upload", files={"other": ("rx.jpg", b"x", "image/jpeg")})
    else:
        res = send_photo(client, bad)
    assert res.status_code == status, res.text
    assert count(client, "SELECT COUNT(*) FROM prescriptions") == 0
    assert stored_photos(rx_env) == []
