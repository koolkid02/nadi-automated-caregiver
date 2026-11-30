"""The voice-first call overlay and the recorder guards, pinned by source (there is no browser harness).

On a live speech-to-text key the call listens by itself after Nadi's line, ends the answer after about 0.7 s of
silence, sends no_speech after 7 s of quiet, hides the taps until two quiet turns, and the recorder never uploads a
clip under 0.3 s or a blob whose type and file name disagree.
"""

FORBIDDEN = ("innerHTML", "outerHTML", "insertAdjacentHTML")


def source(client, path):
    res = client.get(path)
    assert res.status_code == 200, path
    return res.text


def test_the_overlay_listens_by_itself_only_when_stt_is_live(client):
    js = source(client, "/static/js/call_overlay.js")
    for prop in FORBIDDEN:
        assert prop not in js
    assert "/api/capabilities" in js and 'stt.mode === "live"' in js
    assert "startRecording" in js and "silenceMs: SILENCE_MS" in js and "noSpeechMs: NO_SPEECH_MS" in js
    assert "const SILENCE_MS = 700;" in js and "const NO_SPEECH_MS = 7000;" in js and "const MAX_RECORD_MS = 15000;" in js
    assert "onSpeechEnd" in js and "onNoSpeech" in js
    # listening starts after Nadi's line has finished playing, and only while not paused
    render = js[js.index("async function renderActive") : js.index("async function listen")]
    assert render.index("await speak(turn.say, lines)") < render.rindex("listen(call, turn, div, showNotice, mic, status, chips)")
    assert "voiceMode && !paused()" in render
    assert "Listening…" in js and "Tap the mic to talk" in js
    assert "holdToTalk(" in js  # demo mode keeps hold-to-talk and the taps


def test_the_taps_are_hidden_while_stt_is_live_and_return_after_two_quiet_turns(client):
    js = source(client, "/static/js/call_overlay.js")
    assert "const QUIET_LIMIT = 2;" in js
    assert "chips.hidden = voiceMode && !paused();" in js
    assert "current.quiet >= QUIET_LIMIT" in js
    # quiet turns: no speech, a failed voice reply, an empty transcript
    assert 'next.voice === "failed"' in js and "!next.heard" in js
    assert 'const NO_SPEECH_OPTION = "no_speech";' in js and "option_id: NO_SPEECH_OPTION" in js
    # a tap or the end of the call cancels an open recording first
    assert "function cancelListening()" in js
    tap = js[js.index("async function onOption") : js.index("async function onVoice")]
    assert tap.index("cancelListening();") < tap.index("fetch(")


def test_a_silent_turn_uploads_nothing(client):
    js = source(client, "/static/js/call_overlay.js")
    body = js[js.index("async function silence") : js.index("async function quietTurn")]
    assert "controller.cancel()" in body and "FormData" not in body


def test_the_recorder_ends_on_silence_and_never_uploads_a_short_or_mismatched_clip(client):
    js = source(client, "/static/js/recorder.js")
    for prop in FORBIDDEN:
        assert prop not in js
    for word in ("createAnalyser", "silenceMs", "noSpeechMs", "onSpeechEnd", "onNoSpeech", "getFloatTimeDomainData"):
        assert word in js
    assert "export const MIN_CLIP_MS = 300;" in js and "durationMs < MIN_CLIP_MS" in js and '"too_short"' in js
    # the blob type is the base type and the extension is derived from it: audio/webm;codecs=opus goes out as rec.webm
    assert 'split(";")[0]' in js and 'ext: "webm"' in js and "new Blob(chunks, { type: sent.type })" in js
    assert js.count("stopTracks(stream);\n    throw err;") == 2  # the pinned release-and-rethrow stays as it was
    voice = source(client, "/static/js/voice_io.js")
    assert "too_short" in voice


def test_the_overlay_logs_the_size_of_what_it_uploads_and_never_a_word(client):
    """An empty transcript counts as a quiet turn, so two of them pause listening: the console line says whether the clip
    that was uploaded had any size (sizes and the mime type only)."""
    js = source(client, "/static/js/call_overlay.js")
    line = next(l for l in js.splitlines() if 'console.info("voice upload"' in l)
    assert "recorded.blob.size" in line and "recorded.mimeType" in line and "recorded.durationMs" in line
    assert "heard" not in line and "transcript" not in line
