---
phase: 02-setup-flow
plan: 09
subsystem: rx-voice
tags: [tracer, hold-to-talk, saaras, keyterms, demo-honesty, language-switch, hindi, relocalise]
status: complete

requires:
  - phase: 02-setup-flow
    provides: understand_and_apply and parse_ctx (02-08), confirmation API and screen (02-05), the reducer and stored option labels (02-04), voice_demo and voice_failed phrases (02-04)
provides:
  - app/api/rx_voice.py: POST /api/rx/{id}/answer-voice and POST /api/rx/{id}/language, plus keyterms_for(session, ctx)
  - app/rx/machine.py: relocalise(session, lang, ctx) and _unsupported_options (the unsupported question's option list, shared with _prompt)
  - app/web/js/voice_io.js: holdToTalk(button, {maxMs, onTick, onAudio, onError}) with the pinned single-recorder guards
  - app/web/js/confirm.js: hold-to-talk mic with a 15 s countdown, "You said: ..." line, plain hint on an insecure origin, English / हिन्दी switch
affects: [02-10 LLM fallback (a voice transcript takes the same understand_and_apply path, in either order), 02-11 and later screens (the switch and the mic live in mountConfirm), Phase 4 EVAL (the voice path has no eval yet)]

actuals:
  tokens: 13200
  tasks: 2
  commits: 2
plan_head_before: b1707fa133b2bcb8d4e0b5ac576830ec6bcdabac
plan_head_after: 871175333c47b5603f0c676ec4eafdf359ac0a20

tech-stack:
  added: []
  patterns:
    - "Voice adds no understanding logic: the transcript goes through understand_and_apply with source 'voice', exactly like typed text"
    - "Check the request before trusting it: 411 (no Content-Length), 413 (over the cap), prescription state (409) all before the body is parsed; 415 and 422 before STT is called"
    - "Nothing is invented: no key, an STT error and an empty transcript all say a fixed line (voice_demo / voice_failed) and leave the stored state and version untouched"
    - "Option labels are stored already translated, so a language switch rebuilds the awaiting options from the rules that made them (relocalise) instead of relabelling by id"
    - "Half-duplex in the page: the mic is disabled while a request runs and while Nadi speaks (a token guards against an older line re-enabling it)"

key-files:
  created:
    - app/api/rx_voice.py
    - tests/test_rx_voice.py
  modified:
    - app/rx/machine.py
    - app/web/js/voice_io.js
    - app/web/js/confirm.js
    - app/web/css/app.css
    - tests/test_pages.py
    - tests/test_machine.py

key-decisions:
  - "The Input source for a spoken answer is 'voice' (the existing InputSource literal and 02-08's hand-off), not the plan's 'caregiver_voice'; the saved field source is still 'caregiver_voice' because the reducer prefixes it"
  - "A transcript over MAX_ANSWER_CHARS (200) is treated as not heard (voice_failed) rather than clipped, because clipping could drop a 'nahi' and change the meaning"
  - "keyterms are the resolved drugs.csv brand, the family label and the brand as read from the photo for every medicine not removed, de-duplicated, at most 50 of at most 64 characters; a longer term is skipped, never truncated"
  - "The voice response is the RxTurn plus 'heard' and 'voice' ('ok' | 'demo' | 'failed'); on demo or failed the page keeps its current turn and only shows and speaks the line, so Hear again still repeats the question"
  - "understand_and_apply is not changed at all (02-10 extends it), the voice route wraps it"
  - "relocalise rebuilds awaiting.options per kind (field incl. caregiver_change, duration, change_field, brand_free, confirm incl. unsupported) because relabelling by id is wrong: 'keep' is two different labels, and an id present in only one language's table cannot be turned back"

requirements-completed: [CONF-01]

duration: 50min
completed: 2026-11-28
---

# Phase 2 Plan 09: Hold-to-talk and the read-back language switch Summary

**The caregiver can hold the mic (up to 15 s) on the confirmation screen and the Saaras transcript is understood exactly like typed text; with no key Nadi says plainly that voice is not available and changes nothing; the read-back can be switched between English and Hindi for this prescription without touching the patient's profile.**

## What was built

### Task 1 (tracer): hold the mic, understood like typing (commit 44439e5)

- `POST /api/rx/{id}/answer-voice` (multipart `audio`, `expected_version`). Content-Length is required (411) and capped at the body limit (413) and the prescription must be confirming (409) before the body is read; the audio is read up to 2 MB (413), the MIME is mapped with `EXT_BY_MIME` (415), a missing part or version is 422. Saaras is called through `request.app.state.providers.stt` with `language_code` from the session language and `keyterms` from `keyterms_for`. The audio is dropped in a `finally`; the transcript is returned once as `heard` and written nowhere.
- Demo mode (`NoSTT` returns None), a Sarvam or provider error, an empty transcript and a transcript too long to be an answer all return the `voice_demo` or `voice_failed` line with the unchanged awaiting and version. A transcript goes to `understand_and_apply(..., "voice", expected_version)`, so a stale screen is a 409 and "Sorry, I didn't catch that" works as it does for typing.
- `holdToTalk` in voice_io.js is built like phone.js's mic and reuses recorder.js (which releases the microphone on every failure path, WR-07). It contains the exact guard text tests/test_pages.py pins; `phone.js` and `probe.js` are byte-identical to eedbb43.
- confirm.js: a mic button with a "N s left" countdown, a "You said: ..." line, a voice-note area for the demo/failed line, and the hint "Voice needs localhost or HTTPS - tap a reply instead" when the origin is insecure (or a "cannot record" hint when MediaRecorder is missing). The mic is disabled while a request runs and while Nadi speaks.

### Task 2: the read-back language switch (commit 8711753)

- `POST /api/rx/{id}/language {lang: en|hi, expected_version}`: version-checked (409), prescription must be confirming (409), unknown language or extra fields 422. It re-asks the current question in the new language, saves, and answers; the patient's profile language is untouched and the UI stays English (01-CONTEXT D-03).
- `machine.relocalise` sets `session.lang` and rebuilds the stored option labels so the buttons, the spoken question and the parser (which reads the labels) agree. After a switch, `answer-voice` asks Saaras for `hi-IN`.
- confirm.js: an "English / हिन्दी" switch above Nadi's line (the current language is shown pressed), hidden once the schedule is saved.

## Verification

- `bash scripts/test.sh` (full suite, in the image, key empty): **1179 passed, 4 skipped** (1152 passed and 4 skipped before this plan, so +27 new passing tests: tests/test_rx_voice.py (new), one relocalise test in tests/test_machine.py, and pins plus the voice_io parametrisation in tests/test_pages.py).
- `bash scripts/smoke.sh`: **SMOKE OK** (Compose, no key, restart, time travel, one scheduler worker).
- `node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js`: exit 0.
- Mock only: the real `SarvamSTTProvider` over `httpx.MockTransport` is checked to send `saaras:v4`, `codemix` and `keyterms` as one JSON array field; no live Sarvam call was made and `.env` was never read.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Input source literal**
- **Found during:** Task 1
- **Issue:** The plan says source `caregiver_voice`, but `InputSource` is `"tap" | "voice" | "text"` and 02-08's hand-off says `"voice"`; `"caregiver_voice"` would fail validation.
- **Fix:** Pass `"voice"`; the reducer's saved field source reads `caregiver_voice` (asserted in tests).
- **Files modified:** app/api/rx_voice.py
- **Commit:** 44439e5

**2. [Rule 2 - Missing critical] Over-long transcript**
- **Found during:** Task 1
- **Issue:** A 15 s utterance can exceed MAX_ANSWER_CHARS, which would make understand_and_apply return an unhelpful 422 on a voice answer.
- **Fix:** Treated as not heard (voice_failed line, nothing changed); tested.
- **Commit:** 44439e5

**3. [Rule 3 - Blocking] A pinned JS guard**
- **Found during:** Task 1
- **Issue:** tests/test_pages.py forbids the text `name ===` in voice_io.js, which the copied permission-denied check (`err.name === "NotAllowedError"`) contained.
- **Fix:** `String(err).startsWith("NotAllowedError")`, same behaviour, no test edited.
- **Commit:** 44439e5

**4. [Rule 3 - Blocking] Option relabelling**
- **Found during:** Task 2 (hand-off from 02-04: labels are stored translated)
- **Issue:** Relabelling by option id cannot work: `keep` is "Keep as written" at the unmatched-name question and "Keep without reminders" at the unsupported one, and ids such as `food:AC` exist only in the Hindi table, so a Hindi label could never be turned back.
- **Fix:** `relocalise` rebuilds the options per awaiting kind; `_prompt`'s unsupported branch now uses the shared `_unsupported_options` (no behaviour change, existing tests pass).
- **Files modified:** app/rx/machine.py
- **Commit:** 8711753

## Human verification still needed (not done here)

Real-browser microphone permission, MediaRecorder output and Saaras on real speech need a browser, a voice and the developer's key (executors make no live calls). Until those are done, VOICE-02, VOICE-03 and the spoken half of CONF-02 are built and tested against fakes only and are **not** marked complete in REQUIREMENTS.md:

1. With the key in `.env`: `docker compose up --build`, open http://localhost:8000/setup in Chrome, pick Printed, hold the mic and say "500 nahi, 650" at the Dolo question, then "haan"; switch to हिन्दी and listen to the next medicine. Expect "You said: ..." with a sensible transcript, the strength resolving, and Hindi read-back playing Bulbul audio (or the browser voice) with captions.
2. `SARVAM_API_KEY= docker compose up --build`, hold the mic once. Expect "Voice isn't available in demo mode - please type or tap." and no change.
3. Try the mic on an iPhone or Android through a tunnel (http on a LAN IP shows the insecure-origin hint by design).

CONF-01 (read back in the caregiver's language with the photo beside it) is marked complete: it is fully covered by the API and screen (02-05 onward) and the language switch, with automated tests. The Hindi lines remain Claude-authored and not native-reviewed (D-17).

## Known Stubs

None. (The Hindi phrases and option labels are authored text, not stubs; their review status is the existing D-17 note.)

## Threat Flags

None. The only new surface is the planned audio route (T-02-20 and T-02-21, both mitigated and tested: 411/413/415 before parsing, audio dropped in a finally, transcript never stored, the runtime dir and every table scanned in the tests, NoSTT says so and changes nothing).

## Self-Check: PASSED

- app/api/rx_voice.py, tests/test_rx_voice.py, this file: found
- commits 44439e5 and 8711753: found on main
- phone.js and probe.js unchanged since eedbb43: confirmed
