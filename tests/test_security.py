"""Host and Origin guard (review WR-01)."""

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.security import parse_allowed_hosts


def _client(tmp_path, allowed_hosts: str = "", base_url: str = "http://localhost"):
    settings = Settings(
        nadi_runtime_dir=tmp_path / "runtime",
        sarvam_api_key="",
        nadi_scheduler_enabled=False,
        allowed_hosts=allowed_hosts,
    )
    return TestClient(create_app(settings), base_url=base_url)


@pytest.mark.parametrize("host", ["localhost", "localhost:8000", "127.0.0.1:8765", "[::1]:8000"])
def test_local_hosts_are_allowed(tmp_path, host):
    with _client(tmp_path) as c:
        assert c.get("/health", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8000", "localhost.evil.example", "rebind.test:8000"])
def test_foreign_host_is_refused_before_any_route(tmp_path, host):
    with _client(tmp_path) as c:
        res = c.get("/api/patient", headers={"Host": host})
        assert res.status_code == 400
        assert "patient" not in res.text


def test_extra_hosts_from_settings_and_wildcards(tmp_path):
    with _client(tmp_path, allowed_hosts="demo.example.com, *.trycloudflare.com") as c:
        assert c.get("/health", headers={"Host": "demo.example.com"}).status_code == 200
        assert c.get("/health", headers={"Host": "quiet-fox.trycloudflare.com"}).status_code == 200
        assert c.get("/health", headers={"Host": "trycloudflare.com.evil.example"}).status_code == 400
        assert c.get("/health", headers={"Host": "other.example.com"}).status_code == 400


def test_cross_origin_post_is_refused_and_has_no_effect(tmp_path):
    with _client(tmp_path) as c:
        before = c.get("/api/clock").json()["offset_seconds"]
        res = c.post("/api/demo/time-travel", headers={"Origin": "https://evil.example"})
        assert res.status_code == 403
        assert c.get("/api/clock").json()["offset_seconds"] == before


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE"])
def test_cross_origin_write_methods_are_refused(tmp_path, method):
    with _client(tmp_path) as c:
        res = c.request(method, "/api/demo/reset", headers={"Origin": "null"})
        assert res.status_code == 403


def test_same_origin_and_originless_writes_pass(tmp_path):
    with _client(tmp_path) as c:
        assert c.post("/api/demo/reset").status_code == 200  # no Origin: curl, scripts
        same = c.post("/api/demo/reset", headers={"Origin": "http://localhost"})
        assert same.status_code == 200
        with_port = c.post(
            "/api/demo/reset", headers={"Host": "localhost:8000", "Origin": "http://localhost:8000"}
        )
        assert with_port.status_code == 200


def test_cross_origin_get_is_not_blocked_by_the_origin_rule(tmp_path):
    # Reads are protected by the Host check and by the browser's CORS rules, not by Origin.
    with _client(tmp_path) as c:
        assert c.get("/api/clock", headers={"Origin": "https://evil.example"}).status_code == 200


def test_parse_allowed_hosts():
    exact, suffixes = parse_allowed_hosts(" A.example.com ,,*.Tunnel.dev")
    assert "a.example.com" in exact and "localhost" in exact and "127.0.0.1" in exact
    assert suffixes == (".tunnel.dev",)
