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


# -- IN-04: a failed start of the next prescription never costs the caregiver the one in progress -----------------


def test_a_failed_create_keeps_the_earlier_session_and_its_photo(rx_client, rx_env, monkeypatch):
    import pytest

    from app.api import rx as rx_api

    first = start(rx_client)
    first_id = first["prescription_id"]

    def boom(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(rx_api.store, "create_prescription", boom)
    with pytest.raises(RuntimeError):
        rx_client.post("/api/rx/sample/printed")
    monkeypatch.undo()
    assert statuses(rx_env) == {first_id: "confirming"}
    assert uploads(rx_env) == [f"{first_id}.jpg"]
    resumed = rx_client.get("/api/rx/active").json()
    assert resumed["prescription_id"] == first_id and resumed["awaiting"] == first["awaiting"]


def test_a_failed_photo_copy_drops_the_new_prescription_and_keeps_the_earlier_one(rx_client, rx_env, monkeypatch):
    import pytest

    from app.api import rx as rx_api

    first_id = start(rx_client)["prescription_id"]

    def boom(*_args, **_kwargs):
        raise OSError("no space left")

    monkeypatch.setattr(rx_api.shutil, "copyfile", boom)
    with pytest.raises(OSError):
        rx_client.post("/api/rx/sample/printed")
    monkeypatch.undo()
    states = statuses(rx_env)
    assert states.pop(first_id) == "confirming"
    assert list(states.values()) == ["abandoned"]  # the half-made new one is not left open
    assert uploads(rx_env) == [f"{first_id}.jpg"]
    assert rx_client.get("/api/rx/active").json()["prescription_id"] == first_id


def test_the_new_prescription_exists_before_the_earlier_one_is_abandoned(rx_client, rx_env, monkeypatch):
    from app.api import rx as rx_api

    first_id = start(rx_client)["prescription_id"]
    seen = {}
    real = rx_api._abandon_open

    def spy(conn, request, patient_id, now_iso, *, keep):
        seen["open_before"] = sorted(r["id"] for r in conn.execute("SELECT id FROM prescriptions WHERE status = 'confirming'"))
        seen["keep"] = keep
        return real(conn, request, patient_id, now_iso, keep=keep)

    monkeypatch.setattr(rx_api, "_abandon_open", spy)
    second_id = start(rx_client)["prescription_id"]
    assert seen["keep"] == second_id and set(seen["open_before"]) == {first_id, second_id}
    assert statuses(rx_env) == {first_id: "abandoned", second_id: "confirming"}


# -- WR-04: a running app deletes forgotten photo copies on a schedule, not only at startup ---------------------------


def test_the_running_app_sweeps_a_forgotten_photo_every_fifteen_minutes(rx_env):
    import asyncio

    from app.main import SWEEP_EVERY, maybe_sweep

    with TestClient(create_app(rx_env)) as client:
        app = client.app
        app.state.clock.jump_to(RX_NOW)
        assert client.put("/api/patient", json=PROFILE).status_code == 200
        rx_id = start(client)["prescription_id"]
        assert uploads(rx_env) == [f"{rx_id}.jpg"]
        app.state.rx_swept_at = RX_NOW
        app.state.clock.jump_to(datetime(2026, 11, 29, 16, 0, tzinfo=IST))  # a day and an hour on, the tab long closed
        assert asyncio.run(maybe_sweep(app, rx_env)) is True
        assert statuses(rx_env)[rx_id] == "abandoned" and uploads(rx_env) == []
        assert asyncio.run(maybe_sweep(app, rx_env)) is False  # not again within the interval
        assert SWEEP_EVERY.total_seconds() == 15 * 60
        app.state.rx_swept_at = app.state.clock.now() - SWEEP_EVERY
        assert asyncio.run(maybe_sweep(app, rx_env)) is True


def test_the_five_second_heartbeat_carries_the_sweep_and_stays_the_only_job(rx_env, monkeypatch):
    import asyncio

    import app.main as main_module

    calls = []

    async def spy(app, settings):
        calls.append(settings)
        return True

    monkeypatch.setattr(main_module, "maybe_sweep", spy)
    with TestClient(create_app(rx_env)) as client:
        scheduler = main_module.build_scheduler(client.app, rx_env)
        (job,) = scheduler.get_jobs()
        assert job.id == "tick"
        asyncio.run(job.func())
    assert calls == [rx_env]


def test_start_over_also_sweeps_an_orphan_copy(rx_client, rx_env):
    turn = start(rx_client)
    orphan = rx_env.nadi_runtime_dir / "uploads" / ("c" * 32 + ".jpg")
    orphan.write_bytes(b"left behind")
    assert rx_client.post(f"/api/rx/{turn['prescription_id']}/abandon").status_code == 200
    assert uploads(rx_env) == []
