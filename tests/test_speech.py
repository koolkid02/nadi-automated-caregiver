"""The speech path: committed mp3, else cached live Bulbul, else browser voice (D-06).

httpx.MockTransport plays Sarvam; nothing here touches the network or a real key.
"""

import asyncio
import base64
import json
import shutil
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.providers.sarvam.client import SarvamClient
from app.providers.sarvam.tts import TTS_PATH, SarvamTTS
from app.speech import cached_audio_path, committed_audio_path, resolve_audio_url
from app.voice import LANG_CODES, load_voice_config, speech_key

AUDIO = b"ID3test"
TEXT = "Hello, this is Nadi. This is a test call."


@pytest.fixture
def data_dir(tmp_path):
    target = tmp_path / "data"
    target.mkdir()
    shutil.copy(Path("data") / "voice.json", target / "voice.json")
    return target


@pytest.fixture
def speech_settings(tmp_path, data_dir):
    return Settings(
        nadi_data_dir=data_dir,
        nadi_runtime_dir=tmp_path / "runtime",
        sarvam_api_key="",
        nadi_scheduler_enabled=False,
    )


@pytest.fixture
def voice(data_dir):
    return load_voice_config(data_dir)


def _ok_handler(calls: list):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"request_id": "r1", "audios": [base64.b64encode(AUDIO).decode()]})

    return handler


def _resolve(settings, voice, tts, text=TEXT, lang="en"):
    return asyncio.run(resolve_audio_url(text, lang, settings=settings, voice=voice, tts=tts))


def _run_with_tts(handler, settings, voice, text=TEXT, lang="en"):
    async def go():
        async with SarvamClient("test-key-123", transport=httpx.MockTransport(handler), sleep=_no_sleep) as client:
            return await resolve_audio_url(text, lang, settings=settings, voice=voice, tts=SarvamTTS(client))

    return asyncio.run(go())


async def _no_sleep(_seconds: float) -> None:
    return None


# -- the audio key ---------------------------------------------------------


def test_speech_key_is_stable_and_sixteen_hex_chars(voice):
    key = speech_key(voice, "en", TEXT)
    assert key == speech_key(voice, "en", TEXT)
    assert len(key) == 16 and all(c in "0123456789abcdef" for c in key)


def test_speech_key_changes_with_text_speaker_model_and_pace(voice):
    base = speech_key(voice, "en", TEXT)
    assert speech_key(voice, "en", TEXT + " ") != base
    assert speech_key(voice.model_copy(update={"speakers": {"en": "kavitha", "hi": "ritu"}}), "en", TEXT) != base
    assert speech_key(voice.model_copy(update={"model": "bulbul:v4-flash"}), "en", TEXT) != base
    assert speech_key(voice.model_copy(update={"pace": 1.0}), "en", TEXT) != base


def test_speech_key_ignores_the_other_languages_speaker(voice):
    base = speech_key(voice, "en", TEXT)
    other = voice.model_copy(update={"speakers": {"en": "priya", "hi": "kavitha"}})
    assert speech_key(other, "en", TEXT) == base
    assert speech_key(other, "hi", TEXT) != speech_key(voice, "hi", TEXT)


def test_voice_config_defaults_match_the_plan(voice):
    assert voice.model == "bulbul:v3"
    assert voice.pace == 0.9
    assert voice.codec == "mp3"
    assert voice.speakers == {"en": "priya", "hi": "ritu"}
    assert voice.pinned == (voice.pinned_at is not None)  # pinned_at is set exactly when pinned
    assert LANG_CODES == {"en": "en-IN", "hi": "hi-IN"}


# -- resolve_audio_url -----------------------------------------------------


def test_committed_file_short_circuits_without_a_request(speech_settings, voice):
    key = speech_key(voice, "en", TEXT)
    path = committed_audio_path(speech_settings.nadi_data_dir, key)
    path.parent.mkdir(parents=True)
    path.write_bytes(AUDIO)

    def must_not_be_called(request):
        raise AssertionError("a committed mp3 must not trigger a TTS request")

    assert _run_with_tts(must_not_be_called, speech_settings, voice) == f"/audio/{key}.mp3"


def test_live_synthesis_caches_the_mp3_and_a_second_resolve_makes_no_request(speech_settings, voice):
    calls: list = []
    key = speech_key(voice, "en", TEXT)
    url = _run_with_tts(_ok_handler(calls), speech_settings, voice)
    assert url == f"/audio/{key}.mp3"
    assert cached_audio_path(speech_settings.nadi_runtime_dir, key).read_bytes() == AUDIO
    assert len(calls) == 1
    assert _run_with_tts(_ok_handler(calls), speech_settings, voice) == url
    assert len(calls) == 1


def test_live_request_carries_the_voice_settings_and_no_preprocessing(speech_settings, voice):
    calls: list = []
    _run_with_tts(_ok_handler(calls), speech_settings, voice, lang="hi", text="नमस्ते")
    request = calls[0]
    assert request.url.path == TTS_PATH
    body = json.loads(request.content)
    assert body == {
        "text": "नमस्ते",
        "language_code": "hi-IN",
        "speaker": "ritu",
        "model": "bulbul:v3",
        "pace": 0.9,
        "output_audio_codec": "mp3",
    }
    assert "target_language_code" not in body and "enable_preprocessing" not in body


def test_multiple_audio_chunks_are_concatenated_in_order(speech_settings, voice):
    def handler(request):
        parts = [base64.b64encode(b"AAA").decode(), base64.b64encode(b"BBB").decode()]
        return httpx.Response(200, json={"audios": parts})

    key = speech_key(voice, "en", TEXT)
    _run_with_tts(handler, speech_settings, voice)
    assert cached_audio_path(speech_settings.nadi_runtime_dir, key).read_bytes() == b"AAABBB"


def test_server_error_returns_none_and_caches_nothing(speech_settings, voice, caplog):
    def handler(request):
        return httpx.Response(500, json={"error": {"message": "boom", "code": "x"}})

    key = speech_key(voice, "en", TEXT)
    with caplog.at_level("WARNING"):
        assert _run_with_tts(handler, speech_settings, voice) is None
    assert not cached_audio_path(speech_settings.nadi_runtime_dir, key).exists()
    assert "tts failed status=500" in caplog.text
    assert TEXT not in caplog.text


def test_empty_audio_response_returns_none(speech_settings, voice):
    def handler(request):
        return httpx.Response(200, json={"audios": []})

    assert _run_with_tts(handler, speech_settings, voice) is None


def test_no_tts_and_no_files_returns_none(speech_settings, voice):
    assert _resolve(speech_settings, voice, None) is None


def test_cached_file_is_served_even_without_a_live_client(speech_settings, voice):
    key = speech_key(voice, "en", TEXT)
    path = cached_audio_path(speech_settings.nadi_runtime_dir, key)
    path.parent.mkdir(parents=True)
    path.write_bytes(AUDIO)
    assert _resolve(speech_settings, voice, None) == f"/audio/{key}.mp3"


def test_text_over_2500_characters_is_refused_before_any_request(speech_settings, voice):
    def must_not_be_called(request):
        raise AssertionError("an oversized text must not be sent")

    assert _run_with_tts(must_not_be_called, speech_settings, voice, text="a" * 2501) is None


# -- GET /audio/{name} -----------------------------------------------------


@pytest.fixture
def audio_client(speech_settings):
    with TestClient(create_app(speech_settings.model_copy(update={"nadi_data_dir": Path("data")}))) as c:
        yield c


def test_audio_route_serves_a_cached_mp3(audio_client):
    settings = audio_client.app.state.settings
    key = "0123456789abcdef"
    path = cached_audio_path(settings.nadi_runtime_dir, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(AUDIO)
    response = audio_client.get(f"/audio/{key}.mp3")
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.content == AUDIO
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_audio_route_prefers_the_committed_file(speech_settings, data_dir):
    key = "fedcba9876543210"
    cached = cached_audio_path(speech_settings.nadi_runtime_dir, key)
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"cached")
    # The app's reference data must load, so give it a copy of the real data dir plus the committed file.
    full = data_dir.parent / "fulldata"
    shutil.copytree("data", full, ignore=shutil.ignore_patterns("samples", "audio", "runtime"))
    (full / "audio").mkdir()
    (full / "audio" / f"{key}.mp3").write_bytes(b"committed")
    with TestClient(create_app(speech_settings.model_copy(update={"nadi_data_dir": full}))) as c:
        assert c.get(f"/audio/{key}.mp3").content == b"committed"


@pytest.mark.parametrize(
    "name",
    [
        "ABCDEF0123456789.mp3",  # uppercase hex is not a key
        "abc.mp3",  # too short
        "0123456789abcdef.wav",  # wrong extension
        "0123456789abcdef.mp3.txt",
        "..%2f..%2fetc%2fpasswd",
        "%2e%2e%2f%2e%2e%2fapp%2fmain.py",
        "0123456789abcdef.mp3%0a",
    ],
)
def test_audio_route_rejects_names_that_are_not_keys(audio_client, name):
    assert audio_client.get(f"/audio/{name}").status_code == 404


def test_audio_route_404_when_the_key_has_no_file(audio_client):
    assert audio_client.get("/audio/0123456789abcdef.mp3").status_code == 404


def test_audio_route_does_not_escape_with_a_path_separator(audio_client):
    assert audio_client.get("/audio/../app/main.py").status_code == 404
    assert audio_client.get("/audio/sub/0123456789abcdef.mp3").status_code == 404
