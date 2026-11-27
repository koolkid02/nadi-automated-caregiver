"""The /probe page API: browser-recorded audio to Saaras, per-browser GO/FALLBACK report.

httpx.MockTransport plays Saaras (injected through app.state.stt_transport); no live
calls, no real key. Every file lands in tmp_path.
"""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.providers.sarvam.client import SarvamClient
from app.providers.sarvam.stt import STT_PATH, SarvamSTT

KEY = "test-key-123"
CHROME_DESKTOP = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
ANDROID_CHROME = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36"
IPHONE_SAFARI = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1"
FIREFOX = "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0"


def make_settings(tmp_path, *, probe=True, key=KEY):
    return Settings(
        nadi_runtime_dir=tmp_path / "runtime",
        sarvam_api_key=key,
        nadi_scheduler_enabled=False,
        nadi_enable_probe=probe,
    )


class MockSaaras:
    def __init__(self, *, status=200, transcript="Dolo 650 sahi hai"):
        self.requests: list[httpx.Request] = []
        self.status = status
        self.transcript = transcript

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status >= 400:
            return httpx.Response(self.status, json={"error": {"message": "bad audio", "code": "bad_audio"}})
        return httpx.Response(
            200, json={"request_id": "req-1", "transcript": self.transcript, "language_code": "hi-IN"}
        )


def make_client(tmp_path, *, probe=True, key=KEY, mock=None):
    app = create_app(make_settings(tmp_path, probe=probe, key=key))
    if mock is not None:
        app.state.stt_transport = httpx.MockTransport(mock.handler)
    return TestClient(app)


def post_audio(client, *, audio=b"webm-bytes", mime="audio/webm;codecs=opus", name="rec.webm", lang="hi", ua=CHROME_DESKTOP, duration="4200"):
    return client.post(
        "/api/probe/stt",
        files={"audio": (name, audio, mime)},
        data={"lang": lang, "duration_ms": duration},
        headers={"user-agent": ua},
    )


# -- gating ------------------------------------------------------------------


def test_probe_off_returns_403_with_the_start_hint(tmp_path):
    mock = MockSaaras()
    with make_client(tmp_path, probe=False, mock=mock) as client:
        response = post_audio(client)
    assert response.status_code == 403
    assert response.json()["detail"] == "Probe is off. Start with NADI_ENABLE_PROBE=true."
    assert mock.requests == []


def test_probe_off_never_logs_or_calls_saaras(tmp_path):
    mock = MockSaaras()
    with make_client(tmp_path, probe=False, mock=mock) as client:
        post_audio(client)
        assert client.get("/api/probe/stt/results").status_code == 403
        assert client.get("/api/probe/stt/report.md").status_code == 403
    assert mock.requests == []
    assert not (tmp_path / "runtime" / "probes" / "stt.jsonl").exists()


def test_probe_page_is_served_even_when_the_probe_is_off(tmp_path):
    with make_client(tmp_path, probe=False) as client:
        response = client.get("/probe")
    assert response.status_code == 200
    assert "Speech-to-text probe" in response.text


def test_upload_over_2_mb_returns_413_and_never_reaches_saaras(tmp_path):
    mock = MockSaaras()
    with make_client(tmp_path, mock=mock) as client:
        response = post_audio(client, audio=b"x" * (2 * 1024 * 1024 + 1))
        huge = post_audio(client, audio=b"x" * (3 * 1024 * 1024))
    assert response.status_code == 413
    assert huge.status_code == 413
    assert mock.requests == []


def test_upload_of_exactly_2_mb_is_accepted(tmp_path):
    with make_client(tmp_path, key="") as client:
        assert post_audio(client, audio=b"x" * (2 * 1024 * 1024)).status_code == 200


def test_more_than_60_probe_calls_in_one_process_returns_429(tmp_path):
    with make_client(tmp_path, key="") as client:
        codes = [post_audio(client).status_code for _ in range(61)]
    assert codes[:60] == [200] * 60
    assert codes[60] == 429


def test_unsupported_audio_type_returns_415(tmp_path):
    with make_client(tmp_path, key="") as client:
        response = post_audio(client, mime="application/pdf", name="x.pdf")
    assert response.status_code == 415


# -- the Saaras call ----------------------------------------------------------


def test_no_key_returns_format_info_and_makes_no_request(tmp_path):
    mock = MockSaaras()
    with make_client(tmp_path, key="", mock=mock) as client:
        response = post_audio(client, audio=b"x" * 2048)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "no_key"
    assert body["mime"] == "audio/webm"
    assert body["ext"] == "webm"
    assert body["bytes"] == 2048
    assert body["duration_ms"] == 4200
    assert body["browser"] == "Chrome desktop"
    assert mock.requests == []


def test_key_present_sends_codemix_saaras_v4_with_the_language_and_file_name(tmp_path):
    mock = MockSaaras()
    with make_client(tmp_path, mock=mock) as client:
        response = post_audio(client)
    body = response.json()
    assert body["status"] == "ok"
    assert body["transcript"] == "Dolo 650 sahi hai"
    assert isinstance(body["latency_ms"], int)

    assert len(mock.requests) == 1
    request = mock.requests[0]
    assert request.url.path == STT_PATH
    assert request.headers["api-subscription-key"] == KEY
    raw = request.content
    assert b'name="model"\r\n\r\nsaaras:v4' in raw
    assert b'name="mode"\r\n\r\ncodemix' in raw
    assert b'name="language_code"\r\n\r\nhi-IN' in raw
    assert b'filename="rec.webm"' in raw
    assert b"Content-Type: audio/webm\r\n" in raw
    assert b"codecs" not in raw


def test_english_language_is_sent_as_en_in(tmp_path):
    mock = MockSaaras()
    with make_client(tmp_path, mock=mock) as client:
        post_audio(client, lang="en")
    assert b'name="language_code"\r\n\r\nen-IN' in mock.requests[0].content


def test_saaras_400_is_reported_with_status_and_message_and_still_logged(tmp_path):
    mock = MockSaaras(status=400)
    with make_client(tmp_path, mock=mock) as client:
        response = post_audio(client)
        results = client.get("/api/probe/stt/results").json()
    body = response.json()
    assert response.status_code == 200
    assert body["status"] == "error"
    assert body["http_status"] == 400
    assert "bad audio" in body["error"]
    assert len(results) == 1 and results[0]["status"] == "error"


def test_ext_follows_the_mime_type(tmp_path):
    with make_client(tmp_path, key="") as client:
        ogg = post_audio(client, mime="audio/ogg;codecs=opus", name="rec.ogg").json()
        mp4 = post_audio(client, mime="audio/mp4", name="rec.m4a", ua=IPHONE_SAFARI).json()
    assert (ogg["mime"], ogg["ext"]) == ("audio/ogg", "ogg")
    assert (mp4["mime"], mp4["ext"]) == ("audio/mp4", "m4a")


@pytest.mark.parametrize(
    "ua, expected",
    [
        (CHROME_DESKTOP, "Chrome desktop"),
        (ANDROID_CHROME, "Android Chrome"),
        (IPHONE_SAFARI, "iPhone Safari"),
        (FIREFOX, "Other"),
        ("", "Other"),
    ],
)
def test_user_agents_map_to_browser_families(tmp_path, ua, expected):
    with make_client(tmp_path, key="") as client:
        assert post_audio(client, ua=ua).json()["browser"] == expected


def test_log_line_holds_metadata_and_never_audio_bytes_or_the_key(tmp_path):
    mock = MockSaaras()
    secret_audio = b"SECRET-AUDIO-PAYLOAD"
    with make_client(tmp_path, mock=mock) as client:
        post_audio(client, audio=secret_audio)
    log = (tmp_path / "runtime" / "probes" / "stt.jsonl").read_bytes()
    assert secret_audio not in log and KEY.encode() not in log
    line = json.loads(log.decode().splitlines()[0])
    assert line["browser"] == "Chrome desktop" and line["bytes"] == len(secret_audio)


# -- the report ---------------------------------------------------------------


def test_report_marks_go_for_a_browser_with_a_transcript_and_fallback_for_one_without(tmp_path):
    ok = MockSaaras()
    with make_client(tmp_path, mock=ok) as client:
        post_audio(client, ua=CHROME_DESKTOP)
        # iPhone Safari: Saaras rejects it.
        client.app.state.stt_transport = httpx.MockTransport(MockSaaras(status=400).handler)
        post_audio(client, mime="audio/mp4", name="rec.m4a", ua=IPHONE_SAFARI)
        report = client.get("/api/probe/stt/report.md")
    assert report.status_code == 200
    text = report.text
    assert "| Browser |" in text
    assert "Chrome desktop: GO" in text
    assert "iPhone Safari: FALLBACK" in text and "client-side 16 kHz WAV encoding" in text
    assert "Android Chrome" in text and "Other" in text  # every family is named, tried or not


def test_report_needs_a_non_empty_transcript_to_say_go(tmp_path):
    mock = MockSaaras(transcript="")
    with make_client(tmp_path, mock=mock) as client:
        post_audio(client, ua=ANDROID_CHROME)
        text = client.get("/api/probe/stt/report.md").text
    assert "Android Chrome: FALLBACK" in text


def test_report_go_when_any_try_succeeded(tmp_path):
    with make_client(tmp_path) as client:
        client.app.state.stt_transport = httpx.MockTransport(MockSaaras(status=400).handler)
        post_audio(client, ua=CHROME_DESKTOP)
        client.app.state.stt_transport = httpx.MockTransport(MockSaaras().handler)
        post_audio(client, ua=CHROME_DESKTOP)
        text = client.get("/api/probe/stt/report.md").text
    assert "Chrome desktop: GO" in text


def test_results_are_empty_before_any_try(tmp_path):
    with make_client(tmp_path) as client:
        assert client.get("/api/probe/stt/results").json() == []


# -- SarvamSTT ----------------------------------------------------------------


def _stt_call(handler, **kwargs):
    async def go():
        async with SarvamClient(KEY, transport=httpx.MockTransport(handler)) as client:
            return await SarvamSTT(client).transcribe(
                b"audio", file_name="rec.webm", content_type="audio/webm;codecs=opus", language_code="en-IN", **kwargs
            )

    return asyncio.run(go())


def test_keyterms_are_sent_as_one_json_array_field():
    seen = []

    def handler(request):
        seen.append(request.content)
        return httpx.Response(200, json={"request_id": "r", "transcript": "ok", "language_code": "en-IN"})

    result = _stt_call(handler, keyterms=["Dolo 650", "Combiflam"])
    assert result.text == "ok" and result.request_id == "r" and result.language_code == "en-IN"
    assert b'name="keyterms"\r\n\r\n["Dolo 650", "Combiflam"]' in seen[0]


def test_more_than_50_keyterms_is_refused_before_any_request():
    def handler(request):
        raise AssertionError("no request expected")

    with pytest.raises(ValueError):
        _stt_call(handler, keyterms=[f"brand{i}" for i in range(51)])


def test_a_keyterm_over_64_characters_is_refused():
    def handler(request):
        raise AssertionError("no request expected")

    with pytest.raises(ValueError):
        _stt_call(handler, keyterms=["a" * 65])
