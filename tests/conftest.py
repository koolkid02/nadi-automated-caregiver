import io
import shutil
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.clock import IST
from app.config import Settings
from app.main import create_app

RX_PROFILE = {
    "name": "Test Patient",
    "phone": "9876543210",
    "language": "en",
    "caregiver_name": "Care Giver",
    "caregiver_phone": "9123456780",
}
RX_NOW = datetime(2026, 11, 28, 15, 0, tzinfo=IST)


@pytest.fixture(autouse=True)
def _scrub_sarvam_key(monkeypatch):
    # Tests run in demo mode regardless of the developer's environment.
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)


def pytest_configure(config):
    config.addinivalue_line("markers", "checkins: the proactive dose-call check-ins are on (they are off in every other test)")


@pytest.fixture(autouse=True)
def _no_checkins(request, monkeypatch):
    # The check-in questions keep a dose call open after "taken"; the older dose-call tests pin the call ending there.
    from app.calls import checkins

    monkeypatch.setattr(checkins, "ENABLED", request.node.get_closest_marker("checkins") is not None)


@pytest.fixture(autouse=True)
def _no_demo_seed(monkeypatch):
    # Most tests expect an empty install; the demo seed has its own tests (tests/test_demo_seed.py).
    monkeypatch.setenv("NADI_SEED_DEMO", "0")


@pytest.fixture(autouse=True)
def _allow_testserver_host(monkeypatch):
    # TestClient sends Host: testserver; the Host guard (WR-01) refuses it unless listed.
    monkeypatch.setenv("ALLOWED_HOSTS", "testserver")


@pytest.fixture
def settings(tmp_path):
    return Settings(
        nadi_runtime_dir=tmp_path / "runtime",
        sarvam_api_key="",
        nadi_scheduler_enabled=False,
    )


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c


@pytest.fixture
def rx_env(tmp_path):
    """Settings over a copy of the real data dir plus a small JPEG at samples/printed.jpg (plans 02-05 onward)."""
    data = tmp_path / "data"
    shutil.copytree(Path("data"), data, ignore=shutil.ignore_patterns("runtime"))
    buffer = io.BytesIO()
    Image.new("RGB", (40, 60), (200, 180, 150)).save(buffer, "JPEG")
    (data / "samples" / "printed.jpg").write_bytes(buffer.getvalue())
    return Settings(
        nadi_data_dir=data,
        nadi_runtime_dir=tmp_path / "runtime",
        sarvam_api_key="",
        nadi_scheduler_enabled=False,
    )


@pytest.fixture
def rx_open(rx_env):
    """Open a client on rx_env with the app clock at Sat 28 Nov 2026 15:00 IST and a saved profile; closed at teardown."""
    with ExitStack() as stack:

        def open_client(language="en"):
            client = stack.enter_context(TestClient(create_app(rx_env)))
            client.app.state.clock.jump_to(RX_NOW)
            assert client.put("/api/patient", json={**RX_PROFILE, "language": language}).status_code == 200
            return client

        yield open_client


@pytest.fixture
def rx_client(rx_open):
    return rx_open()


def _walk_choice(turn):
    """The option the walk taps: Correct at a read-back (Keep at the unsupported question), the value as read at a
    field (else the first option), the first option at a duration, Keep at an unmatched name."""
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


@pytest.fixture
def rx_walk():
    """walk(client, turn) answers every question by tap until the summary and returns the last turn."""

    def walk(client, turn, limit=40):
        for _ in range(limit):
            if turn["status"] == "summary":
                return turn
            aw = turn["awaiting"]
            res = client.post(
                f"/api/rx/{turn['prescription_id']}/answer",
                json={
                    "type": "choice",
                    "value": _walk_choice(turn),
                    "medicine_id": aw["medicine_id"],
                    "expected_version": turn["version"],
                },
            )
            assert res.status_code == 200, res.text
            turn = res.json()
        raise AssertionError("never reached the summary")

    return walk
