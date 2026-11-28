"""The photo copy lives only until the schedule is confirmed (RX-05, T-02-12), and a confirmation can resume (plan 02-05)."""

import hashlib
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from app.clock import IST
from app.db.connection import connect
from app.main import create_app

RX_NOW = datetime(2026, 11, 28, 15, 0, tzinfo=IST)
PROFILE = {
    "name": "Test Patient",
    "phone": "9876543210",
    "language": "en",
    "caregiver_name": "Care Giver",
    "caregiver_phone": "9123456780",
}


def start(client, sample="printed"):
    res = client.post(f"/api/rx/sample/{sample}")
    assert res.status_code == 200, res.text
    return res.json()


def uploads(settings) -> list[str]:
    folder = settings.nadi_runtime_dir / "uploads"
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def digest(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def statuses(settings) -> dict[str, str]:
    conn = connect(settings.db_path)
    try:
        return {r["id"]: r["status"] for r in conn.execute("SELECT id, status FROM prescriptions")}
    finally:
        conn.close()


def test_confirm_leaves_no_photo_and_commits_the_rows_first(rx_client, rx_env, rx_walk):
    sample = rx_env.nadi_data_dir / "samples" / "printed.jpg"
    before = digest(sample)
    turn = start(rx_client)
    rx_id = turn["prescription_id"]
    assert uploads(rx_env) == [f"{rx_id}.jpg"]
    summary = rx_walk(rx_client, turn)
    assert uploads(rx_env) == [f"{rx_id}.jpg"]  # still there until the schedule is confirmed
    assert rx_client.post(f"/api/rx/{rx_id}/confirm", json={"expected_version": summary["version"]}).status_code == 200
    assert uploads(rx_env) == []
    assert digest(sample) == before
    assert rx_client.get(f"/api/rx/{rx_id}/photo").status_code == 404
    conn = connect(rx_env.db_path)
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM medicines WHERE prescription_id = ?", (rx_id,)).fetchone()["n"] == 3
        row = conn.execute("SELECT status, photo_deleted_at FROM prescriptions WHERE id = ?", (rx_id,)).fetchone()
        assert row["status"] == "confirmed" and row["photo_deleted_at"]
    finally:
        conn.close()


def test_a_failed_confirm_keeps_the_photo(rx_client, rx_env):
    turn = start(rx_client)
    rx_id = turn["prescription_id"]
    res = rx_client.post(f"/api/rx/{rx_id}/confirm", json={"expected_version": turn["version"]})
    assert res.status_code == 409
    assert uploads(rx_env) == [f"{rx_id}.jpg"]
    assert rx_client.get(f"/api/rx/{rx_id}/photo").status_code == 200


def test_start_over_deletes_the_copy_and_keeps_the_sample(rx_client, rx_env):
    sample = rx_env.nadi_data_dir / "samples" / "printed.jpg"
    before = digest(sample)
    turn = start(rx_client)
    rx_id = turn["prescription_id"]
    res = rx_client.post(f"/api/rx/{rx_id}/abandon")
    assert res.status_code == 200 and res.json()["status"] == "abandoned"
    assert uploads(rx_env) == []
    assert digest(sample) == before
    assert rx_client.get(f"/api/rx/{rx_id}/photo").status_code == 404
    assert statuses(rx_env)[rx_id] == "abandoned"
    assert rx_client.get("/api/rx/active").status_code == 204
    # Start over twice is harmless; a refused answer afterwards is a 409, not a crash.
    assert rx_client.post(f"/api/rx/{rx_id}/abandon").status_code == 200
    answer = {"type": "choice", "value": "x", "expected_version": turn["version"]}
    assert rx_client.post(f"/api/rx/{rx_id}/answer", json=answer).status_code == 409


def test_a_confirmed_prescription_cannot_be_abandoned(rx_client, rx_walk):
    summary = rx_walk(rx_client, start(rx_client))
    rx_id = summary["prescription_id"]
    rx_client.post(f"/api/rx/{rx_id}/confirm", json={"expected_version": summary["version"]})
    assert rx_client.post(f"/api/rx/{rx_id}/abandon").status_code == 409


def test_a_second_sample_abandons_the_first_and_deletes_its_copy(rx_client, rx_env):
    first = start(rx_client)["prescription_id"]
    second = start(rx_client)["prescription_id"]
    assert first != second
    assert statuses(rx_env) == {first: "abandoned", second: "confirming"}
    assert uploads(rx_env) == [f"{second}.jpg"]
    assert rx_client.get("/api/rx/active").json()["prescription_id"] == second


def test_a_restart_resumes_and_the_janitor_removes_an_orphan(rx_env, rx_walk):
    orphan_name = "f" * 32 + ".jpg"
    with TestClient(create_app(rx_env)) as first:
        first.app.state.clock.jump_to(RX_NOW)
        assert first.put("/api/patient", json=PROFILE).status_code == 200
        turn = start(first)
        rx_id = turn["prescription_id"]
        answered = first.post(
            f"/api/rx/{rx_id}/answer",
            json={
                "type": "choice",
                "value": turn["awaiting"]["options"][0]["id"],
                "medicine_id": turn["awaiting"]["medicine_id"],
                "expected_version": turn["version"],
            },
        ).json()
    (rx_env.nadi_runtime_dir / "uploads" / orphan_name).write_bytes(b"orphan")  # left behind by a crash

    with TestClient(create_app(rx_env)) as second:
        assert uploads(rx_env) == [f"{rx_id}.jpg"]  # the orphan is gone, the open prescription's copy is kept
        resumed = second.get("/api/rx/active")
        assert resumed.status_code == 200
        body = resumed.json()
        assert body["prescription_id"] == rx_id
        assert body["version"] == answered["version"]
        assert body["awaiting"] == answered["awaiting"]
        assert body["view"]["photo_url"] == f"/api/rx/{rx_id}/photo"
        assert second.get(body["view"]["photo_url"]).status_code == 200
        # And the walk carries on from where it stopped.
        summary = rx_walk(second, body)
        assert second.post(f"/api/rx/{rx_id}/confirm", json={"expected_version": summary["version"]}).status_code == 200
    assert uploads(rx_env) == []


def test_ids_are_checked_before_any_filesystem_access(rx_client, rx_env):
    for bad in ("..", "abc", "A" * 32, "g" * 32, "a" * 31, "a" * 33):
        assert rx_client.get(f"/api/rx/{bad}/photo").status_code == 404
        assert rx_client.get(f"/api/rx/{bad}").status_code == 404
        assert rx_client.post(f"/api/rx/{bad}/abandon").status_code == 404
        assert rx_client.post(f"/api/rx/{bad}/confirm", json={"expected_version": 0}).status_code == 404
        assert rx_client.post(f"/api/rx/{bad}/medicines/m1/reopen", json={"expected_version": 0}).status_code == 404
    well_formed_unknown = "a" * 32
    assert rx_client.get(f"/api/rx/{well_formed_unknown}/photo").status_code == 404
    assert rx_client.get(f"/api/rx/{well_formed_unknown}").status_code == 404
    assert uploads(rx_env) == []


def test_a_stale_confirming_prescription_is_abandoned_with_its_photo_at_startup(rx_env):
    with TestClient(create_app(rx_env)) as first:
        first.app.state.clock.jump_to(RX_NOW)
        first.put("/api/patient", json=PROFILE)
        rx_id = start(first)["prescription_id"]
        first.app.state.clock.jump_to(datetime(2026, 11, 30, 15, 0, tzinfo=IST))  # two days on
    with TestClient(create_app(rx_env)) as second:
        assert statuses(rx_env)[rx_id] == "abandoned"
        assert uploads(rx_env) == []
        assert second.get("/api/rx/active").status_code == 204
