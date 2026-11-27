import pytest
from fastapi.testclient import TestClient

from app.config import CAPABILITIES, Settings, app_title, resolve_capabilities
from app.main import create_app


def _settings(tmp_path, key):
    return Settings(
        nadi_runtime_dir=tmp_path / "runtime",
        sarvam_api_key=key,
        nadi_scheduler_enabled=False,
    )


@pytest.mark.parametrize("key", ["", "   ", "changeme", "Your-Key-Here"])
def test_missing_or_placeholder_key_is_all_demo(tmp_path, key):
    caps = resolve_capabilities(_settings(tmp_path, key))
    assert set(caps) == set(CAPABILITIES)
    assert all(c.mode == "demo" for c in caps.values())
    assert app_title(caps) == "Nadi — demo mode"


def test_real_looking_key_is_all_live(tmp_path):
    caps = resolve_capabilities(_settings(tmp_path, "sk-test-123"))
    assert all(c.mode == "live" for c in caps.values())
    assert app_title(caps) == "Nadi"


def test_capabilities_endpoint_demo(client):
    data = client.get("/api/capabilities").json()
    assert data["title"] == "Nadi — demo mode"
    assert data["demo"] is True
    assert {c["mode"] for c in data["capabilities"].values()} == {"demo"}


def test_capabilities_endpoint_never_leaks_key(tmp_path):
    key = "sk-test-123"
    with TestClient(create_app(_settings(tmp_path, key))) as c:
        res = c.get("/api/capabilities")
    assert res.status_code == 200
    assert key not in res.text
    assert res.json()["title"] == "Nadi"


def test_health_ok(client):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_index_page_has_badge(client):
    res = client.get("/")
    assert res.status_code == 200
    assert 'id="mode-badge"' in res.text
