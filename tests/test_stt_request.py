"""The exact request sent to Saaras (POST /speech-to-text) and what is logged when it is refused.

httpx.MockTransport plays Sarvam; no live calls. The checks follow the Saaras contract in CLAUDE.md: model saaras:v4,
mode codemix, language_code hi-IN or en-IN, keyterms ONE form field holding a JSON array of at most 50 terms of at most
64 characters, a file name whose extension matches the content type.
"""

import asyncio
import json
import logging
import re

import httpx
import pytest

from app.providers.sarvam.client import SarvamClient, SarvamError
from app.providers.sarvam.stt import MAX_KEYTERM_CHARS, MAX_KEYTERMS, SarvamSTT, clean_keyterms


async def _no_sleep(_seconds: float) -> None:
    return None


def _multipart(request: httpx.Request) -> tuple[dict[str, str], dict[str, str]]:
    """(text fields, file headers) of the multipart body, parsed without any helper that hides a duplicate field."""
    boundary = re.search(r'boundary=([^;]+)', request.headers["content-type"]).group(1).encode()
    fields: dict[str, str] = {}
    files: dict[str, str] = {}
    for part in request.content.split(b"--" + boundary):
        part = part.strip(b"\r\n")
        if not part or part == b"--":
            continue
        head, _, body = part.partition(b"\r\n\r\n")
        text = head.decode()
        name = re.search(r'name="([^"]+)"', text).group(1)
        assert name not in fields and name not in files, f"{name} is sent twice"
        if 'filename="' in text:
            files[name] = text
        else:
            fields[name] = body.decode()
    return fields, files


def _send(handler, **kwargs):
    async def go():
        client = SarvamClient("sk-test", transport=httpx.MockTransport(handler), sleep=_no_sleep)
        async with client:
            return await SarvamSTT(client).transcribe(b"RIFFaudio", **kwargs)

    return asyncio.run(go())


def _ok(seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"request_id": "r1", "transcript": "haan", "language_code": "hi-IN"})

    return handler


def test_the_request_carries_exactly_the_documented_fields():
    seen: list[httpx.Request] = []
    terms = ["Dolo 650", "Dolo", "Pan 40"]
    out = _send(
        _ok(seen),
        file_name="rec.webm",
        content_type="audio/webm;codecs=opus",
        language_code="hi-IN",
        keyterms=terms,
    )
    assert out.text == "haan"
    (request,) = seen
    assert request.method == "POST" and request.url.path == "/speech-to-text"
    assert request.headers["api-subscription-key"] == "sk-test"
    fields, files = _multipart(request)
    assert set(fields) == {"model", "mode", "language_code", "keyterms"}
    assert fields["model"] == "saaras:v4" and fields["mode"] == "codemix" and fields["language_code"] == "hi-IN"
    assert json.loads(fields["keyterms"]) == terms  # one field, a JSON array (not comma-joined)
    assert set(files) == {"file"}
    assert 'filename="rec.webm"' in files["file"]
    assert "Content-Type: audio/webm\r\n" in files["file"] + "\r\n"  # the base type only, no ;codecs=


@pytest.mark.parametrize(
    "file_name,content_type",
    [("rec.webm", "audio/webm;codecs=opus"), ("rec.ogg", "audio/ogg;codecs=opus"), ("rec.m4a", "audio/mp4")],
)
def test_the_file_extension_matches_the_content_type_the_browser_sends(file_name, content_type):
    seen: list[httpx.Request] = []
    _send(_ok(seen), file_name=file_name, content_type=content_type, language_code="en-IN")
    _fields, files = _multipart(seen[0])
    base = content_type.split(";")[0]
    assert f'filename="{file_name}"' in files["file"] and f"Content-Type: {base}" in files["file"]


def test_no_keyterms_means_no_keyterms_field():
    seen: list[httpx.Request] = []
    _send(_ok(seen), file_name="rec.webm", content_type="audio/webm", language_code="en-IN")
    fields, _files = _multipart(seen[0])
    assert "keyterms" not in fields
    seen.clear()
    _send(_ok(seen), file_name="rec.webm", content_type="audio/webm", language_code="en-IN", keyterms=["", "  "])
    fields, _files = _multipart(seen[0])
    assert "keyterms" not in fields  # nothing usable left: an empty array is never sent


def test_keyterms_are_cleaned_before_they_are_sent():
    assert clean_keyterms(["Dolo 650", "dolo 650", "  Pan   40 ", "", "Dolo 650"]) == ["Dolo 650", "Pan 40"]
    seen: list[httpx.Request] = []
    _send(
        _ok(seen),
        file_name="rec.webm",
        content_type="audio/webm",
        language_code="en-IN",
        keyterms=["Dolo 650", "", "dolo 650", " Pan 40 "],
    )
    fields, _files = _multipart(seen[0])
    assert json.loads(fields["keyterms"]) == ["Dolo 650", "Pan 40"]


def test_more_than_the_limits_is_refused_here_rather_than_sent():
    with pytest.raises(ValueError):
        _send(
            _ok([]),
            file_name="rec.webm",
            content_type="audio/webm",
            language_code="en-IN",
            keyterms=[f"Brand {n}" for n in range(MAX_KEYTERMS + 1)],
        )
    with pytest.raises(ValueError):
        _send(
            _ok([]),
            file_name="rec.webm",
            content_type="audio/webm",
            language_code="en-IN",
            keyterms=["x" * (MAX_KEYTERM_CHARS + 1)],
        )


def test_a_refusal_logs_saarams_message_and_never_the_audio_or_the_terms(caplog):
    def refuse(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400, json={"error": {"message": "Audio file is too short", "code": "invalid_request_error", "request_id": "r"}}
        )

    with caplog.at_level(logging.WARNING, logger="nadi"):
        with pytest.raises(SarvamError) as info:
            _send(
                refuse,
                file_name="rec.webm",
                content_type="audio/webm;codecs=opus",
                language_code="en-IN",
                keyterms=["Dolo 650"],
            )
    assert info.value.status == 400
    logged = " ".join(record.getMessage() for record in caplog.records)
    assert "status=400" in logged and "Audio file is too short" in logged and "invalid_request_error" in logged
    assert "mime=audio/webm" in logged and "keyterms=1" in logged
    assert "Dolo" not in logged and "RIFFaudio" not in logged
