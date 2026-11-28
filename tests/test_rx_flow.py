"""The phase tracer through the API: sample -> read-back -> closed choices -> summary -> saved schedule (plan 02-05)."""

import hashlib
import io
import shutil
from datetime import date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.clock import IST
from app.config import Settings
from app.db.connection import connect
from app.main import create_app

REAL_DATA = Path("data")
PROFILE = {
    "name": "Test Patient",
    "phone": "9876543210",
    "language": "en",
    "caregiver_name": "Care Giver",
    "caregiver_phone": "9123456780",
}


@pytest.fixture
def rx_env(tmp_path):
    """A copy of the real data dir plus a small JPEG at samples/printed.jpg, and a runtime dir."""
    data = tmp_path / "data"
    shutil.copytree(REAL_DATA, data, ignore=shutil.ignore_patterns("runtime"))
    buffer = io.BytesIO()
    Image.new("RGB", (40, 60), (200, 180, 150)).save(buffer, "JPEG")
    (data / "samples" / "printed.jpg").write_bytes(buffer.getvalue())
    settings = Settings(
        nadi_data_dir=data,
        nadi_runtime_dir=tmp_path / "runtime",
        sarvam_api_key="",
        nadi_scheduler_enabled=False,
    )
    return settings


def make_client(settings, language="en"):
    client = TestClient(create_app(settings))
    client.__enter__()
    client.app.state.clock.jump_to(datetime(2026, 11, 28, 15, 0, tzinfo=IST))
    assert client.put("/api/patient", json={**PROFILE, "language": language}).status_code == 200
    return client


@pytest.fixture
def rx_client(rx_env):
    client = make_client(rx_env)
    yield client
    client.__exit__(None, None, None)


def start_printed(client):
    res = client.post("/api/rx/sample/printed")
    assert res.status_code == 200, res.text
    return res.json()


def answer(client, turn, type_, value=None):
    aw = turn["awaiting"]
    return client.post(
        f"/api/rx/{turn['prescription_id']}/answer",
        json={"type": type_, "value": value, "medicine_id": aw["medicine_id"], "expected_version": turn["version"]},
    )


def walk_choice(turn):
    """The option id the walk taps: Correct at a read-back, the value as read at a field, else the first option."""
    aw = turn["awaiting"]
    ids = [o["id"] for o in aw["options"]]
    if aw["kind"] == "confirm":
        return "correct" if "correct" in ids else "keep"
    if aw["kind"] == "brand_free":
        return "keep"
    if aw["kind"] == "field":
        card = next(m for m in turn["view"]["medicines"] if m["id"] == aw["medicine_id"])
        as_read = card["fields"][aw["field"]]["value"]
        for option_id in ids:
            if as_read is not None and option_id.partition(":")[2] == str(as_read):
                return option_id
    return ids[0]


def walk_to_summary(client, turn, limit=40):
    for _ in range(limit):
        if turn["status"] == "summary":
            return turn
        res = answer(client, turn, "choice", walk_choice(turn))
        assert res.status_code == 200, res.text
        turn = res.json()
        assert turn["say"], "every turn has something to say"
        assert all(s["text"] for s in turn["say"])
    raise AssertionError("never reached the summary")


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def test_the_tracer_from_sample_to_saved_schedule(rx_client, rx_env):
    client = rx_client
    photo_src = rx_env.nadi_data_dir / "samples" / "printed.jpg"
    before = sha(photo_src)
    queue = client.app.state.bus.subscribe()

    turn = start_printed(client)
    rx_id = turn["prescription_id"]
    assert turn["status"] == "confirming"
    assert turn["say"] and all(s["text"] for s in turn["say"])
    view = turn["view"]
    # The honesty label (D-16), the photo copy and the full list are on the very first turn.
    assert view["provenance_line"] == "Hand-written fixture (not recorded output)"
    assert view["photo_url"] == f"/api/rx/{rx_id}/photo"
    assert [m["title"] for m in view["medicines"]] == ["Dolo 650", "Pan 40", "Combiflam"]
    assert view["medicines"][0]["highlight"] is True
    assert client.get(view["photo_url"]).status_code == 200
    assert (rx_env.nadi_runtime_dir / "uploads" / f"{rx_id}.jpg").is_file()
    # The doubtful strength is a flagged field and a closed choice, never said as fact.
    assert view["medicines"][0]["fields"]["strength"]["doubtful"] is True
    assert turn["awaiting"]["kind"] == "field" and turn["awaiting"]["field"] == "strength"
    assert "650" not in " ".join(s["text"] for s in turn["say"][:-1])
    # Every card shows the matched generic ingredients, or says the name was not found.
    assert view["medicines"][0]["ingredients_line"] == "paracetamol"
    assert view["medicines"][2]["ingredients_line"] == "ibuprofen + paracetamol"

    summary = walk_to_summary(client, turn)
    assert summary["awaiting"]["kind"] == "summary"
    assert all(m["status"] == "confirmed" for m in summary["view"]["medicines"])

    # A stale screen is refused.
    stale = client.post(f"/api/rx/{rx_id}/confirm", json={"expected_version": summary["version"] - 1})
    assert stale.status_code == 409

    done = client.post(f"/api/rx/{rx_id}/confirm", json={"expected_version": summary["version"]})
    assert done.status_code == 200, done.text
    done = done.json()
    assert done["status"] == "done"
    assert [s["text"] for s in done["say"]] == ["The schedule is saved."]

    conn = connect(rx_env.db_path)
    try:
        rows = conn.execute("SELECT * FROM medicines ORDER BY position").fetchall()
        assert [r["brand"] for r in rows] == ["Dolo 650", "Pan 40", "Combiflam"]
        assert {r["provenance_kind"] for r in rows} == {"hand_written"}
        dolo, pan, combiflam = rows
        assert dolo["start_date"] == "2026-11-28" and date.fromisoformat(dolo["end_date"]) == date(2026, 12, 2)
        assert pan["start_date"] is not None and pan["slots_json"] != "[]"
        assert combiflam["is_sos"] == 1 and combiflam["slots_json"] == "[]" and combiflam["start_date"] is None
        status = conn.execute("SELECT status, photo_deleted_at FROM prescriptions WHERE id = ?", (rx_id,)).fetchone()
        assert status["status"] == "confirmed" and status["photo_deleted_at"] is not None
    finally:
        conn.close()

    # The copy is gone, the sample photo is untouched, an event told the dashboard.
    assert not (rx_env.nadi_runtime_dir / "uploads" / f"{rx_id}.jpg").exists()
    assert client.get(f"/api/rx/{rx_id}/photo").status_code == 404
    assert photo_src.is_file() and sha(photo_src) == before
    events = []
    while not queue.empty():
        events.append(queue.get_nowait())
    assert [e["data"] for e in events if e["type"] == "schedule.changed"] == [{"prescription_id": rx_id}]
    # A second confirm of the same prescription is refused.
    assert client.post(f"/api/rx/{rx_id}/confirm", json={"expected_version": done["version"]}).status_code == 409


def test_a_bare_yes_never_settles_a_doubtful_field(rx_client):
    turn = start_printed(rx_client)
    res = answer(rx_client, turn, "intent", "yes")
    assert res.status_code == 200
    again = res.json()
    assert again["awaiting"]["field"] == "strength"
    assert again["version"] == turn["version"] + 1
    assert [m["status"] for m in again["view"]["medicines"]] == ["pending"] * 3


def test_an_option_that_was_not_offered_is_refused(rx_client):
    turn = start_printed(rx_client)
    assert answer(rx_client, turn, "choice", "strength:999").status_code == 422
    assert answer(rx_client, turn, "choice", "correct").status_code == 422
    assert answer(rx_client, turn, "choice", None).status_code == 422
    # The refused answers changed nothing.
    again = rx_client.get(f"/api/rx/{turn['prescription_id']}").json()
    assert again["version"] == turn["version"]


def test_a_stale_screen_is_refused_and_a_malformed_body_is_422(rx_client):
    turn = start_printed(rx_client)
    rx_id = turn["prescription_id"]
    first = turn["awaiting"]["options"][0]["id"]
    ok = answer(rx_client, turn, "choice", first)
    assert ok.status_code == 200
    assert answer(rx_client, turn, "choice", first).status_code == 409  # the same tap again with the old version
    assert rx_client.post(f"/api/rx/{rx_id}/answer", json={"type": "shout", "expected_version": 1}).status_code == 422
    assert rx_client.post(f"/api/rx/{rx_id}/answer", json={"type": "choice"}).status_code == 422
    assert rx_client.post(f"/api/rx/{rx_id}/answer", json={"type": "choice", "value": first, "expected_version": "x"}).status_code == 422


def test_confirm_before_the_summary_is_refused(rx_client):
    turn = start_printed(rx_client)
    res = rx_client.post(f"/api/rx/{turn['prescription_id']}/confirm", json={"expected_version": turn["version"]})
    assert res.status_code == 409


def test_reload_returns_the_same_question(rx_client):
    turn = start_printed(rx_client)
    again = rx_client.get(f"/api/rx/{turn['prescription_id']}").json()
    assert again["status"] == "confirming" and again["version"] == turn["version"]
    assert again["awaiting"] == turn["awaiting"]
    assert again["say"] and again["view"]["photo_url"]


def test_start_needs_a_profile_and_a_known_sample(rx_env):
    with TestClient(create_app(rx_env)) as client:
        res = client.post("/api/rx/sample/printed")
        assert res.status_code == 409 and res.json()["detail"] == "Save the patient profile first"
        client.put("/api/patient", json=PROFILE)
        assert client.post("/api/rx/sample/nope").status_code == 404
        assert client.post("/api/rx/sample/..%2Fprinted").status_code == 404


def test_a_missing_fixture_is_a_409_with_the_message(rx_env):
    (rx_env.nadi_data_dir / "samples" / "fixtures" / "neat.json").unlink()
    with TestClient(create_app(rx_env)) as client:
        client.put("/api/patient", json=PROFILE)
        res = client.post("/api/rx/sample/neat")
        assert res.status_code == 409
        assert "not available" in res.json()["detail"]


def test_without_a_photo_the_view_says_so_and_the_flow_still_works(rx_env):
    (rx_env.nadi_data_dir / "samples" / "printed.jpg").unlink()
    with TestClient(create_app(rx_env)) as client:
        client.put("/api/patient", json=PROFILE)
        turn = client.post("/api/rx/sample/printed").json()
        assert turn["view"]["photo_url"] is None
        assert client.get(f"/api/rx/{turn['prescription_id']}/photo").status_code == 404


def test_hindi_profile_speaks_hindi(rx_env):
    client = make_client(rx_env, language="hi")
    try:
        turn = start_printed(client)
        assert turn["lang"] == "hi"
        assert all(s["lang"] == "hi" for s in turn["say"])
        assert not turn["say"][0]["text"].isascii()
    finally:
        client.__exit__(None, None, None)
