---
phase: 01-skeleton-demo-mode
plan: 07
subsystem: providers-voice
tags: [provider-registry, bulbul, committed-audio, voice-reply, saaras, probes, fresh-clone, demo-mode, fastapi, vanilla-js]

requires:
  - phase: 01-04
    provides: "Call lifecycle (tick, answer, reply, turns) and the phone card"
  - phase: 01-05
    provides: "Bulbul/Saaras clients, resolve_audio_url, recorder.js, probe tooling, pregen_audio.py"
  - phase: 01-06
    provides: "RecordedVisionProvider and the sample viewer"
provides:
  - "app/providers: five capability Protocols, demo and Sarvam adapters, build_providers as the only live-vs-demo switch"
  - "Answer, tap reply and phone state carry Say.audio_url (committed or live-cached Bulbul audio)"
  - "POST /api/calls/{id}/reply-voice: in-memory audio, transcript shown but never stored"
  - "Hold-to-talk mic on the phone card with half-duplex and secure-context handling"
  - "Pinned voice (bulbul:v3, en priya, hi ritu, pace 0.9) and four committed demo mp3s with manifest.json"
  - "01-PROBES.md with the Bulbul decision (GO) and honest not-run records for Document AI and Saaras"
  - "scripts/fresh_clone_smoke.sh: a fresh clone with no keys runs the Phase 1 path (FRESH CLONE OK)"
affects: [02-confirmation, 03-dose-calls]

actuals:
  tokens: 18400
  tasks: 3
  commits: 5
plan_head_before: de8b5f7ee73121a59598c74939d6535aa22829b3
plan_head_after: 3ce4f4f0fb70bd0fdb7410bf89ad3e1ae3ee459f

coverage:
  - deliverable: "Answer plays the committed Bulbul mp3 for a no-key judge (say[0].audio_url is /audio/{key}.mp3), live Bulbul is synthesised once, cached and reused with a key, otherwise browser voice with captions"
    verification:
      - {kind: test, ref: "tests/test_call_voice.py#test_answer_carries_the_committed_audio_url", status: pass}
      - {kind: test, ref: "tests/test_call_voice.py#test_answer_has_no_audio_url_without_the_committed_file", status: pass}
      - {kind: test, ref: "tests/test_call_voice.py#test_live_tts_is_synthesised_once_then_served_from_the_cache", status: pass}
      - {kind: script, ref: "scripts/fresh_clone_smoke.sh (audio_url starts /audio/, GET is 200 audio/mpeg)", status: pass}
    human_judgment: true
    rationale: "That the browser actually plays the Bulbul voice the developer chose has not been heard in a browser by anyone"
  - deliverable: "Patient replies by holding the mic (15 s cap); demo mode shows 'Voice reply received', an STT key shows what Saaras heard; audio never written to disk"
    verification:
      - {kind: test, ref: "tests/test_call_voice.py#test_voice_reply_in_demo_mode_is_received_but_not_transcribed", status: pass}
      - {kind: test, ref: "tests/test_call_voice.py#test_voice_reply_shows_the_transcript_but_stores_no_text", status: pass}
      - {kind: test, ref: "tests/test_call_voice.py#test_voice_audio_is_never_written_to_disk", status: pass}
    human_judgment: true
    rationale: "Hold-to-talk was never exercised in a real browser: Chrome, Android and iPhone probe steps were skipped (not run)"
  - deliverable: "A voice reply is never recorded as a specific answer; an empty transcript is never shown as a reply"
    verification:
      - {kind: test, ref: "tests/test_call_voice.py#test_an_empty_transcript_is_never_shown_as_a_reply", status: pass}
      - {kind: test, ref: "tests/test_call_voice.py#test_a_failed_transcription_still_records_the_voice_reply_honestly", status: pass}
    human_judgment: false
  - deliverable: "build_providers is the only place that picks adapters; registry agrees with /api/capabilities (LLM the documented exception)"
    verification:
      - {kind: test, ref: "tests/test_providers.py#test_the_registry_agrees_with_the_capabilities_endpoint", status: pass}
      - {kind: test, ref: "tests/test_providers.py#test_the_llm_is_the_documented_exception", status: pass}
      - {kind: grep, ref: "has_sarvam_key used outside config, registry and probe: 0 modules", status: pass}
    human_judgment: false
  - deliverable: "Every Phase 1 phrase in English and Hindi has a committed mp3 whose key matches the pinned data/voice.json"
    verification:
      - {kind: test, ref: "tests/test_demo_assets.py#test_every_fixed_phrase_has_a_committed_mp3_named_by_the_pinned_voice", status: pass}
      - {kind: test, ref: "tests/test_demo_assets.py#test_the_manifest_describes_exactly_the_pinned_voice", status: pass}
    human_judgment: false
  - deliverable: "A fresh local clone with no .env runs docker compose up --build and the Phase 1 path works (demo badge, profile, time travel, ring, Answer with committed audio, tap reply, probe endpoint off)"
    verification:
      - {kind: script, ref: "scripts/fresh_clone_smoke.sh prints FRESH CLONE OK (run on HEAD 3ce4f4f)", status: pass}
    human_judgment: false
  - deliverable: "data/samples holds three EXIF-free photos and three recorded Document AI fixtures; the Setup viewer shows each next to its recorded cards (ROADMAP SC3)"
    verification:
      - {kind: test, ref: "tests/test_demo_assets.py#test_recorded_fixture_is_valid (3 params)", status: skipped}
      - {kind: test, ref: "tests/test_demo_assets.py#test_sample_photo_is_exif_free_and_at_most_2000_px (3 params)", status: skipped}
    human_judgment: true
    rationale: "NOT DELIVERED. The developer skipped probe steps 1-3, so no photos or fixtures exist. The tests are written and skip with the missing probe named; they switch on once the files are committed."
  - deliverable: "01-PROBES.md records a GO or FALLBACK for Document AI, Saaras on three browsers and Bulbul, plus the image size (ROADMAP SC5)"
    verification:
      - {kind: grep, ref: "01-PROBES.md: Bulbul GO with evidence; Build section (57 s, 720 MB)", status: pass}
    human_judgment: true
    rationale: "PARTIAL. Bulbul is decided (GO). Document AI and the three Saaras browsers are recorded as 'PENDING, not run yet'; no result was guessed."

tech-stack:
  added: []
  patterns:
    - "Capability Protocols with vendor variants chosen in exactly one function (build_providers); a guard grep keeps the key check out of every other module"
    - "Demo adapters and live adapters share one Protocol, so the routes never branch on live vs demo"
    - "Voice replies are acknowledged, not interpreted: stored as intent 'voice' with no text; the transcript is displayed once and dropped"

key-files:
  created:
    - app/providers/base.py
    - app/providers/demo.py
    - app/providers/registry.py
    - app/providers/sarvam/adapters.py
    - scripts/probes/report_stt.py
    - scripts/fresh_clone_smoke.sh
    - tests/test_providers.py
    - tests/test_call_voice.py
    - tests/test_demo_assets.py
    - tests/test_report_stt.py
    - data/audio/manifest.json
    - data/audio/77af8f950a90ade9.mp3
    - data/audio/a24bb39453f71e4e.mp3
    - data/audio/cd270b493e6ce9a0.mp3
    - data/audio/b91861e0c9149595.mp3
    - .planning/phases/01-skeleton-demo-mode/01-PROBES.md
  modified:
    - app/main.py
    - app/api/calls.py
    - app/api/demo.py
    - app/calls/orchestrator.py
    - app/web/js/phone.js
    - app/web/css/app.css
    - data/voice.json
    - scripts/pregen_audio.py
    - tests/test_calls_api.py
    - tests/test_speech.py
    - tests/test_tts_probe.py

key-decisions:
  - "TTS providers expose live: bool; tick uses it to warm the cache for the opening line only when a live Bulbul adapter exists"
  - "tick takes optional providers and ref arguments; without them it still publishes call.incoming itself, so the 01-04 tick tests are unchanged"
  - "The 'Sarvam key present' startup log moved from main.py into registry.log_providers so no module outside config, registry and probe reads the key"
  - "reply-voice checks Content-Length (411 if absent, 413 over 2 MB + framing) before parsing, then re-checks the bytes read; the call is checked for state before the body is parsed"
  - "A voice reply whose transcription fails or is empty is still recorded as intent 'voice' with intent_source 'none' and no text"
  - "voice.json is read once when the providers are built, so the app must be restarted after pregen_audio.py pins new voices"

patterns-established:
  - "Skip-with-reason asset tests: fixture and photo checks run whenever the files exist and pytest.skip naming the missing probe otherwise"
  - "fresh_clone_smoke.sh adapts its sample checks to whether fixtures are committed (has_image/has_fixture and recorded label, or status missing)"

requirements-completed: [INFRA-01]

duration: n/a (two sessions with a checkpoint between)
completed: 2026-11-28
status: complete
---

# Phase 1 Plan 07: Provider Registry, Bulbul Voice and the Probe Record Summary

**One registry now picks live or demo adapters for vision, speech-to-text, text-to-speech, LLM and telephony; Answer plays the developer-chosen Bulbul voice (priya, ritu) from committed mp3s with no key; the patient can reply by holding the mic; and a fresh clone with no keys runs the whole Phase 1 path.**

**This plan is not fully done.** RX-03 and CALL-01 stay pending in REQUIREMENTS.md. The developer skipped the sample, Document AI and phone-microphone steps of the Day-1 probe session, so there are no sample photos, no recorded fixtures and no real-browser microphone results yet. Everything that does not depend on those is built, tested and verified.

## What you do next

Run these when you have time, in this order. Each one switches on code and tests that are already written.

1. **Make the three samples (probe step 1).** Print `data/samples/printable_printed.html`; write the neat and messy ones by hand from `data/samples/SAMPLE_SCRIPTS.md` (fictional only). Photograph each in good light and save as JPEG to `data/samples/raw/printed.jpg`, `neat.jpg`, `messy.jpg`. On iPhone first set Settings, Camera, Formats, Most Compatible. The raw folder is gitignored.
2. **Strip the photos (step 2).** `bash scripts/probes/run.sh scripts/prepare_samples.py` writes `data/samples/{printed,neat,messy}.jpg` without EXIF.
3. **Record Document AI (step 3).** `bash scripts/probes/run.sh scripts/probes/probe_docai.py` records `data/samples/fixtures/*.json` and replaces the probe:docai block in 01-PROBES.md. If the block says FALLBACK because an upload or the schema was rejected, run it again with `--upload zip` or `--schema flat`. If a sample still fails after that, tell Claude: the plan says to keep the recorded error, create no output, and choose a fallback vision provider with you.
4. **Test the microphone on three browsers (step 6).**
   - `NADI_ENABLE_PROBE=true docker compose up --build`, then open http://localhost:8000/probe in Chrome on the laptop and record two English and two Hindi tries.
   - For phones: `brew install cloudflared` (once), then `cloudflared tunnel --url http://localhost:8000`. Open the printed https address plus `/probe` on an Android phone in Chrome and on an iPhone in Safari, two tries each. Keep only fictional data in the app while the tunnel is up.
   - Press Ctrl-C to stop the tunnel and restart the app without `NADI_ENABLE_PROBE`.
   - Then `bash scripts/probes/run.sh scripts/probes/report_stt.py` rewrites the probe:stt block.
5. **Update the record and commit.** Edit the "## Decisions" table at the top of 01-PROBES.md (Document AI and the three Saaras rows currently read "PENDING, not run yet"), then commit `data/samples/*.jpg`, `data/samples/fixtures/*.json` and 01-PROBES.md.
6. **Check it.** `bash scripts/test.sh` (the six skipped asset tests should now run and pass), then `bash scripts/fresh_clone_smoke.sh` (it now also verifies `has_image`, `has_fixture` and the "Recorded Sarvam Document AI output" label). Then mark RX-03 and CALL-01 complete once the recorded cards look right next to the photos and holding the mic works.
7. **Listen once.** Run `SARVAM_API_KEY= docker compose up --build` (forces demo mode even though `.env` has a key), open http://localhost:8000/setup, save a profile with call consent, press Next slot and Answer in English and in Hindi. You should hear the Bulbul voice you chose (not the browser voice) with captions; holding the mic should show "Voice reply received".

After Phase 1, switch `.planning/config.json` `"mode"` from `"yolo"` to `"interactive"` (see STATE.md).

## Accomplishments

- **Task 1 (tracer, aec5212).** Capability Protocols and `Providers`; demo adapters (`NoSTT`, `CommittedAudioTTS`, `NullLLM`, `BrowserPhone`); Sarvam adapters (Document AI, Saaras in codemix, Bulbul); `build_providers` as the single switch (empty key gives recorded vision, no STT, committed-audio TTS, null LLM, browser phone; a key gives the Sarvam trio). `tick` rings through `providers.telephony.place_call` and warms live TTS for the opening line. Answer, tap reply and phone state fill `audio_url`. `POST /api/calls/{id}/reply-voice` takes audio in memory (2 MB cap, 411/413/409/415/422 handled), stores a patient turn with intent `voice` and no text. `phone.js` plays audio in order to the end, falls back to the browser voice, adds the hold-to-talk mic (disabled while Nadi speaks) and the "Voice needs localhost or HTTPS" hint. Tracer gate: automated verify (full suite, smoke, JS check) re-run end to end before continuing.
- **Pinned voice and demo audio (done by the developer and the orchestrator, committed in 9831814).** The Bulbul audition returned 12 of 12 clips ok; the developer listened and chose en priya, hi ritu (bulbul:v3, pace 0.9). `pregen_audio.py` generated four mp3s (test_call and test_call_end, English and Hindi), `voice.json` is pinned. The orchestrator's fix 3f1f026 made `pregen_audio.py` pin even when the chosen speakers equal the defaults.
- **Task 3 (done for everything that exists).** `report_stt.py` writes the probe:stt block and treats a missing log as "not run". 01-PROBES.md has the Decisions table, a Build section and an honest not-run block for Document AI. `tests/test_demo_assets.py` checks the pinned voice, the phrase mp3s against the pinned voice, the manifest, and the absence of credential strings; fixture and photo checks skip with the missing probe named. `scripts/fresh_clone_smoke.sh` clones HEAD, runs Compose project `nadi-fresh` with no key and walks the path.

## Task Commits

1. Task 1 (tracer): aec5212 `feat(01-07): provider registry, Bulbul audio on Answer and hold-to-talk voice reply`
2. Task 2 (checkpoint, partly done by the developer): bug fix by the orchestrator 3f1f026 `fix(01-07): pin voices when the chosen speakers equal the defaults`
3. Task 3: 9831814 `feat(01-07): commit pinned Bulbul voices, demo audio and the probe record`, 377d9f6 `feat(01-07): demo asset tests, STT report script and fresh-clone smoke`, 3ce4f4f `test(01-07): voice-config tests start from the unpinned state now that voice.json is committed pinned`

## Verification

- `bash scripts/test.sh`: 276 passed, 6 skipped (the three fixture and three photo checks, each naming the probe to run). 240 passed at dispatch.
- `bash scripts/smoke.sh`: SMOKE OK (after Task 1).
- `node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js`: exit 0.
- `bash scripts/fresh_clone_smoke.sh`: FRESH CLONE OK on HEAD 3ce4f4f. Checked in the clone: no key value or credential header name in tracked files; four demo modes and the demo title; demo badge; three samples listed and `/api/samples/printed` reports `"status":"missing"` (fixtures not recorded); profile with consent; time travel rings; Answer returns `/audio/...` and a GET of it is 200 `audio/mpeg`; tap reply ends the call; `POST /api/probe/stt` returns 403. The `nadi-fresh` containers and volume were removed.
- Acceptance greps: `def build_providers` 1; modules outside config, registry and probe that use `has_sarvam_key` 0; `reply-voice` in calls.py 1 and phone.js 2; "Voice needs localhost or HTTPS" 1; `innerHTML` 0; `probe:docai:start` 1, `probe:stt:start` 1, `## Decisions` 1 in 01-PROBES.md; `"pinned": true` in voice.json (the file is pretty-printed with `"pinned": true` once); `git grep -nE 'SARVAM_API_KEY=[A-Za-z0-9]'` finds nothing.
- Not met (skipped by the developer): `git ls-files --error-unmatch data/samples/fixtures/{printed,neat,messy}.json` (no fixtures exist).
- Not run: the plan's Task 3 human-check (listen to Answer in English and Hindi, hold the mic). See Deferred Issues.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 3 - Blocking] `tick` needed reference data to prefetch the opening line**
- **Found during:** Task 1
- **Issue:** The plan has `tick` warm the test_call audio when TTS is live, but `tick` has no access to the phrase text.
- **Fix:** Optional `providers` and `ref` arguments; the scheduler job and time travel pass both. Without them `tick` behaves exactly as in 01-04.
- **Files modified:** `app/calls/orchestrator.py`, `app/main.py`, `app/api/demo.py`
- **Commit:** aec5212

**2. [Rule 3 - Blocking] The key check had to leave main.py for the guard grep to pass**
- **Found during:** Task 1
- **Issue:** `app/main.py` logged key presence through `has_sarvam_key`, which the plan's guard (no module besides config, registry and probe may read the key) forbids.
- **Fix:** The log moved to `registry.log_providers`, which also logs the chosen provider names. Presence only, never the value.
- **Files modified:** `app/main.py`, `app/providers/registry.py`
- **Commit:** aec5212

**3. [Rule 1 - Bug] Committing a pinned voice.json broke two older tests**
- **Found during:** Task 3
- **Issue:** `test_voice_config_defaults_match_the_plan` and `test_dry_run_does_not_pin_the_speakers` copied the real `data/voice.json` and assumed it was never pinned. I committed Task 3's assets before re-running the full suite, so those two commits briefly had a red suite.
- **Fix:** The TTS probe fixture resets the copied voice config to the never-pinned state; the speech test now asserts `pinned_at` is set exactly when pinned.
- **Files modified:** `tests/test_tts_probe.py`, `tests/test_speech.py`
- **Commit:** 3ce4f4f

**4. [Plan scope change at the user's direction] Task 3 adapted to skipped probe steps**
- The plan assumes steps 1-3 and 6 ran. They were skipped, so: no photos, fixtures or STT results were created or invented; 01-PROBES.md records Document AI and Saaras as "not run (skipped by user, to run later)" with PENDING decisions; `report_stt.py` handles a missing log; the fixture and photo tests skip with a named reason; `fresh_clone_smoke.sh` checks `status: missing` when fixtures are absent and `has_image`, `has_fixture` and the recorded label when they are committed.

**Total deviations:** 3 auto-fixed (1 Rule 1, 2 Rule 3) and 1 scope change. **Impact:** none on behaviour beyond what the plan specified, except that the sample and microphone deliverables are pending.

## Known Stubs

None in code. Pending content, not a stub: the three sample tiles on the Setup page say "Recorded output not available yet" until the developer records the fixtures (stated plainly in the UI, no data is faked).

## Deferred Issues

- **RX-03 pending:** no sample photos or recorded fixtures (probe steps 1-3).
- **CALL-01 pending:** the hold-to-talk voice reply has only been tested against a mock transport and the unit suite; it has not been tried in Chrome, Android Chrome or iPhone Safari. The MediaRecorder format ladder and Saaras acceptance of webm, ogg and mp4 remain unverified (probe step 6).
- **Human-check not done:** Answer audio and mic in a real browser (Task 3 human-check). Logged in `.planning/WINDOWS.md`.
- **Document AI output shape and per-field confidence are still unverified** against the live API; `app/samples.py` accepts nested, dotted and flat shapes and shows "confidence not given" otherwise.
- **Uploads over 1 MB:** Starlette spools multipart bodies above 1 MB to a temporary file. The 2 MB cap and the Content-Length gate bound this and the bytes are never kept, but "never written to disk" is exact only for recordings under 1 MB (a 15 s recording is far smaller). Noted for honesty in the threat model.
- `voice.json` is read at provider build time: restart the app after re-pinning voices.
- Starlette `TestClient` httpx deprecation warning (carried over, out of scope).

## Threat Flags

None beyond the plan's threat model. Mitigations done: T-01-25 (audio read in memory with a 2 MB cap, never stored; transcript not stored; tested including a scan of the temp tree for the audio bytes), T-01-26 (tests and the fresh-clone script assert no credential header name or key value in committed demo files; no fixtures yet), T-01-27 (the probe endpoint is 403 by default, asserted in the fresh-clone smoke; the tunnel step is still pending), T-01-28 (registry guard grep, LLM stays null), T-01-SC (no packages added).

## Self-Check: PASSED

- Files exist: app/providers/base.py, demo.py, registry.py, app/providers/sarvam/adapters.py, scripts/probes/report_stt.py, scripts/fresh_clone_smoke.sh, tests/test_providers.py, test_call_voice.py, test_demo_assets.py, test_report_stt.py, data/audio/manifest.json and the four mp3s, 01-PROBES.md.
- Commits aec5212, 3f1f026, 9831814, 377d9f6 and 3ce4f4f are ancestors of HEAD.
- `bash scripts/test.sh`: 276 passed, 6 skipped. `bash scripts/fresh_clone_smoke.sh` printed FRESH CLONE OK.
