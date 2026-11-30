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


def test_with_a_key_all_four_capabilities_are_live(tmp_path):
    # Plan 02-12 wired vision (upload, D-18 retry, D-11 demo message), so with a key every capability is live.
    caps = resolve_capabilities(_settings(tmp_path, "sk-test-123"))
    assert {n: c.mode for n, c in caps.items()} == {"vision": "live", "stt": "live", "tts": "live", "llm": "live"}
    assert caps["vision"].detail == "Sarvam Document AI (the photo itself is sent as it is, not scrubbed)"
    assert caps["llm"].detail == "Sarvam-105B (correction fallback; personal details removed from the text it receives)"
    assert overall_status(caps) == "live"
    assert app_title(caps) == "Nadi"
    assert pill_label(caps) == "Live"


def test_every_capability_has_a_live_path_in_this_build():
    assert config.WIRED == {name: True for name in CAPABILITIES}


def test_without_a_key_vision_is_demo_even_though_it_is_wired(tmp_path):
    caps = resolve_capabilities(_settings(tmp_path, ""))
    assert config.WIRED["vision"] is True
    assert caps["vision"].mode == "demo"


def test_an_unwired_capability_would_still_report_demo_with_a_key(tmp_path, monkeypatch):
    # The honesty rule outlives the flip: a key alone never claims a path the build lacks.
    monkeypatch.setattr(config, "WIRED", {**config.WIRED, "vision": False})
    caps = resolve_capabilities(_settings(tmp_path, "sk-test-123"))
    assert caps["vision"].mode == "demo" and "not used yet" in caps["vision"].detail
    assert (overall_status(caps), pill_label(caps), app_title(caps)) == ("mixed", "Partly live", "Nadi — partly live")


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
    assert body["title"] == "Nadi"
    assert (body["status"], body["pill"], body["demo"]) == ("live", "Live", False)
    assert {c["mode"] for c in body["capabilities"].values()} == {"live"}


def test_the_sample_list_no_longer_promises_a_future_upload(tmp_path):
    from app.api.samples import NOTE_LIVE

    assert "comes with the setup flow" not in NOTE_LIVE
    assert NOTE_LIVE == "Live mode: upload your own prescription photo above, or pick a sample (samples use their stored fixtures)"
    with TestClient(create_app(_settings(tmp_path, "sk-test-123"))) as c:
        assert c.get("/api/samples").json()["note"] == NOTE_LIVE


def test_health_ok(client):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_index_page_has_badge(client):
    res = client.get("/caregiver")
    assert res.status_code == 200
    assert 'id="mode-badge"' in res.text
