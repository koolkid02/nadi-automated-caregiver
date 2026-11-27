---
phase: 01-skeleton-demo-mode
plan: 05
subsystem: voice
tags: [bulbul, saaras, tts, stt, mediarecorder, fastapi, httpx, probe, audio-cache]

requires:
  - phase: 01-01
    provides: "Settings (nadi_enable_probe, has_sarvam_key), Clock, scripts/test.sh, router auto-discovery"
  - phase: 01-03
    provides: "SarvamClient, write_probe_block, probe_docai pattern, phrases_{en,hi}.json, load_reference_data"
provides:
  - "speech_key: first 16 hex of sha256(model|speaker|lang_code|pace|text), the name of every committed and cached mp3"
  - "resolve_audio_url: committed mp3, else cached live Bulbul, else live synthesis (15 s timeout, atomic cache write), else None for browser speechSynthesis"
  - "GET /audio/{key}.mp3 (strict ^[0-9a-f]{16}\\.mp3$, immutable cache headers)"
  - "SarvamTTS and SarvamSTT clients (Bulbul /text-to-speech, Saaras v4 /speech-to-text codemix + keyterms)"
  - "scripts/probes/probe_tts.py (Bulbul speaker audition) and scripts/pregen_audio.py (pins speakers, writes data/audio + manifest.json)"
  - "/probe page, recorder.js (webm/opus, ogg/opus, mp4 ladder, 15 s cap) and the per-browser GO/FALLBACK report"
affects: [01-06, 01-07]

actuals:
  tokens: 19300
  tasks: 3
  commits: 5
plan_head_before: df0efcda104d555f301378fdfb708bab832393bf
plan_head_after: 3f7cb10fa8b02155fcd4c403a95592a3e45b206e

tech-stack:
  added: []
  patterns:
    - "Audio is addressed by content: a key over model, speaker, language, pace and text means a changed phrase or voice can never play stale audio"
    - "Dev-only endpoints are all gated by NADI_ENABLE_PROBE (403 with a start hint), size-capped before the body is parsed, and call-capped per process"
    - "Probe scripts take main(argv, *, transport=None) so tests drive them with httpx.MockTransport and never touch the network"
    - "recorder.js is a plain ES module shared by /probe now and the phone in 01-07"

key-files:
  created:
    - app/voice.py
    - data/voice.json
    - app/providers/sarvam/tts.py
    - app/providers/sarvam/stt.py
    - app/speech.py
    - app/api/audio.py
    - app/api/probe.py
    - scripts/probes/probe_tts.py
    - scripts/pregen_audio.py
    - app/web/probe.html
    - app/web/js/probe.js
    - app/web/js/recorder.js
    - tests/test_speech.py
    - tests/test_tts_probe.py
    - tests/test_stt_probe.py
  modified: []

key-decisions:
  - "pregen_audio pins voice.json (pinned true, pinned_at) only after every phrase generated, so a mistyped or rejected speaker name is never pinned; a failure exits 1 and says so in the probe:voice block"
  - "The probe's GET endpoints (results, report.md) are gated by the same flag as the POST; only the /probe page itself is always served so it can show the 'Probe is off' message"
  - "Upload cap is enforced from the declared Content-Length before the multipart body is parsed (413 above 2 MB plus 64 KB framing), then again on a bounded read of the file part; a missing Content-Length is 411"
  - "The per-process 60-call counter lives on app.state so each app instance counts separately (one instance per process in production)"
  - "report.md names every browser family; ones never tried read NOT TESTED, and a family whose tries all had no key reads FALLBACK with a note to rerun with a key"

patterns-established:
  - "Test-first for scripts: the RED commit carries inert stubs (main returns 99 / empty router) so tests fail on behavior, not on ImportError"

requirements-completed: []

coverage:
  - id: D1
    description: "A spoken line resolves to a committed mp3, a cached live Bulbul mp3, or null for the browser-voice fallback, keyed so voice or text changes never play stale audio"
    requirement: "CALL-01"
    verification:
      - kind: unit
        ref: "tests/test_speech.py"
        status: pass
    human_judgment: false
  - id: D2
    description: "GET /audio/{name} serves audio/mpeg only for 16-hex .mp3 names and 404s traversal attempts"
    requirement: "CALL-01"
    verification:
      - kind: unit
        ref: "tests/test_speech.py#test_audio_route_rejects_names_that_are_not_keys"
        status: pass
    human_judgment: false
  - id: D3
    description: "Bulbul audition and pre-generation scripts (pin speakers, manifest, idempotent, dry-run without a key, key never printed)"
    requirement: "CALL-01"
    verification:
      - kind: unit
        ref: "tests/test_tts_probe.py"
        status: pass
      - kind: other
        ref: "SARVAM_API_KEY= bash scripts/probes/run.sh scripts/pregen_audio.py --dry-run (listed 4 keys, exit 0)"
        status: pass
    human_judgment: false
  - id: D4
    description: "/api/probe/stt gate, caps and Saaras request shape, plus the per-browser GO/FALLBACK report"
    requirement: "CALL-01"
    verification:
      - kind: unit
        ref: "tests/test_stt_probe.py"
        status: pass
    human_judgment: false
  - id: D5
    description: "Hold-to-talk recording on the /probe page in real browsers (permission prompt, MediaRecorder format, 15 s cap, countdown)"
    requirement: "CALL-01"
    verification:
      - kind: other
        ref: "node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js"
        status: pass
    human_judgment: true
    rationale: "Microphone permission and MediaRecorder behaviour need a real browser and a real voice; only syntax and the server side were checked here"
  - id: D6
    description: "Bulbul speaker choice for en-IN and hi-IN and the committed demo audio"
    requirement: "CALL-01"
    verification: []
    human_judgment: true
    rationale: "Choosing a voice needs ears and the developer's key; the audition and pre-generation runs belong to plan 01-07"

duration: 8 min
completed: 2026-11-28
status: complete
---

# Phase 1 Plan 05: Voice Kit Summary

**Spoken lines resolve to a committed or cached Bulbul mp3 (else browser voice) by a content key, with a Bulbul audition script, a demo-audio pre-generation script, and a flag-gated /probe page that records in the browser and posts to Saaras.**

## What was built

**Task 1, tracer (1934be6).** `app/voice.py` holds `LANG_CODES`, `VoiceConfig` and `speech_key`. `data/voice.json` carries the pre-audition defaults (bulbul:v3, pace 0.9, mp3, en priya, hi ritu, candidates priya/kavitha/shubh and ritu/kavitha/shubh, `pinned: false`). `SarvamTTS.synthesize` posts `{text, language_code, speaker, model, pace, output_audio_codec}` (no `enable_preprocessing`, no `target_language_code`), concatenates every base64 item in `audios`, refuses over 2500 characters, and treats an empty response as an error. `resolve_audio_url` returns the committed file's URL, else the cached one, else synthesises under a 15 s timeout and writes the cache with a temp file plus `os.replace`; SarvamError, httpx errors, ValueError and timeouts log only `tts failed status=...` (never the text) and return None. `GET /audio/{name}` accepts only `[0-9a-f]{16}\.mp3` (fullmatch) from `data/audio` or `data/runtime/tts_cache`.

**Task 2, TDD (ee02bac RED, 4b52863 GREEN).** `probe_tts.py` speaks the test-call line and a brand sentence for 3 candidate speakers per language, saves `{lang}_{speaker}_{n}.mp3` under `scripts/probes/out/tts/`, records status, latency and bytes in a `probe:tts` block, records a rejected speaker with Bulbul's own message and carries on. `pregen_audio.py` pins the chosen speakers, writes `data/audio/{key}.mp3` for every phrase without a `{` slot in both languages (currently 4), rebuilds `manifest.json`, reports unreferenced mp3s as "stale (safe to delete)", skips existing files unless `--force`, and `--dry-run` lists keys with no key and no request. Both exit 2 with "SARVAM_API_KEY is not set" when the key is missing and print only "Sarvam key present: yes|no".

**Task 3, TDD (d989d6a RED, 3f7cb10 GREEN).** `SarvamSTT.transcribe` posts multipart `file`, `model=saaras:v4`, `mode=codemix`, `language_code`, and `keyterms` as one JSON array field (max 50 terms, 64 characters each, ValueError otherwise); the codecs parameter is stripped from the content type. `/api/probe/stt` returns 403 when the flag is off, 429 after 60 calls, 413 above 2 MB, `no_key` with format info only when no key is present, and logs metadata and transcript (never audio bytes) to `data/runtime/probes/stt.jsonl`. `report.md` gives a table plus GO or FALLBACK per browser family. `recorder.js` implements the webm/opus, ogg/opus, mp4 ladder with a 15 s cap; `probe.js` is the hold-to-talk page using `createElement`/`textContent` only.

## Verification

- `bash scripts/test.sh`: **201 passed** (136 at dispatch, plus 24 speech, 16 TTS probe, 25 STT probe).
- `node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js`: exit 0.
- `SARVAM_API_KEY= bash scripts/probes/run.sh scripts/pregen_audio.py --dry-run`: listed the 4 phrase keys, exit 0, nothing written.
- `bash scripts/smoke.sh`: SMOKE OK.
- Container check (separate compose project, probe flag on, no key): `/probe` 200, POST returned `no_key` with format info, `report.md` rendered, unknown audio key 404, `recorder.js` served. Project torn down.
- All acceptance greps met (language_code 1, target_language_code 0, bulbul:v3 1, def speech_key 1, audio/mpeg 1, write_probe_block 2, manifest.json 2, --dry-run 2, 16 tests in test_tts_probe, saaras:v4 2, codemix 2, audio/webm;codecs=opus 1, 15000 2, NADI_ENABLE_PROBE=true 2, innerHTML 0).
- No live Sarvam call was made; every test and check ran with an empty key or a fake `test-key-123` against `httpx.MockTransport`.

## TDD notes

RED evidence is pytest output, not a format `check tdd-red-evidence` supports, and `workflow.tdd_mode` is off, so the classifier was not run. Semantic assessment: Task 2 RED had 16 of 16 tests failing on `assert ... == 0`/`== 2` against stubs returning 99; Task 3 RED had 25 of 25 failing against an empty router and an inert `SarvamSTT`, each on the planned behavior (403/413/429, request shape, report text, keyterm limits), some surfacing as a consequence (KeyError on a 404 body, IndexError on an empty request list) rather than a direct assert. Stubs were committed with the RED tests so collection did not fail on ImportError. Each TDD task has its `test(01-05)` commit before its `feat(01-05)` commit; no REFACTOR commits were needed.

## Requirements

- **CALL-01: left pending on purpose.** The speech path, recorder and probe tooling exist and are tested, but the requirement ("patient replies by voice or tap") is only met when plan 01-07 wires the audio into the call, adds the phone's hold-to-talk reply, and the developer runs the audition, pre-generation and browser probes with the real key. 01-05 supplies the pieces, not the end-to-end behaviour.

## Deviations from Plan

None - plan executed exactly as written, with these small in-scope additions and choices (no Rule 1-4 fixes were needed):

- `pregen_audio` pins voice.json only after a clean run (see key-decisions); the plan said to pin when a speaker option is given.
- `probe_tts` also takes `--data-dir` (default `data`) so tests can run on a temp copy; `pregen_audio` already had it.
- `/api/probe/stt` returns 415 for an audio type outside webm, ogg, mp4/m4a and wav, and 411 without a Content-Length. Both are part of keeping the upload bounded (T-01-18) and are covered by tests where behaviour is observable (415).
- `app/speech.py` exposes `write_audio_atomic` (not underscore-private) because `pregen_audio.py` reuses it.

## Human check still owed

Task 3's `human-check` was not performed (needs a real browser and voice): `NADI_ENABLE_PROBE=true docker compose up --build`, open http://localhost:8000/probe in Chrome, hold the mic button, read the sentence, release. Expect the countdown from 15, then a row with audio/webm, a size in KB, the duration, and either a transcript (key present) or `no_key`; recording stops by itself at 15 s. Plan 01-07 runs this on the three browsers and copies `report.md` into 01-PROBES.md.

## Known Stubs

None. `data/audio/` does not exist yet by design: the committed mp3s come from the developer's `pregen_audio.py` run in plan 01-07, and until then every line falls back to browser speechSynthesis.

## Issues / notes for later plans

- Plan 01-07 must create a `SarvamTTS` (when `has_sarvam_key`) and pass it to `resolve_audio_url` as `tts`, else it stays None and only committed or cached files are used. `load_voice_config(settings.nadi_data_dir)` supplies `voice`.
- Changing `data/voice.json` speakers, model or pace, or any phrase text, changes the keys: rerun `pregen_audio.py` and commit `data/audio/` after the audition.
- The probe call counter resets on process restart; the flag defaults to off in Compose and `.env.example`.
- Bulbul's valid speaker names are unverified against the live API (v3 speakers per language are undocumented); the audition run records Bulbul's own error listing the valid names if a candidate is rejected.

## Threat Flags

None beyond the plan's threat model. T-01-18 (flag, 2 MB, 60-call caps), T-01-19 (name allow-list, traversal 404s) and T-01-21 (shared client, key never printed or written, asserted in tests) are implemented and tested; T-01-20 accepted as planned.

## Self-Check: PASSED

- Files exist: all 15 files in key-files.created.
- Commits exist: 1934be6, ee02bac, 4b52863, d989d6a, 3f7cb10.
- TDD gate: `test(01-05)` commits (ee02bac, d989d6a) precede their `feat(01-05)` commits (4b52863, 3f7cb10).
- `bash scripts/test.sh`: 201 passed; check_js exit 0; dry-run exit 0; SMOKE OK.
