---
phase: 02-setup-flow
plan: 12
subsystem: vision-failure-policy
tags: [tracer, document-ai, d-18, d-09, d-11, retry, retake, type-instead, wired-vision]
status: complete

requires:
  - phase: 02-setup-flow
    provides: run_extraction with the shared 90 s budget and set_extraction_failed (02-11), the upload and extraction routes (02-11), add_medicine and the confirm flow (02-05/02-06), the vision_failed phrase (02-03), VisionTimeout (02-11, defined only)
provides:
  - app/rx/vision_job.py: classify_failure (timeout | retry), MAX_ATTEMPTS = 2, the D-18 attempt loop over one monotonic deadline, failure codes timeout / unreadable
  - app/providers/sarvam/adapters.py: SarvamVisionProvider raises VisionTimeout for Document AI's own timeout and SarvamError job_failed / job_rejected for a failed or rejected job
  - app/providers/sarvam/docai.py: the timeout error dict carries code "timeout"
  - app/api/rx_upload.py: the D-11 demo upload branch, GET /extraction options (retake, type), POST /api/rx/{id}/type-instead
  - app/rx/store.py: set_typed_session
  - app/providers/demo_vision.py: RecordedVisionProvider.sample_for_image (exact-hash lookup)
  - app/config.py: WIRED["vision"] = True; app/api/samples.py: NOTE_LIVE rewritten
affects: [02-13]

actuals:
  tokens: 13500
  tasks: 3
  commits: 3
plan_head_before: 16852380b36351584fc258fca52eb63cb0a35408
plan_head_after: b212d6e62807353711bc0521768941ad77126a5e

tech-stack:
  added: []
  patterns:
    - "One monotonic deadline (loop.time() + remaining) covers every attempt; each Document AI call is asyncio.wait_for(left), so a retry only gets what the first attempt did not use and Document AI's own 90 s poll can never extend it"
    - "classify_failure(exc_or_None) is the single place D-18 is decided: VisionTimeout or TimeoutError is terminal, everything else (including a response with nothing usable, passed as None) is one retry"
    - "The adapter, not the job, maps Document AI outcomes to exceptions: timeout (status None and code 'timeout') becomes VisionTimeout; failed or rejected becomes SarvamError(0, job_<status>); an API error that merely carries the code 'timeout' stays retryable"
    - "Demo upload reads the bounded body, hashes the original bytes before any re-encode, and either starts the matching sample through start_from_sample or answers the plain message; it never calls prepare_photo or writes a file"

key-files:
  created:
    - tests/test_vision_job.py
  modified:
    - app/rx/vision_job.py
    - app/rx/store.py
    - app/providers/sarvam/docai.py
    - app/providers/sarvam/adapters.py
    - app/providers/demo_vision.py
    - app/api/rx_upload.py
    - app/web/js/upload.js
    - app/config.py
    - app/api/samples.py
    - tests/test_rx_upload.py
    - tests/test_capabilities.py
    - tests/test_providers.py
    - tests/test_llm_fallback.py

key-decisions:
  - "The retry is a new Document AI job in the same budget; before it runs, the job re-checks that the prescription is still 'extracting' so an abandoned prescription is never read twice"
  - "Failure codes are timeout, unreadable (both attempts failed, whatever the kinds), photo_missing and internal; the 02-11 code provider_error is gone because every provider error now gets the retry first"
  - "type-instead builds a session with source 'typed', provenance_kind 'live' (matches the prescription row) and the line 'Typed by you, not read from a photo', then calls add_medicine, so the blank card is the D-04 caregiver card ('Added by caregiver') and the first turn awaits an edit"
  - "Option labels are English text from the route ('Retake photo', 'Type the medicines') as the plan fixed them; the spoken line stays the localized vision_failed phrase"
  - "The demo branch reads the photo body (bounded, 413 above 12 MiB) before deciding, because it must hash the exact bytes; the profile gate (409) still runs first. A matching hash answers 200 {status: 'sample', sample_id, turn} and the page mounts the confirmation like a tile tap"
  - "RX-01 and RX-02 are left unchecked in REQUIREMENTS.md: the live Document AI response shape has never been seen (D-12) and nothing has run on a phone"

patterns-established:
  - "A failure policy is tested attempt by attempt with a scripted provider (each call raises, returns or sleeps) that counts calls, with an injected small budget standing in for the 90 s"

requirements-completed: []

duration: 45min
completed: 2026-11-28
---

# Phase 2 Plan 12: Vision failure policy, Retake / Type the medicines, demo upload message, WIRED vision Summary

**A photo Document AI cannot read gets exactly one automatic retry inside the same 90 s (the timeout itself is terminal and never retried), then Nadi says "I couldn't read the photo." and offers Retake photo or Type the medicines; with no key an upload says "Reading new photos needs a Sarvam key — try one of the 3 sample prescriptions." and stores nothing; with a key all four capabilities now report Live.**

## Performance

- **Duration:** about 45 min
- **Completed:** 2026-11-28
- **Tasks:** 3 (1 tracer, 2 auto/tdd)
- **Files modified:** 14 (1 created, 13 modified)

## Accomplishments

- **D-18 in `app/rx/vision_job.py`.** `run_extraction` holds one monotonic deadline for the whole upload (the budget minus the time since `created_at`), and each of at most two attempts is `asyncio.wait_for` over what is left. `classify_failure` says "timeout" only for `VisionTimeout` or `TimeoutError`; every other outcome retries once: any `SarvamError` (status 0, 401, 403, 500, `job_failed`, `job_rejected`), `ProviderUnavailable`, zero cards, cards whose brands are all null, an unreadable shape. A second failure ends "unreadable"; the timeout (even on the first attempt, or the retry cut at the shared mark) ends "timeout". Logs carry only attempt number, reason code and verdict.
- **Adapter and Document AI error codes.** `docai.py` tags its own poll timeout `"code": "timeout"` (message unchanged, `test_probe_docai` still passes). `SarvamVisionProvider.extract` raises `VisionTimeout` for it (only when status is None, so an API 504 with code "timeout" still retries), and `SarvamError(0, "job_failed" | "job_rejected")` for a failed or rejected job.
- **Failure choices.** `GET /api/rx/{id}/extraction` on a failed upload returns the `vision_failed` line and options `retake` ("Retake photo") and `type` ("Type the medicines"). `POST /api/rx/{id}/type-instead` (failed only, else 409; a double tap is a 409) starts a confirming session with no extracted medicines and one empty caregiver card through `add_medicine`, awaiting an edit, photo still shown until confirm or Start over deletes it. A retake is just a new upload, which abandons the failed one and deletes its photo (tested).
- **Demo mode (D-11).** With no key any upload answers 200 `{status: "demo", message}`, creates no prescription row, writes no file, and never calls `prepare_photo`. Only the exact bytes of a recorded sample photo (a usable fixture with a matching `provenance.image_sha256`) start that sample through the same helper the tile uses; a photo one pixel different, or a hand-written fixture (no hash), never matches. An open prescription is left alone.
- **upload.js.** The failure line plus the two buttons (retake re-opens the file input; type calls the new route and mounts the confirmation with the stored photo as preview); the demo message as a `.notice` with the button still visible; a sample turn from an exact-hash match mounts confirmation. `check_js.mjs` passes; 0 `innerHTML`.
- **WIRED flip.** `WIRED["vision"] = True`; with a key the capabilities, overall status, pill and title read live / "Live" / "Nadi". `NOTE_LIVE` is "Live mode: upload your own prescription photo above, or pick a sample (samples use their stored fixtures)".

## Task Commits

1. **Task 1 (tracer): D-18 policy, adapter error codes, retake and type-instead routes, upload.js, tests/test_vision_job.py** - `e8d596e` (feat)
2. **Task 2: demo mode never fakes an extraction (tests)** - `c580d6e` (test)
3. **Task 3: WIRED vision true, NOTE_LIVE, pinned tests updated** - `b212d6e` (feat)

_Note: as in 02-11, the Task 2 code (the demo branch in rx_upload.py, the upload.js notice and sample handling, `sample_for_image`) shipped in the Task 1 commit because it shares the route and the page script; the demo tests were held back and committed as Task 2 (verified by running them against the committed code). The Task 3 commit also moved the D-11 message constant from demo_vision.py into rx_upload.py so the acceptance grep finds it in the route._

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 3 - Blocking] tests/test_llm_fallback.py pinned the old pill**
- **Found during:** Task 3
- **Issue:** `test_with_a_key_the_capabilities_report_the_llm_live` expected vision "demo" and ("mixed", "Partly live") with a key. It is not in the plan's file list, but the flip breaks it.
- **Fix:** expects vision "live" and ("live", "Live").
- **Files modified:** tests/test_llm_fallback.py
- **Commit:** b212d6e

### Other differences

- `app/providers/demo_vision.py` is touched (not in the plan's file list): a `sample_for_image` method gives the route the matching sample id; `extract` uses it, behaviour unchanged.
- `app/rx/store.py` gained `set_typed_session` (the plan lists store.py but names no function).
- The route helpers from `app/api/rx.py` are still imported under their private names (`_abandon_open`, `_check`, `_open`, `_patient`, `_row`, `_voice`, `build_ctx`, `respond`, `start_from_sample`); promoting them would have touched a file outside this plan and was optional.
- The extraction route's `say` audio for a failed reading is voiced on every poll (unchanged from 02-11); the page stops polling at the first failed answer.

**Total deviations:** 1 auto-fixed (Rule 3), 0 architectural.

## Issues Encountered

One test of mine used the wrong edit field name (`duration_days` instead of `duration`); fixed in the test.

## Authentication Gates

None. No live Sarvam call was made. Document AI is played by `httpx.MockTransport` or a scripted provider; every test and the smoke run use an empty `SARVAM_API_KEY`. `.env` was not read.

## Known Stubs

None.

## Not verified (needs the developer's key)

- **The live Document AI response shape is still unverified (D-12).** `cards_from_response` is the one tolerant normaliser and an unreadable shape now gets one retry and then the Retake / Type choice instead of a crash, but nobody has seen a real `/doc-ai/v1/job/{id}/results` body for a real photo. Before the deck claims photo upload, run one real photo with the key and look at the result.
- Nothing was run on a phone or in a browser: the retake button, the type-instead mount, the demo notice and the sample-hash path are covered by routes and `check_js.mjs` only.
- The real 90 s wait is shrunk in tests (0.3 to 1.0 s budgets); Document AI's real latency on a retry is unmeasured.
- The plan's human check (`docker compose up --build` with a key, then with `SARVAM_API_KEY=` empty, on a real photo) has not been done.

**Requirements:** RX-01 and RX-02 are NOT marked complete in REQUIREMENTS.md. All three decisions this plan owns (D-18, D-11, D-09) are implemented and tested against mocked Document AI, but the requirements say a caregiver can upload from a mobile browser and Nadi extracts each field with a confidence, and neither has been seen live.

## Threat Flags

None beyond the plan's register. T-02-29 (demo never fakes output: no canned data for an arbitrary image, exact hash only, nothing stored, tested), T-02-30 (one tolerant normaliser, unknown shapes retried once then the D-09 choices) and T-02-31 (at most two attempts inside one 90 s budget, no retry after the timeout) are mitigated as registered. The new `POST /api/rx/{id}/type-instead` route validates the id before any SQL, only acts on a failed prescription and takes no body. No packages were added (T-02-SC).

## Verification

- `bash scripts/test.sh` (full suite, nothing truncated): **1391 passed, 4 skipped**, exit 0 (was 1318 passed, 4 skipped after 02-11; +73: 50 in test_vision_job, 19 net in test_rx_upload, the rest in test_capabilities and test_providers).
- `bash scripts/smoke.sh`: **SMOKE OK**.
- `node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js`: exit 0.
- Acceptance greps: `"vision": True` in config.py 1; `comes with the setup flow` in samples.py 0; `"code": "timeout"` in docai.py 1; `VisionTimeout` in adapters.py 2; `D-18` in vision_job.py 4; `/type-instead` in rx_upload.py 2; `no_medicines` in test_vision_job.py 1+; `Reading new photos needs a Sarvam key` in rx_upload.py 1.

## Next Phase Readiness

02-13 (demo audio, the Phase 2 smoke and fresh-clone proof) can rely on a complete vision path with a key and a clean no-key message. The developer should run the human check from Task 3 with a real key before the deck says anything about photo upload.

## Self-Check: PASSED

- FOUND: tests/test_vision_job.py, app/rx/vision_job.py, app/api/rx_upload.py, app/rx/store.py (set_typed_session)
- FOUND commits: e8d596e, c580d6e, b212d6e (ancestors of HEAD)
