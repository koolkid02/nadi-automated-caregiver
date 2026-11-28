import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture(autouse=True)
def _scrub_sarvam_key(monkeypatch):
    # Tests run in demo mode regardless of the developer's environment.
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)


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
