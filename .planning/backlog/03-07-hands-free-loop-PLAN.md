---
phase: 03-reminder-calls-alerts
plan: 07
type: execute
wave: 4
depends_on: ["03-05", "03-06"]
files_modified:
  - app/web/js/recorder.js
  - app/web/js/phone.js
  - app/web/js/header.js
  - tests/test_voice_loop_pages.py
autonomous: true
requirements: [CALL-07, CALL-10]

estimate:
  tokens: 34000
  raw_tokens: 34000
  tasks: 2
  confidence: low

must_haves:
  truths:
    - "On a dose call (including the D-P5 conversation) and on the setup call, when Nadi's line finishes playing the phone starts recording by itself, with no press; the mic shows 'Listening… tap to send' (D-P7)"
    - "Recording stops on its own about 0.7 s after the patient stops speaking (a Web Audio energy threshold), or at the existing 15 s cap, and is uploaded at once to the call's voice route (D-P7)"
    - "If no speech starts within 7 s, nothing is uploaded: the phone sends the no_speech reply (plans 03-05 and 03-06), which the server treats as silence and never as Taken or a yes; after two quiet turns in a row in one call (no-speech timeouts, voice_failed replies or empty transcripts) the phone stops listening by itself and shows 'Mic paused — hold to talk or tap' (D-P7, CALL-10)"
    - "Hold-to-talk and the tap buttons stay on the call card as its non-voice fallbacks, and the chat stays typed; no typed reply box is added to the call card (03-CONTEXT clarification 'D-P7 fallbacks'); a tap, a re-render or the end of the call cancels an open hands-free recording first (D-P7)"
    - "A denied microphone permission puts the phone in a 'Mic off' state for the page: no auto-listen, the mic button reads 'Mic off', the taps work (D-P7)"
    - "With no key (speech-to-text in demo mode, read from /api/capabilities) the phone never listens by itself, because a demo-mode recording only hears the voice_demo line; hold-to-talk behaves as before"
    - "Each voice turn logs end of speech -> STT done -> reply start to the console and to a 'Last voice turn' line inside Demo controls, using the Server-Timing header for the STT time; the line shows only what this browser measured and no target number (D-P7: never claim a latency that is not measured)"
    - "Nadi's replies keep playing from cached or committed Bulbul mp3 when the server sends an audio_url, else a browser voice for the line's language, always with captions (the existing speak() / showAndSpeak() in phone.js, unchanged)"
    - "The Phase 1 test call keeps hold-to-talk only (D-P7 names dose and setup calls)"
    - statement: "The hands-free loop feels quick and natural on Chrome with a real microphone and a key"
      verification: backstop
  prohibitions:
    - statement: "MUST NOT record without a visible listening state, before the patient answered the call, while Nadi is speaking, or after the call ended"
      requirement_id: CALL-10
      category: privacy
      status: resolved
      verification: judgment
    - statement: "MUST NOT treat a no-speech timeout as Taken or a yes, or upload audio when no speech was detected"
      requirement_id: CALL-10
      category: safety
      status: resolved
      verification: test
    - statement: "MUST NOT show or commit any latency figure that this browser did not measure"
      requirement_id: CALL-07
      category: honesty
      status: resolved
      verification: judgment
  artifacts:
    - path: "app/web/js/recorder.js"
      provides: "startRecording endpoint option: silence end-of-speech and a no-speech timeout via an AnalyserNode"
      contains: "noSpeechMs"
    - path: "app/web/js/phone.js"
      provides: "the hands-free listen handle from wireMic, no_speech replies, Mic off, per-turn timing"
      contains: "nadi:turn-timing"
    - path: "app/web/js/header.js"
      provides: "the 'Last voice turn' timing line inside Demo controls"
      contains: "turn-timing"
    - path: "tests/test_voice_loop_pages.py"
      provides: "source pins for the loop (there is no browser test harness)"
  key_links:
    - from: "app/web/js/phone.js"
      to: "app/web/js/recorder.js"
      via: "listen() calls startRecording with endpoint { silenceMs, noSpeechMs, onSpeechEnd, onNoSpeech }"
      pattern: "onNoSpeech"
    - from: "app/web/js/phone.js"
      to: "app/api/dose.py"
      via: "the no-speech timeout posts option_id no_speech to /dose-reply (and /setup-reply on the setup call) with the turn's version"
      pattern: "no_speech"
    - from: "app/web/js/phone.js"
      to: "app/web/js/header.js"
      via: "window CustomEvent nadi:turn-timing carries the measured durations to the Demo controls line"
      pattern: "nadi:turn-timing"
---

<user_story>
**As a** patient on a reminder call, **I want** to just answer out loud when Nadi stops talking, without pressing anything, **so that** the call feels like talking to a person, not operating an app.
</user_story>

<objective>
The browser half of D-P7: a hands-free, low-latency turn loop on dose calls and the setup call. When Nadi's line finishes, the phone listens by itself, stops when the patient stops speaking, uploads at once to the existing voice route (Saaras REST with keyterms, plans 03-02 and 03-06), and plays the fixed reply. A no-speech timeout sends the no_speech reply that the server treats as silence. Hold-to-talk, taps and captions stay; a denied mic gives a Mic off state; per-turn timings are logged and shown in Demo controls.

Purpose: D-P7 (auto-listen, end-of-speech detection, no-speech timeout, fallbacks, measured timings) for CALL-07's dose call, with CALL-10 kept true (silence is never Taken). Real telephony and Sarvam Samvaad stay roadmap (D-P7). The server side (no_speech, the understanding fallback, Server-Timing, keyterms) is plans 03-05 and 03-06.
Output: an endpoint option in recorder.js, the listen loop in phone.js, a timing line in header.js, and source pins in tests/test_voice_loop_pages.py.

Parallel note: plan 03-08 runs in the same wave and edits scripts/*, app/rx/demo_walk.py, scripts/pregen_audio.py, tests/test_plan_line_truth.py, tests/test_demo_*.py, tests/test_tts_probe.py, data/audio and a 02.1 doc; none of this plan's files. Do not edit tests/test_pages.py: its pins on phone.js, recorder.js, header.js and voice_io.js must keep passing as they are. voice_io.js serves the caregiver's confirm screen, not calls, and is not changed.
</objective>

<execution_context>
@~/.claude/gsd-core/workflows/execute-plan.md
@~/.claude/gsd-core/templates/summary.md
</execution_context>

<context>
@.planning/PROJECT.md
@.planning/STATE.md
@.planning/phases/03-reminder-calls-alerts/03-CONTEXT.md
@.planning/phases/03-reminder-calls-alerts/03-05-SUMMARY.md
@.planning/phases/03-reminder-calls-alerts/03-06-SUMMARY.md

<interfaces>
- app/web/js/recorder.js: canRecord(), startRecording({ maxMs, onTick }) -> { stop(), cancel() }; opens getUserMedia with echoCancellation and noiseSuppression; every failure path releases the microphone (review WR-07). tests/test_pages.py pins: "stopTracks(stream);\n    throw err;" appears exactly twice, "try {\n    recorder.start();" before "recorder.start();", "recorder = new MediaRecorder(" before both.
- app/web/js/phone.js: unlockAudio() (runs inside the Answer tap), speak(say) (audio_url, else a browser voice whose lang starts with the line's language, else caption only), showAndSpeak(container, says, stillCurrent) (captions always; "No {Language} voice on this device — showing the words instead"), setCard, renderActiveSetup (pinned region up to "async function onSetupReply"), setupVoice(turn) {send, done}, onSetupReply, renderActive, renderActiveDose / onDoseReply (03-01) with the mic and doseVoice(turn) (03-02), finishCall, setReplyControls, wireMic(call, mic, countdown, card, lines, replies, voice) (hold-to-talk with the guards tests/test_pages.py pins: "let starting = false;", "let sending = false;", "recording || sending) return;", "if (starting) {", "} finally {\n      starting = false;", "} finally {\n      sending = false;"), syncState, onCallEnded, mountPhone.
- Pinned phone.js strings (tests/test_pages.py lines 147-158 and plan 03-02's tests/test_dose_voice.py (h)): "wireMic(call, mic, countdown, card, lines, replies, setupVoice(turn))" and "mic.disabled = true; // half-duplex" and "mic.disabled = false" inside the renderActiveSetup region; "wireMic(call, mic, countdown, card, lines, replies, doseVoice(turn))"; '"/setup-voice"', '"/dose-voice"', "String(turn.version)", "voice.send(call,", "expected_version: turn.version", "option_id: option.id", "mountChat(", "/setup-reply".
- app/web/js/header.js: mountClockBar builds the Demo controls panel (panel.id "demo-controls"; pins "actions.append(next, reset)", "row.append(label, tag, toggle)", "panel.hidden = true", the note text); loadCapabilities() fetches /api/capabilities ({capabilities: {stt: {mode: "live" | "demo"}, ...}}).
- Server (03-05, 03-06): /dose-reply and /setup-reply accept option_id "no_speech" with expected_version; /dose-voice and /setup-voice responses carry "Server-Timing: stt;dur=<ms>, total;dur=<ms>".
- Check: node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js (syntax only; there is no browser harness).
</interfaces>
</context>

<tasks>

<task type="tracer">
  <name>Task 1: Tracer — on a dose call Nadi finishes, the phone listens by itself, stops when the patient stops, and the turn's timing shows in Demo controls</name>
  <files>app/web/js/recorder.js, app/web/js/phone.js, app/web/js/header.js, tests/test_voice_loop_pages.py</files>
  <read_first>
    - app/web/js/recorder.js (whole file) and tests/test_pages.py lines 66-90 (its pins)
    - app/web/js/phone.js (whole file as left by 03-01 and 03-02) and tests/test_pages.py lines 145-160
    - app/web/js/header.js lines 84-190 (mountClockBar) and tests/test_pages.py lines 214-235
    - tests/test_dose_voice.py (h) (phone.js pins from 03-02)
  </read_first>
  <action>
Per D-P7. The path: Answer a dose call -> Nadi's line plays -> listening starts by itself -> the patient speaks and stops -> the upload goes to /dose-voice -> the next line plays -> one timing line.

1. app/web/js/recorder.js: startRecording accepts an optional endpoint = { silenceMs = 700, noSpeechMs = 7000, onSpeechEnd, onNoSpeech }. When given, it builds a MediaStreamAudioSourceNode and an AnalyserNode (fftSize 1024) on the same stream from one shared AudioContext (export primeAudio(): create or resume it; phone.js calls it inside the Answer tap so the browser allows it), and polls every 50 ms: RMS of getFloatTimeDomainData; noise floor = the median RMS of the first 300 ms; threshold = max(0.015, 3 x floor); speech has started once RMS stayed at or above the threshold for 150 ms in total; after that, RMS below the threshold for silenceMs in a row calls onSpeechEnd once; no speech by noSpeechMs calls onNoSpeech once. The poll timer is cleared and the source disconnected inside the existing stop and error listeners and on cancel, so every path that releases the microphone also stops the analyser. If the AudioContext or the analyser cannot be made, endpointing is skipped with a console.warn and the recording runs as before up to maxMs. Do not add another copy of the pinned literal that releases the stream and rethrows (it must still appear exactly twice) and do not change the MediaRecorder setup order.

2. app/web/js/phone.js: module state handsFree (set once in mountPhone from /api/capabilities: capabilities.stt.mode === "live" and canRecord()), micOff, quietTurns (consecutive no-speech count per call id) and listening (the open hands-free controller) with cancelListening(). wireMic returns a handle { listen }; hold-to-talk is unchanged. listen() starts a recording without a press only when handsFree, not micOff, the mic is enabled, and nothing is recording, starting or sending; the button gets class mic-btn--listening and the text "Listening… tap to send" (a press then release sends at once, through the same end()). onSpeechEnd calls end() (the existing send path); onNoSpeech cancels the recorder, uploads nothing, and calls voice.silence(call) when the voice object has it. renderActiveDose: keep the doseVoice wireMic call literal, take its handle, and right after the existing "mic.disabled = false" (when still current) call handle.listen(). doseVoice(turn) gains silence: POST /dose-reply with option_id "no_speech" and expected_version: turn.version, then the same done() path. Timing: end() records the end-of-speech time; send() keeps the Response so the Server-Timing header can be read (parse stt;dur=); the reply-start time is taken when the first line of the next turn starts playing (the audio element's playing event or the utterance's start) or, when nothing is spoken, when its caption is shown. Then console.info("Nadi voice turn", detail) and window.dispatchEvent(new CustomEvent("nadi:turn-timing", { detail })) with detail = { kind, endToSttMs (from end of speech to the response, which covers upload plus STT plus understanding), sttMs (from Server-Timing, or null), endToReplyMs }. unlockAudio also calls primeAudio(). setCard and finishCall call cancelListening() first.

3. app/web/js/header.js: inside the Demo controls panel, a muted line (id "turn-timing", appended to the panel on its own line after the existing appends) reading "Last voice turn: none yet"; on the window event nadi:turn-timing it reads "Last voice turn (measured in this browser): end of speech to reply ready N ms (STT M ms), reply started after K ms", omitting M when null. Keep every pinned header.js string and order.

4. tests/test_voice_loop_pages.py (new; source pins on the served files, like tests/test_pages.py): recorder.js holds "silenceMs", "noSpeechMs", "createAnalyser" or "AnalyserNode", "onSpeechEnd", "onNoSpeech", "export function primeAudio", and the stream-release-and-rethrow literal still appears exactly twice; phone.js holds "nadi:turn-timing", "Server-Timing", "no_speech", "Listening… tap to send", "/api/capabilities", "primeAudio()", "cancelListening()", and still holds "wireMic(call, mic, countdown, card, lines, replies, doseVoice(turn))"; header.js holds "turn-timing" and "nadi:turn-timing"; none of the three holds innerHTML, outerHTML or insertAdjacentHTML. tests/test_pages.py passes unchanged.
  </action>
  <verify>
    <automated>node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js</automated>
    <fails_when>non-zero exit</fails_when>
    <automated>bash scripts/test.sh tests/test_voice_loop_pages.py tests/test_pages.py tests/test_dose_voice.py -q</automated>
    <fails_when>non-zero exit, or the pytest summary line shows "failed" or "error", or "no tests ran"</fails_when>
  </verify>
  <acceptance_criteria>
    - `grep -c "noSpeechMs" app/web/js/recorder.js` [HEAD=0 EXPECT>=1]
    - `grep -c "nadi:turn-timing" app/web/js/phone.js` [HEAD=0 EXPECT>=1]; `grep -c "nadi:turn-timing" app/web/js/header.js` [HEAD=0 EXPECT>=1]
    - `grep -c 'stopTracks(stream);' app/web/js/recorder.js` [HEAD=4 EXPECT==4 @3cabd16 GUARD MUTATION: adding a fifth release-and-rethrow or moving the release out of the stop and error listeners while wiring the analyser] (the two pinned rethrow copies plus the stop and error listeners)
    - tests/test_voice_loop_pages.py and tests/test_pages.py pass
  </acceptance_criteria>
  <done>With a key in Chrome, a dose call is answered once and then talked through hands-free, and Demo controls shows how long the last voice turn took, as measured.</done>
</task>

<task type="auto">
  <name>Task 2: The setup call listens too; silence, a denied mic and demo mode are handled</name>
  <files>app/web/js/phone.js, tests/test_voice_loop_pages.py</files>
  <read_first>
    - app/web/js/phone.js (after Task 1)
    - tests/test_pages.py lines 145-160 (the renderActiveSetup region pins)
  </read_first>
  <action>
Per D-P7.

1. renderActiveSetup: keep every pinned literal of the region byte-identical ("canRecord()", the setupVoice wireMic call, "mic.disabled = true; // half-duplex", "mic.disabled = false"); take the handle the setupVoice wireMic call returns and call handle.listen() right after "mic.disabled = false" when still current. setupVoice(turn) gains silence: POST /setup-reply with option_id "no_speech" and expected_version: turn.version, then its done() path. The test call's renderActive keeps hold-to-talk only (no listen call).

2. Silence: quietTurns counts consecutive quiet turns per call id — a no-speech timeout, a voice_failed reply (empty transcript or STT provider error) or an empty transcript all count — and resets only on a turn the server understood or a tap; at 2, listen() stops starting by itself for the rest of that call and the card shows the hint "Mic paused — hold to talk or tap" (hold-to-talk and taps keep working).

3. Mic off: a NotAllowedError from listen() or from a hold sets micOff for the page; every mic button is then disabled with the text "Mic off" and the existing permission notice stays; listening never starts again on this page. At mount, when navigator.permissions can report the microphone, a "denied" state sets micOff up front (wrapped in try, since not every browser supports the query).

4. Demo mode: when capabilities.stt.mode is not "live", handsFree stays false: no listen() ever starts, hold-to-talk gives the voice_demo line as before.

5. tests/test_voice_loop_pages.py: add pins for "Mic paused — hold to talk or tap", "Mic off", "NotAllowedError", "navigator.permissions", the '"/setup-reply"' no_speech post inside setupVoice, and that renderActive (the test call) contains no listen() call. tests/test_pages.py passes unchanged.
  </action>
  <verify>
    <automated>node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js</automated>
    <fails_when>non-zero exit</fails_when>
    <automated>bash scripts/test.sh tests/test_voice_loop_pages.py tests/test_pages.py -q</automated>
    <fails_when>non-zero exit, or the pytest summary line shows "failed" or "error", or "no tests ran"</fails_when>
    <automated>bash scripts/test.sh -q</automated>
    <fails_when>non-zero exit, or the summary line shows any "failed" or "error"</fails_when>
    <human-check>
      <test>Hands-free dose call with your key in .env: `docker compose up --build`, Chrome on http://localhost:8000, finish the setup call on the Printed sample (Yes, the four times, Yes), press Next slot, tap Answer once and do not touch the mic again. Say "haan, kha liya", then "dal chawal", then "haan le li". Open Demo controls after each turn.</test>
      <expected>After each Nadi line the mic shows "Listening… tap to send" by itself; recording stops about a second after you stop talking; Nadi moves to "What did you have?", then "That sounds good." and the medicines, then "Thank you."; Demo controls shows a "Last voice turn (measured in this browser)" line with real numbers.</expected>
      <why_human>End-of-speech detection, auto-listen and the feel of the turn-taking need a real microphone in a real browser; the JS has syntax checks and source pins only.</why_human>
    </human-check>
    <human-check>
      <test>Live replies by voice, hands-free: on later dose calls say "abhi nahi" at the meal question, "phir se" and "Dolo kya hai" at the medicine question, "mujhe seene mein dard hai" on a re-call, and "band karo" on a later dose. Repeat one dose in Hindi with a Hindi profile.</test>
      <expected>"abhi nahi" gets the 30-minute call-back line; "phir se" repeats the last line; "Dolo kya hai" says Dolo 650 is paracetamol 650 mg and what it is for, then asks again; the chest-pain reply gets "Please see a doctor right now. If it is serious, call 108." and a Warning sign alert at the top of the Alerts card (also with caregiver view off); "band karo" ends the call with the goodbye, the Setup call card and the Alerts card show the stop, and Next slot rings nothing until Reset.</expected>
      <why_human>Saaras on real speech, the understanding fallback and Hindi need the developer's key and voice; executors make no live Sarvam calls.</why_human>
    </human-check>
    <human-check>
      <test>Silence and fallbacks: on a dose call stay silent after Nadi's question; then deny the microphone permission in Chrome's site settings and reload; then run with no key (`SARVAM_API_KEY= docker compose up --build`) and answer a dose call.</test>
      <expected>Silence: after about 7 s Nadi asks again (and again, with the tap hint), then the card shows "Mic paused — hold to talk or tap" and nothing is recorded as taken. Denied: the mic reads "Mic off" and the taps work. No key: the phone never listens by itself; holding the mic says voice is not available in demo mode; taps work. The setup call listens by itself the same way with a key.</expected>
      <why_human>Permission prompts, silence timing and demo-mode behaviour are browser states the source pins cannot exercise.</why_human>
    </human-check>
  </verify>
  <acceptance_criteria>
    - `grep -c "Mic paused" app/web/js/phone.js` [HEAD=0 EXPECT>=1]; `grep -c "Mic off" app/web/js/phone.js` [HEAD=0 EXPECT>=1]
    - tests/test_voice_loop_pages.py and tests/test_pages.py pass; the full suite passes
    - The three human checks are listed for the end-of-phase verification (human_verify_mode is end-of-phase)
  </acceptance_criteria>
  <done>The setup call and every dose call can be talked through without touching the phone, silence is only ever asked again, a denied mic or a missing key falls back to taps, and each turn's measured timing is visible to the judge.</done>
</task>

</tasks>

<threat_model>
## Trust Boundaries

| Boundary | Description |
|----------|-------------|
| browser microphone → recording | the phone now opens the mic without a press during a call |
| timing line → judges and the deck | measured numbers could be over-read as a claim |

## STRIDE Threat Register

| Threat ID | Category | Component | Severity | Disposition | Mitigation Plan |
|-----------|----------|-----------|----------|-------------|-----------------|
| T-03-33 | Information Disclosure | auto-listen (recording without a press) | medium | mitigate | listens only after the Answer tap, only on an active dose or setup call, only after Nadi's line ended, only with live STT; a visible "Listening…" state; the mic is released and the analyser stopped on every path; cancelled on tap, re-render and call end; pins in test_voice_loop_pages.py |
| T-03-34 | Denial of Service | an endless listen / re-ask loop on silence | low | mitigate | two quiet turns in a row (no-speech, voice_failed or an empty transcript) pause auto-listen for the call, with a pin in tests/test_voice_loop_pages.py; the server treats no_speech as unclear (taps pointed out from the second) |
| T-03-35 | Repudiation | latency numbers | low | mitigate | the line says "measured in this browser" and shows only measured values; no target is written in code or docs (D-P7) |
| T-03-SC | Tampering | npm/pip/cargo installs | high | accept | this plan installs no package (Web Audio is built into the browser) |
</threat_model>

<verification>
- `node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js` exits 0
- `bash scripts/test.sh -q` exits 0
- The three human checks above run at the end of the phase (Chrome, a real microphone, the developer's key)
</verification>

<success_criteria>
- D-P7: hands-free turn-taking on dose and setup calls with end-of-speech detection, a no-speech timeout that is never Taken, fallbacks kept, a Mic off state, and measured per-turn timing in Demo controls
</success_criteria>

## Artifacts this phase produces (plan 03-07)

| Kind | Name | Where |
|------|------|-------|
| option / export | startRecording endpoint { silenceMs, noSpeechMs, onSpeechEnd, onNoSpeech }; primeAudio() | app/web/js/recorder.js |
| JS | wireMic returns { listen }; handsFree, micOff, quietTurns, cancelListening; doseVoice / setupVoice gain silence(); CustomEvent nadi:turn-timing | app/web/js/phone.js |
| JS | "Last voice turn" line #turn-timing in Demo controls | app/web/js/header.js |
| tests | tests/test_voice_loop_pages.py | new |

<output>
Create `.planning/phases/03-reminder-calls-alerts/03-07-SUMMARY.md` when done. Record for Phase 4's claims table: hands-free turn-taking on dose and setup calls (simulated phone in the browser, Saaras REST, no streaming, no real telephony); any latency figure in the deck must come from a measured run of the Demo controls line, with the device and network stated.
</output>
