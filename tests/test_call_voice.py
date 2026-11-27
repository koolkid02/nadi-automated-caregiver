"""Answer plays committed or live Bulbul audio; the patient replies by holding the mic (D-06, D-08).

httpx.MockTransport plays Sarvam. Voice replies never store audio or a transcript (T-01-25).
"""

import asyncio
import dataclasses
import base64
import shutil
import sqlite3
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.providers.base import ProviderUnavailable
from app.providers.sarvam.adapters import SarvamSTTProvider, SarvamTTSProvider, SarvamVisionProvider
from app.providers.sarvam.stt import STT_PATH
from app.providers.sarvam.tts import TTS_PATH
from app.refdata.loader import get_reference_data
from app.voice import load_voice_config, speech_key

PAYLOAD = b"RIFF-distinct-audio-bytes-" * 40
FILES = {"audio": ("rec.webm", PAYLOAD, "audio/webm;codecs=opus")}
FORM = {"duration_ms": "1500"}


@pytest.fixture
def data_dir(tmp_path):
    target = tmp_path / "data"
    shutil.copytree(Path("data"), target, ignore=shutil.ignore_patterns("runtime", "audio"))
    return target


@pytest.fixture
def settings(tmp_path, data_dir):
    return Settings(
        nadi_data_dir=data_dir,
        nadi_runtime_dir=tmp_path / "runtime",
        sarvam_api_key="",
        nadi_scheduler_enabled=False,
    )


def commit_audio(data_dir, lang, phrase_id="test_call", body=b"ID3fake"):
    ref = get_reference_data(data_dir)
    key = speech_key(load_voice_config(data_dir), lang, ref.phrases[lang][phrase_id])
    path = data_dir / "audio" / f"{key}.mp3"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(body)
    return key


def profile(**over):
    return {
        "name": "Kamla Devi",
        "phone": "9876543210",
        "language": "en",
        "caregiver_name": "Asha Rao",
        "caregiver_phone": "9123456780",
        "consent_calls": True,
        "consent_caregiver_view": False,
        **over,
    }


def ring(client, **over):
    assert client.put("/api/patient", json=profile(**over)).status_code == 200
    res = client.post("/api/demo/time-travel").json()
    assert res["rang"] is True
    return res["call_id"]


def db_rows(settings, sql):
    conn = sqlite3.connect(settings.db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def with_stt(client, settings, handler):
    """Swap in a Saaras adapter that talks to a mock transport."""
    live = settings.model_copy(update={"sarvam_api_key": "sk-test"})
    stt = SarvamSTTProvider(live, transport=httpx.MockTransport(handler))
    client.app.state.providers = dataclasses.replace(client.app.state.providers, stt=stt)


# -- committed audio on Answer ---------------------------------------------------


def test_answer_carries_the_committed_audio_url(settings, data_dir):
    key = commit_audio(data_dir, "en")
    with TestClient(create_app(settings)) as client:
        call_id = ring(client)
        turn = client.post(f"/api/calls/{call_id}/answer").json()
        assert turn["say"][0]["audio_url"] == f"/audio/{key}.mp3"
        audio = client.get(f"/audio/{key}.mp3")
        assert audio.status_code == 200 and audio.headers["content-type"] == "audio/mpeg"


def test_answer_has_no_audio_url_without_the_committed_file(settings):
    with TestClient(create_app(settings)) as client:
        call_id = ring(client)
        turn = client.post(f"/api/calls/{call_id}/answer").json()
        assert turn["say"][0]["audio_url"] is None


def test_the_hindi_line_uses_the_hindi_audio(settings, data_dir):
    commit_audio(data_dir, "en")
    hindi_key = commit_audio(data_dir, "hi")
    with TestClient(create_app(settings)) as client:
        call_id = ring(client, language="hi")
        turn = client.post(f"/api/calls/{call_id}/answer").json()
        assert turn["say"][0]["audio_url"] == f"/audio/{hindi_key}.mp3"


def test_the_closing_line_also_gets_audio(settings, data_dir):
    ref = get_reference_data(data_dir)
    key = speech_key(load_voice_config(data_dir), "en", ref.phrases["en"]["test_call_end"])
    commit_audio(data_dir, "en", "test_call_end")
    with TestClient(create_app(settings)) as client:
        call_id = ring(client)
        client.post(f"/api/calls/{call_id}/answer")
        turn = client.post(f"/api/calls/{call_id}/reply", json={"type": "choice", "value": "OK"}).json()
        assert turn["say"][0]["audio_url"] == f"/audio/{key}.mp3"


# -- voice replies ---------------------------------------------------------------


def test_voice_reply_in_demo_mode_is_received_but_not_transcribed(settings):
    with TestClient(create_app(settings)) as client:
        call_id = ring(client)
        client.post(f"/api/calls/{call_id}/answer")
        res = client.post(f"/api/calls/{call_id}/reply-voice", files=FILES, data=FORM)
        assert res.status_code == 200
        turn = res.json()
        assert turn["received"] == {"kind": "voice", "text": None, "note": "Voice reply received"}
        assert turn["ended"] is True and turn["expects"] == "none"
        patient = db_rows(settings, "SELECT * FROM call_turns WHERE speaker = 'patient'")[0]
        assert (patient["intent"], patient["intent_source"], patient["text"]) == ("voice", "none", None)
        call = db_rows(settings, "SELECT * FROM calls")[0]
        assert (call["state"], call["outcome"]) == ("ended", "replied")


def test_voice_reply_shows_the_transcript_but_stores_no_text(settings):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = request.read()
        return httpx.Response(200, json={"request_id": "r1", "transcript": "theek hai", "language_code": "hi-IN"})

    with TestClient(create_app(settings)) as client:
        with_stt(client, settings, handler)
        call_id = ring(client, language="hi")
        client.post(f"/api/calls/{call_id}/answer")
        turn = client.post(f"/api/calls/{call_id}/reply-voice", files=FILES, data=FORM).json()
        assert turn["received"] == {"kind": "voice", "text": "theek hai", "note": "Voice reply received"}
        patient = db_rows(settings, "SELECT * FROM call_turns WHERE speaker = 'patient'")[0]
        assert (patient["intent"], patient["intent_source"], patient["text"]) == ("voice", "stt", None)
    assert seen["path"] == STT_PATH
    assert b"hi-IN" in seen["body"] and b"codemix" in seen["body"]


def test_an_empty_transcript_is_never_shown_as_a_reply(settings):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"request_id": "r1", "transcript": "   "})

    with TestClient(create_app(settings)) as client:
        with_stt(client, settings, handler)
        call_id = ring(client)
        client.post(f"/api/calls/{call_id}/answer")
        turn = client.post(f"/api/calls/{call_id}/reply-voice", files=FILES, data=FORM).json()
        assert turn["received"]["text"] is None
        patient = db_rows(settings, "SELECT * FROM call_turns WHERE speaker = 'patient'")[0]
        assert patient["intent_source"] == "none" and patient["text"] is None


def test_a_failed_transcription_still_records_the_voice_reply_honestly(settings):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"message": "bad audio", "code": "bad"}})

    with TestClient(create_app(settings)) as client:
        with_stt(client, settings, handler)
        call_id = ring(client)
        client.post(f"/api/calls/{call_id}/answer")
        res = client.post(f"/api/calls/{call_id}/reply-voice", files=FILES, data=FORM)
        assert res.status_code == 200
        assert res.json()["received"]["text"] is None
        patient = db_rows(settings, "SELECT * FROM call_turns WHERE speaker = 'patient'")[0]
        assert (patient["intent"], patient["intent_source"], patient["text"]) == ("voice", "none", None)


def test_voice_audio_is_never_written_to_disk(settings, tmp_path):
    with TestClient(create_app(settings)) as client:
        call_id = ring(client)
        client.post(f"/api/calls/{call_id}/answer")
        assert client.post(f"/api/calls/{call_id}/reply-voice", files=FILES, data=FORM).status_code == 200
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert b"RIFF-distinct-audio-bytes-" not in path.read_bytes(), path


def test_a_three_megabyte_upload_is_refused(settings):
    big = {"audio": ("rec.webm", b"\0" * (3 * 1024 * 1024), "audio/webm")}
    with TestClient(create_app(settings)) as client:
        call_id = ring(client)
        client.post(f"/api/calls/{call_id}/answer")
        assert client.post(f"/api/calls/{call_id}/reply-voice", files=big, data=FORM).status_code == 413
        assert client.get("/api/phone/state").json()["call"]["state"] == "active"


def test_voice_reply_on_a_ringing_call_is_a_conflict(settings):
    with TestClient(create_app(settings)) as client:
        call_id = ring(client)
        res = client.post(f"/api/calls/{call_id}/reply-voice", files=FILES, data=FORM)
        assert res.status_code == 409
        assert db_rows(settings, "SELECT * FROM call_turns") == []


def test_voice_reply_on_an_unknown_call_is_404(settings):
    with TestClient(create_app(settings)) as client:
        assert client.post("/api/calls/999/reply-voice", files=FILES, data=FORM).status_code == 404


def test_voice_reply_rejects_an_unknown_audio_type(settings):
    bad = {"audio": ("rec.txt", b"hello", "text/plain")}
    with TestClient(create_app(settings)) as client:
        call_id = ring(client)
        client.post(f"/api/calls/{call_id}/answer")
        assert client.post(f"/api/calls/{call_id}/reply-voice", files=bad, data=FORM).status_code == 415


def test_voice_reply_needs_the_audio_field(settings):
    with TestClient(create_app(settings)) as client:
        call_id = ring(client)
        client.post(f"/api/calls/{call_id}/answer")
        res = client.post(f"/api/calls/{call_id}/reply-voice", files={"other": ("a.webm", b"x", "audio/webm")})
        assert res.status_code == 422


# -- live Bulbul: synthesised once, cached, reused -------------------------------


def test_live_tts_is_synthesised_once_then_served_from_the_cache(settings, data_dir):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json={"request_id": "r1", "audios": [base64.b64encode(b"ID3live").decode()]})

    live = settings.model_copy(update={"sarvam_api_key": "sk-test"})
    tts = SarvamTTSProvider(live, load_voice_config(data_dir), transport=httpx.MockTransport(handler))
    ref = get_reference_data(data_dir)
    text = ref.phrases["en"]["test_call"]
    first = asyncio.run(tts.audio_url(text, "en"))
    second = asyncio.run(tts.audio_url(text, "en"))
    assert first == second and first.startswith("/audio/") and first.endswith(".mp3")
    assert calls == [TTS_PATH]
    cached = settings.nadi_runtime_dir / "tts_cache" / first.removeprefix("/audio/")
    assert cached.read_bytes() == b"ID3live"


def test_live_vision_needs_real_image_bytes(settings):
    live = settings.model_copy(update={"sarvam_api_key": "sk-test"})
    with pytest.raises(ProviderUnavailable):
        asyncio.run(SarvamVisionProvider(live).extract(sample_id="printed"))
