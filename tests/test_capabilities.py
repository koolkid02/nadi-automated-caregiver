import pytest
from fastapi.testclient import TestClient

import app.config as config
from app.config import CAPABILITIES, Settings, app_title, overall_status, pill_label, resolve_capabilities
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


def test_key_makes_only_the_wired_capabilities_live(tmp_path):
    # WR-03: no route calls vision yet, so a key must not claim it; the LLM is wired (plan 02-10, correction fallback).
    caps = resolve_capabilities(_settings(tmp_path, "sk-test-123"))
    assert {n: c.mode for n, c in caps.items()} == {"vision": "demo", "stt": "live", "tts": "live", "llm": "live"}
    assert "not used yet" in caps["vision"].detail
    assert caps["llm"].detail == "Sarvam-105B (correction fallback; personal details removed first)"
    assert overall_status(caps) == "mixed"
    assert app_title(caps) == "Nadi — partly live"
    assert pill_label(caps) == "Partly live"


def test_pill_and_title_say_live_only_when_every_capability_is_live(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WIRED", {name: True for name in CAPABILITIES})
    caps = resolve_capabilities(_settings(tmp_path, "sk-test-123"))
    assert all(c.mode == "live" for c in caps.values())
    assert (overall_status(caps), pill_label(caps), app_title(caps)) == ("live", "Live", "Nadi")


def test_no_key_is_demo_overall(tmp_path):
    caps = resolve_capabilities(_settings(tmp_path, ""))
    assert (overall_status(caps), pill_label(caps)) == ("demo", "Demo mode")


def test_capabilities_endpoint_demo(client):
    data = client.get("/api/capabilities").json()
    assert data["title"] == "Nadi — demo mode"
    assert data["demo"] is True
    assert (data["status"], data["pill"]) == ("demo", "Demo mode")
    assert {c["mode"] for c in data["capabilities"].values()} == {"demo"}


def test_capabilities_endpoint_never_leaks_key(tmp_path):
    key = "sk-test-123"
    with TestClient(create_app(_settings(tmp_path, key))) as c:
        res = c.get("/api/capabilities")
    assert res.status_code == 200
    assert key not in res.text
    body = res.json()
    assert body["title"] == "Nadi — partly live"
    assert (body["status"], body["pill"], body["demo"]) == ("mixed", "Partly live", True)


def test_health_ok(client):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_index_page_has_badge(client):
    res = client.get("/")
    assert res.status_code == 200
    assert 'id="mode-badge"' in res.text
