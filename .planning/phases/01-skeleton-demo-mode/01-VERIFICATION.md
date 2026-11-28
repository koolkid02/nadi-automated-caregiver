---
phase: 01-skeleton-demo-mode
verified: 2026-11-28T00:40:00Z
status: gaps_found
score: 9/12 must-haves verified
covered_files:
  - ".planning/phases/01-skeleton-demo-mode/01-01-PLAN.md"
  - ".planning/phases/01-skeleton-demo-mode/01-01-SUMMARY.md"
  - ".planning/phases/01-skeleton-demo-mode/01-02-PLAN.md"
  - ".planning/phases/01-skeleton-demo-mode/01-02-SUMMARY.md"
  - ".planning/phases/01-skeleton-demo-mode/01-03-PLAN.md"
  - ".planning/phases/01-skeleton-demo-mode/01-03-SUMMARY.md"
  - ".planning/phases/01-skeleton-demo-mode/01-04-PLAN.md"
  - ".planning/phases/01-skeleton-demo-mode/01-04-SUMMARY.md"
  - ".planning/phases/01-skeleton-demo-mode/01-05-PLAN.md"
  - ".planning/phases/01-skeleton-demo-mode/01-05-SUMMARY.md"
  - ".planning/phases/01-skeleton-demo-mode/01-06-PLAN.md"
  - ".planning/phases/01-skeleton-demo-mode/01-06-SUMMARY.md"
  - ".planning/phases/01-skeleton-demo-mode/01-07-PLAN.md"
  - ".planning/phases/01-skeleton-demo-mode/01-07-SUMMARY.md"
  - "Dockerfile"
  - "app/api/calls.py"
  - "app/api/demo.py"
  - "app/api/patient.py"
  - "app/api/samples.py"
  - "app/calls/orchestrator.py"
  - "app/calls/slots.py"
  - "app/config.py"
  - "app/main.py"
  - "app/providers/demo.py"
  - "app/providers/registry.py"
  - "app/samples.py"
  - "app/speech.py"
  - "app/web/js/header.js"
  - "app/web/js/phone.js"
  - "app/web/js/samples.js"
  - "app/web/js/setup.js"
  - "data/audio/manifest.json"
  - "data/voice.json"
  - "docker-compose.yml"
covered_digest: "v4:sha256:4147b1737a927f01b651d825343e18acacb5b08e5e4cd7e0ff4115cc16f9b314"
behavior_unverified: 0
overrides_applied: 0
gaps:
  - truth: "SC3: The caregiver can pick one of the 3 self-made sample prescriptions (printed, neat handwriting, messy) and see the photo next to its recorded extraction output"
    status: failed
    reason: "No sample photos and no recorded fixtures exist. data/samples/ holds only SAMPLE_SCRIPTS.md and printable_printed.html; data/samples/fixtures/ does not exist. GET /api/samples/{id} returns status 'missing' ('Recorded output not available yet') and GET /api/samples/{id}/image returns 404 for all three ids. The viewer code is built and tested, but a judge sees three empty tiles. Deferred by the developer, so RX-03 is not achieved."
    artifacts:
      - path: "data/samples/printed.jpg"
        issue: "missing (also neat.jpg, messy.jpg)"
      - path: "data/samples/fixtures/printed.json"
        issue: "missing (also neat.json, messy.json)"
    missing:
      - "Make data/samples/raw/{printed,neat,messy}.jpg from SAMPLE_SCRIPTS.md, run scripts/prepare_samples.py to produce data/samples/{id}.jpg"
      - "Run scripts/probes/probe_docai.py with a key to record data/samples/fixtures/{id}.json (provenance 'recorded'; errors kept as recorded)"
      - "Commit the photos and fixtures; the 6 skipped tests in tests/test_demo_assets.py then run"
  - truth: "SC5: Day-1 live probe results are saved in .planning/ with a go or fallback decision for each: Document AI on the 3 samples, Saaras on audio from Chrome desktop, Android Chrome, iPhone Safari, and Bulbul en/hi speakers"
    status: partial
    reason: "Only the Bulbul probe has a decision (GO: bulbul:v3, en priya, hi ritu, pace 0.9, 12 of 12 clips ok). 01-PROBES.md records Document AI and all three Saaras browsers as 'PENDING - not run yet'. This is honest (nothing guessed), but 2 of 3 required probes have no GO or FALLBACK decision, and the Phase 2 vision and STT adapters depend on those decisions."
    artifacts:
      - path: ".planning/phases/01-skeleton-demo-mode/01-PROBES.md"
        issue: "probe:docai and probe:stt blocks contain 'not run', no decision"
    missing:
      - "Run the Document AI probe on the 3 samples (needs the photos above) and record output shape, per-field confidence, latency, GO or FALLBACK"
      - "Run /probe (NADI_ENABLE_PROBE=true) on Chrome desktop, Android Chrome and iPhone Safari, then scripts/probes/report_stt.py, and record GO or FALLBACK per browser"
  - truth: "01-07: data/samples holds the three EXIF-free sample photos and data/samples/fixtures holds the three recorded Document AI fixtures; the Setup viewer shows each photo next to its recorded cards or recorded error"
    status: failed
    reason: "Same root cause as SC3: neither the photos nor the fixtures exist in the repo."
    artifacts:
      - path: "data/samples"
        issue: "no .jpg files, no fixtures/ directory"
    missing:
      - "See SC3 gap"
deferred: []
human_verification:
  - test: "01-01: Open http://localhost:8000 at 375x667 (devtools device mode). Check the empty form, fill it in with a Hindi name, save, reload, then `docker compose restart nadi` and reload."
    expected: "Meal times read 08:00 / 13:30 / 20:30 / 22:00 before the first save; both consent boxes start unchecked; an invalid phone shows an inline error under the phone field; every value is unchanged after reload and restart; the form fits 375 px with no sideways scroll."
    why_human: "Mobile layout and form feel cannot be checked by pytest or grep."
  - test: "01-02: With `docker compose up --build`, open /setup at 1280 px and at 375 px; open /dashboard and /phone; tap the Demo mode pill and press Escape."
    expected: "Laptop: form left, 'Patient's phone' card right on /setup and /dashboard. 375 px: no phone card on /setup, the Phone link opens it full screen. The popover lists Vision, Speech-to-text, Text-to-speech and LLM, each marked Demo with a detail line, and closes on Escape. Body text is at least 18 px and tap targets at least 48 px."
    why_human: "Visual layout, breakpoints and look-and-feel."
  - test: "01-04: Save a profile with both consents ticked. Press 'Next slot', tap Answer, listen, tap OK. Open /dashboard. Then untick call consent, save, press Next slot again. Finally press Reset."
    expected: "The phone card rings with 'Nadi is calling…'; Answer speaks and captions 'Hello, this is Nadi. This is a test call.'; OK shows 'Reply received: OK'; the header shows the shifted IST time and an offset tag with a Reset link; the dashboard lists the call as replied. With call consent off the clock moves and nothing rings, with the 'Save a patient profile with call consent' hint. Reset clears the offset and calls and keeps the profile."
    why_human: "Ringing, speech playback and the autoplay unlock happen in a real browser and must be heard and seen. Also resolves the judgment-tier INFRA-05 prohibition (offset tag always visible when the clock is shifted)."
  - test: "01-05: Start with NADI_ENABLE_PROBE=true, open /probe in Chrome on the laptop, hold the mic button, read the sentence, release."
    expected: "The countdown runs from 15; on release a row shows audio/webm, a size in KB, the duration, and the transcript (key present) or 'no_key'; recording stops by itself at 15 s."
    why_human: "Microphone permission and MediaRecorder behaviour need a real browser and a real voice."
  - test: "01-06: Once the sample photos and fixtures exist, open /setup at laptop width and at 375 px and pick each sample tile (a temporary hand-written fixture may be used to check layout first)."
    expected: "Three tiles; each shows its photo (tap to zoom, tap again to close) beside one card per medicine in prescription order with brand, strength, pattern, food, duration and a confidence indicator; the provenance line reads 'Recorded Sarvam Document AI output ...' (or 'Hand-written fixture (not recorded output)'); a missing field reads 'not read'."
    why_human: "Layout, zoom and readability of the cards need eyes; the recorded output must be judged against the photo."
  - test: "01-07: With `SARVAM_API_KEY= docker compose up --build` (no key, no probe flag), open /setup, save a profile with call consent, press Next slot and Answer once with English and once with Hindi, then hold the mic."
    expected: "On Answer you hear the pinned Bulbul voice (priya for English, ritu for Hindi), not the browser voice, with captions; holding the mic shows 'Voice reply received'; the mic is disabled while Nadi speaks; on a non-secure origin the hint 'Voice needs localhost or HTTPS - tap a reply instead' shows."
    why_human: "Only a person can confirm the audio is the chosen Bulbul voice and that the mic works. The Hindi line was never listened to in the app."
  - test: "Saaras mic probe on real browsers (Chrome desktop, Android Chrome via HTTPS tunnel, iPhone Safari via HTTPS tunnel), including a hold-to-talk reply on the phone page"
    expected: "Each browser's recording is accepted by Saaras with a transcript; if iPhone Safari fails, the FALLBACK (client-side 16 kHz WAV) is recorded in 01-PROBES.md."
    why_human: "Needs real devices, the developer's key and a human voice. Pending for CALL-01 (voice path)."
  - test: "Judgment-tier prohibition (non-authoritative): MUST NOT shift the app clock without the header showing the offset tag and shifted IST time on every page"
    expected: "On /setup, /dashboard and /phone after pressing Next slot, the header shows the IST time and the offset tag (e.g. '+3h 12m') with Reset."
    why_human: "Judgment tier. header.js has an #offset-tag element and shifted-state logic (lines 89-119), but no test drives the real DOM. Flagged unverified-prohibition, human review recommended."
---

# Phase 1: Skeleton + Demo Mode Verification Report

**Phase Goal:** A judge with no API keys runs one command and clicks through a working Nadi shell: demo badge, patient profile, a sample prescription, and a simulated phone that rings when time-travelled to the next meal slot
**Verified:** 2026-11-28T00:40:00Z
**Status:** gaps_found
**Re-verification:** No, initial verification

## Summary

The shell works: the no-key compose path, demo badge, profile persistence, time travel, ringing phone, Answer with committed Bulbul audio and tap reply are all backed by running code and passing tests. The phase goal names "a sample prescription", and that part is not delivered. The sample photos and recorded fixtures do not exist, so the sample viewer renders three empty tiles. That is a missing deliverable, not a stub: the viewer code is complete and honest about the absence. RX-03 is therefore not achieved, and Success Criterion 5 is only one-third complete. The developer deferred both on purpose and they are recorded here as not achieved.

## Goal Achievement

### Observable Truths

| #  | Truth | Status | Evidence |
|----|-------|--------|----------|
| 1  | SC1: no-`.env` `docker compose up` serves localhost:8000 titled "Nadi — demo mode", badge shows vision/STT/TTS/LLM each as demo, links to Setup, Phone, Dashboard | ✓ VERIFIED | `scripts/smoke.sh` re-run by me: SMOKE OK (healthy container, `/api/capabilities` has 4x `"mode":"demo"` and "demo mode", `GET /` has `id="mode-badge"`). `index.html` title and `<h1>` read "Nadi — demo mode"; `header.js` lines 13-15 hold the Setup/Phone/Dashboard links. The fresh-clone smoke was reported OK by the orchestrator. See Warnings for the "turns live with a key" clause. Visual check is in human_verification. |
| 2  | SC2: caregiver saves name, phone, English or Hindi, caregiver name and phone, meal times prefilled 8:00/13:30/20:30/22:00, two separate consents; still there after reload | ✓ VERIFIED (programmatic) | `tests/test_profile_api.py` passes (Devanagari round trip, `+91` normalisation, 422 on bad phone and meal order, defaults, consents separate and unchecked, `test_concurrent_saves_leave_one_row`). Smoke: profile survives `docker compose restart`. `schema.sql` has `CHECK (id = 1)`; `repo.py` upserts under `BEGIN IMMEDIATE`. 375 px layout is in human_verification. |
| 3  | SC3: caregiver picks one of 3 sample prescriptions and sees the photo next to its recorded extraction output | ✗ FAILED | `ls data/samples` shows only `SAMPLE_SCRIPTS.md` and `printable_printed.html`; `data/samples/fixtures/` does not exist. `/api/samples/{id}` returns status `missing` and `/image` returns 404 for every id. `app/samples.py`, `app/api/samples.py` and `samples.js` are real and wired, but there is nothing to show. |
| 4  | SC4: Next slot moves the clock to the next meal slot, the real scheduler picks it up, the phone rings, Answer speaks a test line, a tapped reply shows as received | ✓ VERIFIED (programmatic) | Smoke: `POST /api/demo/time-travel` returns `"rang":true`; `/api/phone/state` ringing; Answer returns the test line; tap reply returns `"ended":true`; log has "scheduler started". `main.py` registers one `IntervalTrigger(seconds=5)` job `tick` that calls the same `tick()` that `demo.py` calls directly (D-10: time travel runs `tick()` at once, not by waiting for the heartbeat). `tests/test_tick.py` and `tests/test_calls_api.py` cover one row per slot, grace window, no_answer after 30 s, decline, 409 on a lost end race. Browser rendering and audio are in human_verification. |
| 5  | SC5: probe results saved in `.planning/` with a go or fallback decision for each of Document AI, Saaras (3 browsers), Bulbul | ✗ FAILED (partial) | `01-PROBES.md`: Bulbul GO (bulbul:v3, en priya, hi ritu, pace 0.9, 12/12 clips ok, `data/voice.json` pinned). Document AI: "PENDING - not run yet". Saaras Chrome desktop, Android Chrome, iPhone Safari: "PENDING - not run yet". No decision exists for 2 of 3 probes. |
| 6  | 01-01: key empty, whitespace or placeholder resolves all capabilities to demo; key never in any response or log | ✓ VERIFIED | `tests/test_capabilities.py` (placeholder parametrised, `never_leaks_key`); `config.py` `PLACEHOLDER_KEYS` and `has_sarvam_key`. Orchestrator ran the full suite: 330 passed. |
| 7  | 01-01: concurrent profile saves never create a second row or a partial row (backstop tag) | ✓ VERIFIED | Backstop-tier truth, so presence alone was not accepted. `test_concurrent_saves_leave_one_row` runs two threads against the API and passes; DB constraint `CHECK (id = 1)` plus `BEGIN IMMEDIATE` back it. |
| 8  | 01-01 / PROF-03: two consents are separate booleans, start unchecked, either can be saved without the other | ✓ VERIFIED | `tests/test_profile_api.py` consent tests; `repo.py` stores `consent_calls`, `consent_caregiver_view`, timestamp and version (WR-08 fix keeps version with timestamp). |
| 9  | 01-04: many ticks in one slot make one calls row; a slot older than 10 minutes never rings; no profile or no call consent never rings | ✓ VERIFIED | `tests/test_tick.py` (`one_call`, `unique_index_blocks`, `older_than_the_grace`, `grace_edge_is_ten_minutes`, `no_profile`, `consent_off`); `schema.sql` UNIQUE(patient_id, kind, slot_at). Tests exercise the behaviour, so this is not presence-only. |
| 10 | 01-07 / D-06: Answer carries a committed Bulbul mp3 URL for the test line in en and hi | ✓ VERIFIED | `data/audio/` has 4 mp3s (en and hi, `test_call` and `test_call_end`) plus `manifest.json`; `data/voice.json` pinned true; `tests/test_call_voice.py` (`answer_carries_the_committed_audio_url`, `hindi_line_uses_the_hindi_audio`) and `tests/test_demo_assets.py` voice-pin and audio-coverage tests pass (not among the 6 skips). Audible quality is a human check. |
| 11 | 01-06: demo vision returns canned extraction only for the 3 known sample ids or exact recorded image hashes | ✓ VERIFIED | `app/providers/demo_vision.py` and `app/samples.py` allowlist; `tests/test_samples.py` and `tests/test_providers.py` pass. |
| 12 | 01-07: three EXIF-free sample photos and three recorded fixtures are committed in `data/samples` | ✗ FAILED | Same absence as truth 3. |

**Score:** 9/12 truths verified (0 present, behavior-unverified). Truths 3, 5 and 12 are not achieved.

### Deferred Items

None. Phase 2 (RX-01, RX-02) builds the live upload and extraction flow; it does not own producing the Phase 1 sample photos and recorded fixtures, so these gaps were not deferred.

### Required Artifacts

`gsd verify.artifacts` across the 7 plans: 46 of 47 pass. The one miss (`scripts/probes/probe_docai.py` "Missing pattern: probe:docai:start") is a false positive: the script builds the marker with an f-string in `write_probe_block` (lines 139-143), and `01-PROBES.md` contains the markers.

| Artifact | Expected | Status | Details |
|----------|----------|--------|---------|
| `docker-compose.yml`, `Dockerfile`, `.env.example` | no-key compose, volume, healthcheck, one worker | ✓ VERIFIED | `nadi-data:/code/data/runtime`, Python urllib healthcheck, `WEB_CONCURRENCY: "1"`; smoke healthy. |
| `app/config.py`, `app/main.py`, `app/db/*`, `app/patients.py` | capabilities, app factory, SQLite, profile validation | ✓ VERIFIED | Wired and tested. |
| `app/calls/*`, `app/api/demo.py`, `app/api/calls.py`, `phone.js`, `header.js` | tick, slots, bus, time travel, phone | ✓ VERIFIED | Real logic, tested, smoke passes. |
| `app/speech.py`, `app/voice.py`, `app/api/audio.py`, `data/audio/*`, `data/voice.json` | committed and cached Bulbul audio | ✓ VERIFIED | 4 mp3s match manifest and pin. |
| `app/api/probe.py`, `probe.js`, `recorder.js` | gated mic probe | ✓ VERIFIED (code) | 403 unless flag, 413 cap, tests pass; real browser use not done. |
| `app/samples.py`, `app/api/samples.py`, `samples.js`, `demo_vision.py` | sample viewer | ⚠️ HOLLOW | Complete and honest, but no data to show. |
| `data/samples/{printed,neat,messy}.jpg`, `data/samples/fixtures/*.json` | the three samples and recorded output | ✗ MISSING | Not created. |
| `01-PROBES.md` | decisions for each probe | ⚠️ PARTIAL | Bulbul only. |

### Key Link Verification

`gsd verify.key-links` across the 7 plans: 26 of 26 verified (setup.js to /api/patient, header.js to /api/capabilities and /api/demo/time-travel, main.py IntervalTrigger to orchestrator.tick, demo.py jump_to to tick, orchestrator to bus `call.incoming`, phone.js to `/api/phone/state` and `reply-voice`, registry to demo providers, samples.js to /api/samples, fresh_clone_smoke to `nadi-fresh`).

### Data-Flow Trace (Level 4)

| Artifact | Data Variable | Source | Produces Real Data | Status |
|----------|---------------|--------|--------------------|--------|
| `samples.js` cards | fixture medicines | `data/samples/fixtures/{id}.json` | No: file absent, API returns `missing` | ✗ DISCONNECTED (no source data) |
| `samples.js` photo | `/api/samples/{id}/image` | `data/samples/{id}.jpg` | No: 404 | ✗ DISCONNECTED |
| `phone.js` captions and audio | `say[]` from `/api/calls/{id}/answer` | `phrases_*.json` plus `data/audio` | Yes | ✓ FLOWING |
| `dashboard.js` profile | `/api/patient` | SQLite `patients` | Yes | ✓ FLOWING |
| `header.js` pill and clock | `/api/capabilities`, `/api/clock` | `resolve_capabilities`, persisted offset | Yes | ✓ FLOWING |

### Behavioral Spot-Checks

| Behavior | Command | Result | Status |
|----------|---------|--------|--------|
| Full test suite | `bash scripts/test.sh -rs -q` | 330 passed, 6 skipped | ✓ PASS |
| The 6 skips | same run | all in `tests/test_demo_assets.py`: no photo and no fixture for printed, neat, messy | ✓ matches the gap |
| No-key end-to-end compose smoke | `SARVAM_API_KEY= bash scripts/smoke.sh` | SMOKE OK (health, demo caps, profile survives restart, SSE headers, time travel rings, Answer, reply, scheduler started) | ✓ PASS |
| Fresh-clone smoke | run by orchestrator | FRESH CLONE OK (not re-run) | ✓ PASS (reported) |
| Debt-marker scan (TBD, FIXME, XXX) in app, scripts, tests, data | grep | none (only the `xxx` placeholder-key string in `config.py`) | ✓ PASS |

### Probe Execution

The plans declare Day-1 probes as developer-run live-API tools, not as a verifier probe set. The verifier made no live Sarvam calls. Their recorded state is in the SC5 row above: Bulbul done, Document AI and Saaras not run.

### Requirements Coverage

| Requirement | Source Plan | Description | Status | Evidence |
|-------------|-------------|-------------|--------|----------|
| INFRA-01 | 01-01, 01-07 | `docker compose up` with no `.env` opens localhost:8000 in demo mode | ✓ SATISFIED | smoke.sh SMOKE OK; fresh-clone smoke OK. |
| INFRA-02 | 01-01, 01-02 | Mode badge shows which capabilities are live or demo | ✓ SATISFIED | `/api/capabilities`, header popover, tests; honest `WIRED` gating (see Warnings). Popover rendering is a human check. |
| INFRA-05 | 01-04 | "Time travel" jumps to next dose slot and the real scheduler runs that slot | ✓ SATISFIED (programmatic) | `demo.py` plus shared `tick()` plus the 5 s heartbeat job; smoke rings the phone. Browser check pending. |
| PROF-01 | 01-01 | Create profile (name, phone, language, caregiver name and phone) on a mobile browser | ✓ SATISFIED (API); mobile layout pending human | tests and smoke. |
| PROF-02 | 01-01 | Meal times with defaults | ✓ SATISFIED | defaults and ordering tests. |
| PROF-03 | 01-01, 01-04 | Two separate consents | ✓ SATISFIED | tests; call consent gates ringing (`test_call_consent_off_never_rings`), caregiver-view consent gates Recent calls (403). |
| RX-03 | 01-03, 01-06, 01-07 | Demo mode: pick one of 3 self-made sample prescriptions, each with recorded extraction output | ✗ BLOCKED | No photos, no fixtures. Viewer is built; data is not. |
| CALL-01 | 01-04, 01-05, 01-07 | Simulated phone rings, Answer, Nadi speaks, patient replies by voice or tap | ? NEEDS HUMAN | Ring, Answer, committed Bulbul audio and tap reply are verified over HTTP and by tests. Hear-it, voice reply and Saaras in real browsers are not done (Saaras probe pending). Tap-reply path alone satisfies SC4. |

No orphaned requirements: every ID mapped to Phase 1 in ROADMAP.md (INFRA-01, INFRA-02, INFRA-05, PROF-01, PROF-02, PROF-03, RX-03, CALL-01) is claimed by at least one plan's frontmatter. REQUIREMENTS.md already ticks RX-03 as `[ ]` and CALL-01 as `[ ]`, matching this verdict. Plan 01-02 and 01-05 list only INFRA-01/02 and CALL-01 respectively, which is consistent.

### Anti-Patterns Found

| File | Line | Pattern | Severity | Impact |
|------|------|---------|----------|--------|
| (app, scripts, tests) | - | TBD, FIXME, XXX | none found | no unreferenced debt markers |
| `app/web/*` | - | `innerHTML` | none found | DOM built with textContent only |
| `.planning/WINDOWS.md` | - | 5 open entries (3 unrun-verify human checks, 1 Document AI probe not run, 1 skipped-test) | ⚠️ Warning | `/gsd-ship` blocks while `open_count > 0` and `windows_enforce` is on. Entries 1 to 5 map exactly to the gaps and human items above; they close when the photos, fixtures and browser checks are done. |

### Warnings

1. **SC1 "each turns live when its key is present" is narrower in code.** After review fix WR-03, a key makes only `stt` and `tts` live; `vision` and `llm` stay demo with "key found, not used yet in this build" (`config.WIRED`). This follows the project honesty rule (do not claim a live path that is not wired), so I judge it the correct behaviour, but it departs from the literal ROADMAP and D-04 wording. If you accept it:

   ```yaml
   overrides:
     - must_have: "each turns live when its key is present"
       reason: "Only capabilities with a wired live path report live (WIRED gating, review WR-03); vision and LLM are wired in Phase 2 and Phase 3"
       accepted_by: "{name}"
       accepted_at: "{ISO timestamp}"
   ```
2. **"The real scheduler picks it up"** is satisfied by shared code, not by the APScheduler job firing. Time travel calls `tick()` directly (explicit D-10); the heartbeat runs the same function every 5 s. The scheduler job's existence and config are tested (`test_scheduler_has_exactly_one_five_second_tick_job`); no test shows the heartbeat itself ringing after a jump. Low risk, since the logic is identical.
3. **Pill and popover, ringing card, captions and audio were never seen in a browser.** All covered by the human_verification list.
4. **Image size** 721 MB (recorded in `01-PROBES.md`); not a Phase 1 requirement.

### Human Verification Required

See the `human_verification` list in the frontmatter (8 items): layout at 375 px and laptop width, mode-pill popover, ring/Answer/audio/captions/Reset, `/probe` mic, sample viewer once data exists, Bulbul en and hi on Answer plus hold-to-talk, Saaras on three real browsers, and the judgment-tier offset-tag prohibition. Test-tier prohibitions (no live claim without key, no pre-checked or merged consents, no call without profile or consent, probe off by default, no canned output for non-samples, voice replies not stored as text) each have enforcing tests in the passing suite.

### Gaps Summary

Two root causes, both deliberate deferrals:

1. **The three sample prescriptions do not exist yet.** Photos and recorded Document AI fixtures are missing, so Success Criterion 3 and RX-03 fail and the "sample prescription" part of the phase goal is not visible to a judge. All tooling is ready: `SAMPLE_SCRIPTS.md`, `printable_printed.html`, `prepare_samples.py`, `probe_docai.py`, the viewer and the 6 pending tests. Needed from the developer: make the photos, run the two scripts, commit.
2. **Two of the three Day-1 probes have no decision.** Document AI depends on gap 1. The Saaras probe needs three real browsers and the developer's key. Bulbul is done and pinned.

The rest of the goal (no-key start, demo badge, profile, time travel, ringing phone, Answer with committed Bulbul audio, tap reply) is built, tested and smoke-verified; what remains for it is the human browser pass.

---

_Verified: 2026-11-28T00:40:00Z_
_Verifier: Claude (gsd-verifier)_
