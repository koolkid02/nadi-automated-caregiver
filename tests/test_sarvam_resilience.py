"""Malformed Sarvam bodies and Document AI fallback rules (review WR-05, WR-06).

httpx.MockTransport plays Sarvam; no live calls.
"""

import asyncio
import dataclasses
import sqlite3

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.providers.sarvam.adapters import SarvamSTTProvider
from app.providers.sarvam.client import SarvamClient, SarvamError
from app.providers.sarvam.docai import run_extract
from app.providers.sarvam.stt import SarvamSTT

HTML_200 = httpx.Response(200, headers={"content-type": "text/html"}, text="<html>gateway</html>")


async def _no_sleep(_seconds: float) -> None:
    return None


def _client(handler):
    return SarvamClient("sk-test", transport=httpx.MockTransport(handler), sleep=_no_sleep)


def _extract(handler, **kwargs):
    async def go():
        async with _client(handler) as client:
            return await run_extract(client, image_bytes=b"jpegbytes", file_name="printed.jpg", sleep=_no_sleep, **kwargs)

    return asyncio.run(go())


# ---- WR-05 -----------------------------------------------------------------------


def test_stt_with_an_html_200_raises_sarvam_error_not_value_error():
    async def go():
        async with _client(lambda request: HTML_200) as client:
            await SarvamSTT(client).transcribe(b"x", file_name="rec.webm", content_type="audio/webm", language_code="en-IN")

    with pytest.raises(SarvamError) as info:
        asyncio.run(go())
    assert info.value.code == "bad_response" and info.value.status == 200


def test_stt_with_an_empty_200_raises_sarvam_error():
    async def go():
        async with _client(lambda request: httpx.Response(200, content=b"")) as client:
            await SarvamSTT(client).transcribe(b"x", file_name="rec.webm", content_type="audio/webm", language_code="en-IN")

    with pytest.raises(SarvamError):
        asyncio.run(go())


def test_extract_submit_with_a_malformed_body_is_an_error_outcome():
    outcome = _extract(lambda request: HTML_200)
    assert outcome.status == "error"
    assert outcome.error["code"] == "bad_response"


def test_extract_status_poll_with_a_malformed_body_is_an_error_outcome():
    def handler(request):
        if request.method == "POST":
            return httpx.Response(200, json={"job_id": "j1"})
        return HTML_200

    outcome = _extract(handler)
    assert outcome.status == "error" and outcome.error["code"] == "bad_response"


def test_extract_results_with_a_malformed_body_is_an_error_outcome():
    def handler(request):
        if request.method == "POST":
            return httpx.Response(200, json={"job_id": "j1"})
        if request.url.path.endswith("/status"):
            return httpx.Response(200, json={"status": "completed"})
        return HTML_200

    outcome = _extract(handler)
    assert outcome.status == "error" and outcome.error["code"] == "bad_response"


def _voice_client(tmp_path, handler):
    settings = Settings(nadi_runtime_dir=tmp_path / "runtime", sarvam_api_key="", nadi_scheduler_enabled=False)
    client = TestClient(create_app(settings))
    live = settings.model_copy(update={"sarvam_api_key": "sk-test"})
    stt = SarvamSTTProvider(live, transport=httpx.MockTransport(handler))
    return client, settings, stt


def test_voice_reply_with_a_malformed_stt_body_still_ends_the_call_without_a_500(tmp_path):
    client, settings, stt = _voice_client(tmp_path, lambda request: HTML_200)
    with client:
        client.app.state.providers = dataclasses.replace(client.app.state.providers, stt=stt)
        assert client.put(
            "/api/patient",
            json={
                "name": "Kamla Devi", "phone": "9876543210", "language": "en",
                "caregiver_name": "Asha Rao", "caregiver_phone": "9123456780",
                "consent_calls": True, "consent_caregiver_view": False,
            },
        ).status_code == 200
        call_id = client.post("/api/demo/time-travel").json()["call_id"]
        client.post(f"/api/calls/{call_id}/answer")
        res = client.post(
            f"/api/calls/{call_id}/reply-voice",
            files={"audio": ("rec.webm", b"x" * 400, "audio/webm")},
            data={"duration_ms": "1500"},
        )
        assert res.status_code == 200
        assert res.json()["received"]["text"] is None
        conn = sqlite3.connect(settings.db_path)
        try:
            state = conn.execute("SELECT state, outcome FROM calls WHERE id = ?", (call_id,)).fetchone()
        finally:
            conn.close()
        assert state == ("ended", "replied")
