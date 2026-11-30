"""The language hint and the safe diagnostic line for a patient's spoken answer (app/stt_answer.py).

A fake STT stands in for Saaras: no live call. The diagnostic line carries the length, the returned language and the
script of a transcript, and the first 40 characters only under NADI_DEBUG_VOICE=1.
"""

import logging

import pytest

from app.providers.sarvam.client import SarvamError
from app.providers.sarvam.stt import Transcript
from app.stt_answer import script_of, stt_language_hint, transcribe_answer


class FakeSTT:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    async def transcribe(self, audio, *, file_name, content_type, language_code, keyterms=None):
        self.calls.append({"language_code": language_code, "keyterms": keyterms})
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return Transcript(text=outcome, language_code="hi-IN", request_id="r", latency_ms=1)


def run(stt, lang="en", keyterms=None):
    import asyncio

    return asyncio.run(
        transcribe_answer(stt, b"audio", route="setup-voice", lang=lang, file_name="rec.webm", content_type="audio/webm", keyterms=keyterms)
    )


def test_an_english_profile_sends_unknown_and_a_hindi_profile_sends_hi_in():
    assert stt_language_hint("en") == "unknown"
    assert stt_language_hint("hi") == "hi-IN"


def test_the_hint_and_the_keyterms_reach_the_provider():
    stt = FakeSTT("haan", "haan")
    run(stt, "en")
    run(stt, "hi", keyterms=["Dolo 650"])
    assert stt.calls == [
        {"language_code": "unknown", "keyterms": None},
        {"language_code": "hi-IN", "keyterms": ["Dolo 650"]},
    ]


def test_a_400_for_unknown_is_retried_once_with_the_profile_language(caplog):
    stt = FakeSTT(SarvamError(400, "bad", "language not supported"), "yes")
    with caplog.at_level(logging.INFO, logger="nadi"):
        transcript = run(stt, "en")
    assert transcript.text == "yes"
    assert [c["language_code"] for c in stt.calls] == ["unknown", "en-IN"]
    assert any("was refused" in r.getMessage() for r in caplog.records)
    assert any("sent=en-IN" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("status", [429, 500, 503])
def test_any_other_error_is_not_retried(status):
    stt = FakeSTT(SarvamError(status, None, "x"))
    with pytest.raises(SarvamError):
        run(stt, "en")
    assert len(stt.calls) == 1


def test_a_400_with_the_profile_language_already_sent_is_not_retried():
    stt = FakeSTT(SarvamError(400, None, "x"))
    with pytest.raises(SarvamError):
        run(stt, "hi")
    assert len(stt.calls) == 1


def test_no_key_means_no_transcript_and_no_log_line(caplog):
    class NoKey:
        async def transcribe(self, *args, **kwargs):
            return None

    with caplog.at_level(logging.INFO, logger="nadi"):
        assert run(NoKey(), "en") is None
    assert not [r for r in caplog.records if "stt " in r.getMessage()]


@pytest.mark.parametrize(
    ("text", "script"),
    [
        ("", "none"), (".", "none"), ("।", "none"), ("42", "digits"),
        ("Haan.", "latin"), ("haan ji", "latin"),
        ("हाँ।", "devanagari"), ("हां जी", "devanagari"),
        ("हाँ yes", "mixed"), ("ہاں", "other"),
    ],
)
def test_script_of(text, script):
    assert script_of(text) == script


def test_the_line_has_length_language_and_script_and_never_the_words_by_default(caplog, monkeypatch):
    monkeypatch.delenv("NADI_DEBUG_VOICE", raising=False)
    with caplog.at_level(logging.INFO, logger="nadi"):
        run(FakeSTT("Haan ji."), "en")
    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("stt setup-voice"))
    assert line == "stt setup-voice sent=unknown returned=hi-IN chars=8 script=latin bytes=5 mime=audio/webm"
    assert "Haan" not in caplog.text


@pytest.mark.parametrize("value", ["", "0", "true", "yes"])
def test_only_exactly_1_turns_the_head_on(caplog, monkeypatch, value):
    monkeypatch.setenv("NADI_DEBUG_VOICE", value)
    with caplog.at_level(logging.INFO, logger="nadi"):
        run(FakeSTT("Haan ji."), "en")
    assert "Haan" not in caplog.text


def test_with_the_switch_on_only_the_first_40_characters_are_logged(caplog, monkeypatch):
    monkeypatch.setenv("NADI_DEBUG_VOICE", "1")
    long_text = "ab " * 40  # 120 characters
    with caplog.at_level(logging.INFO, logger="nadi"):
        run(FakeSTT(long_text), "hi")
    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("stt setup-voice"))
    assert f"head={long_text[:40]!r}" in line and "chars=120" in line
    assert long_text[:41] not in line
