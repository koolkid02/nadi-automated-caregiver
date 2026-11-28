---
phase: 02-setup-flow
plan: 11
subsystem: live-photo-upload
tags: [tracer, document-ai, upload, pillow, exif, hard-timeout, d-10, d-12]
status: complete

requires:
  - phase: 02-setup-flow
    provides: the Document AI job (docai.py, SarvamVisionProvider), cards_from_response (02-01/02-03), the prescription store and photo lifecycle (02-04), the confirmation routes and mountConfirm (02-05), the reading_photo and vision_failed phrases
provides:
  - app/rx/photo.py: prepare_photo, UnusablePhoto, MAX_PHOTO_BYTES (12 MiB), MAX_PIXELS (50 M)
  - app/rx/vision_job.py: start_extraction, run_extraction, HARD_TIMEOUT_SECONDS = 90
  - app/rx/store.py: create_extracting, set_extraction_result, set_extraction_failed
  - app/api/rx_upload.py: POST /api/rx/upload, GET /api/rx/{rx_id}/extraction
  - app/providers/base.py: VisionProvider.live, VisionTimeout (defined, raised from plan 02-12)
  - app/web/js/upload.js: mountUpload, mounted in #upload-section above the samples
affects: [02-12 (D-18 retry, D-11 demo message, retake and type options, WIRED["vision"] flip), 02-13]

actuals:
  tokens: 19300
  tasks: 2
  commits: 2
plan_head_before: c76021c8cdff409dfea7f2b86e93113cd3f8cf6b
plan_head_after: 076552cf63e943b39a60d2a5c9700ae4e037bc47

tech-stack:
  added: []
  patterns:
    - "Upload is a two-step job: POST stores the cleaned photo and returns 202, a task kept alive in a module-level set reads it, the page polls GET /extraction every 2.5 s"
    - "The 90 s hard timeout is counted from created_at on the app clock and shared by every attempt (remaining = budget - elapsed), enforced with asyncio.wait_for around the provider call"
    - "A background job never holds a database connection across an await and writes only if the row is still 'extracting', so an abandoned prescription is never revived"
    - "Only prepare_photo's output touches runtime/uploads: re-encoded JPEG, no EXIF or GPS, server-chosen uuid name"

key-files:
  created:
    - app/rx/photo.py
    - app/rx/vision_job.py
    - app/api/rx_upload.py
    - app/web/js/upload.js
    - tests/test_photo_prep.py
    - tests/test_rx_upload.py
  modified:
    - app/rx/store.py
    - app/providers/base.py
    - app/providers/demo_vision.py
    - app/providers/sarvam/adapters.py
    - app/web/js/setup.js
    - tests/test_pages.py

key-decisions:
  - "create_extracting does not take the plan's `lang` argument: nothing stores it while a prescription is extracting (the session does not exist yet) and run_extraction reads the language from the profile, so an unused parameter would only mislead"
  - "run_extraction takes an optional `budget` (default HARD_TIMEOUT_SECONDS, read at call time) so tests shrink the 90 s mark without waiting; the production path never passes it"
  - "Failure codes written in this plan: timeout, provider_error (any exception from the provider), unreadable (no card with a brand), photo_missing, internal. Plan 02-12 replaces the any-failure rule with D-18 (one retry, then 'unreadable')"
  - "The extraction route reports state running | done | failed, and 'abandoned' when the caregiver started something else, so a stale poll stops quietly instead of showing a failure"
  - "HEIC is refused ('Please use a JPEG or PNG photo'), never converted; Image.open is limited to JPEG and PNG so GIF and every other format Pillow knows is refused too"
  - "Transparent PNG pixels are flattened onto white, not black, so a screenshot with an alpha channel does not turn into an unreadable black page"
  - "On reload during a reading, upload.js asks /api/rx/active and resumes the progress bar from the stored photo"

requirements-completed: []

duration: 50min
completed: 2026-11-28
---

# Phase 2 Plan 11: Live Document AI job and upload API Summary

**With a key, a caregiver uploads or takes a prescription photo; Nadi cleans it to a metadata-free JPEG (EXIF and GPS dropped, rotation applied, 2000 px), says "I'm reading the prescription, this takes about a minute", Document AI reads it in the background inside a 90 s hard timeout, and the same read-back-and-confirm flow the samples use opens with every field's confidence and provenance kind live.**

## Performance

- **Duration:** about 50 min
- **Completed:** 2026-11-28
- **Tasks:** 2 (1 tracer, 1 auto/tdd)
- **Files modified:** 12 (6 created, 6 modified)

## Accomplishments

- `POST /api/rx/upload` requires a profile (409) and a Content-Length (411), refuses a declared body over 12 MiB + 64 KiB (413) before the form is parsed, reads the `photo` part with a bound, cleans it, abandons any prescription still open (deleting its photo) and answers 202 with Nadi's `reading_photo` line and its audio. In demo mode (the vision provider is not live) it answers 200 `{status: "demo", message}` and stores nothing; the real D-11 behaviour is plan 02-12.
- `run_extraction` reads the stored photo, calls `providers.vision.extract` under `asyncio.wait_for(remaining)` where `remaining = 90 s - (now - created_at)`, keeps cards with a non-empty brand (the one normaliser, `cards_from_response`), builds the session with `source "upload"`, `provenance_kind "live"` and the line "Read by Sarvam Document AI from your photo", and saves the first turn. Any failure ends `failed` with a short code. It logs only codes and statuses.
- `GET /api/rx/{id}/extraction` returns `{status, state, elapsed_s, error, say, options}`; a failed reading carries the `vision_failed` line with audio. `options` is empty until 02-12.
- `upload.js`: "Your own prescription" card, a button over a hidden `<input type="file" accept="image/*" capture="environment">`, the photo preview, a progress bar "Reading your prescription..." with elapsed seconds, Nadi's line through `voice_io.speak`, polling every 2.5 s, then `mountConfirm` in the same card. It resumes after a reload. DOM is built with createElement and textContent only (0 `innerHTML` in app/web/js).
- `prepare_photo` pins: a 3000x2000 JPEG with orientation 6 and GPS comes out 1333x2000 with no EXIF block and no "Exif" bytes; PNG is stored as JPEG; GIF, empty, text, HEIC, a truncated JPEG and a PNG header over 50 M pixels all raise the one message.

## Task Commits

1. **Task 1 (tracer): photo cleaning, background Document AI job, upload and extraction routes, store helpers, upload card, tests** - `0403335` (feat)
2. **Task 2: the clean-JPEG tests (tests/test_photo_prep.py)** - `076552c` (test)

_Note: the code for both tasks was written in Task 1 (the plan's Task 1 action already specifies prepare_photo and the gates), so Task 2's tests passed on first run and no code change was needed. tests/test_rx_upload.py is committed whole in Task 1; its 415, 411, 413 and "nothing written" cases are Task 2's behaviour list. To prove they are not vacuous I temporarily removed the JPEG/PNG format limit and the EXIF drop; 4 tests failed (GIF in both files, the EXIF checks in both), then the file was restored byte for byte._

## Deviations from Plan

### Auto-fixed Issues

None needed for correctness.

### Other differences

- `store.create_extracting` has no `lang` parameter (see key-decisions).
- `run_extraction(app_state, rx_id, *, budget=None)`: the plan did not name a test seam; the optional `budget` is one.
- The upload route imports `_abandon_open`, `_voice`, `_row`, `_open`, `_check`, `build_ctx` and `NEEDS_PROFILE` from `app/api/rx.py` rather than copying them (that file is outside this plan's file list and unchanged). Plan 02-12 may prefer to promote them to public names.
- `prepare_photo` runs synchronously on the event loop (about 100 to 200 ms for a 12 MP phone photo), not in a thread, because the decompression-bomb check uses `warnings.catch_warnings`, which is not thread-safe.
- tests/test_pages.py gets `"upload"` in the served-module list, as the plan says; no other page test changed.

**Total deviations:** 0 auto-fixed. **Impact on plan:** none.

## Issues Encountered

None.

## Authentication Gates

None. No live Sarvam call was made. Document AI is played by `httpx.MockTransport` (submit, one `completed` status poll, results) or by a fake provider; every test and the smoke run use an empty `SARVAM_API_KEY`, and the app under test stays in demo mode with only its vision provider swapped.

## Known Stubs

None. The demo-mode branch of `POST /api/rx/upload` returns the existing recorded-demo message as a placeholder on purpose; plan 02-12 replaces it (D-11) and flips `config.WIRED["vision"]`.

## Not verified (needs the developer's key)

- The live Document AI response shape is unverified (D-12): `cards_from_response` reads the array, flat, nested and dotted shapes, but the real `/doc-ai/v1/job/{id}/results` body for a real prescription photo has not been seen by this build. Tests use the array shape the recorder and the synthetic fixture use.
- Nothing has been run on a phone: the `capture="environment"` camera hand-off, the preview, the progress bar and the spoken "I'm reading" line are checked only by syntax (`check_js.mjs`) and by the routes they call. On Android and iOS the `capture` attribute opens the camera directly and may not offer the photo library; if that matters for the demo, drop the attribute (one line in upload.js).
- The 90 s timeout is proven with a shrunken budget and a provider that sleeps; the real 90 s wait and Document AI's own latency (the probe recorded a few seconds for samples) are not measured.
- Starlette's form parser spools an upload part above 1 MB to a temporary file and removes it when the form is closed (the route closes it in `finally`). The original bytes are therefore never written to `runtime/uploads` or kept, but a large photo does touch the OS temp directory for the length of the request.

**Requirements:** RX-01 and RX-02 are NOT marked complete in REQUIREMENTS.md. This plan is the happy path only: `WIRED["vision"]` is still false, so the capability pill still says demo, there is no retry policy or retake (02-12), and the live response shape is unverified. 02-12 completes the live path.

## Threat Flags

None. The new surface (POST /api/rx/upload, Document AI call with the photo) is the plan's T-02-27 and T-02-28 surface, mitigated as registered: Content-Length required, 12 MiB cap before parsing, bounded read, 50 M pixel cap, decode errors are 415, one active setup at a time, 90 s hard timeout, re-encoded JPEG without EXIF or GPS, uuid file name, original bytes never stored. No packages were added (T-02-SC).

## Verification

- `bash scripts/test.sh` (full suite, nothing truncated): **1318 passed, 4 skipped**, exit 0 (was 1274 passed, 4 skipped after 02-10; +44: 12 in test_photo_prep, 31 in test_rx_upload, 1 in test_pages).
- `bash scripts/smoke.sh`: **SMOKE OK**.
- `node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js`: exit 0.
- Acceptance greps: `app/api/rx_upload.py` exists; `/api/rx/upload` 2; `HARD_TIMEOUT_SECONDS = 90` 1; `capture` in upload.js 1; `"upload"` in test_pages.py 1; `innerHTML` across app/web/js 0; `exif_transpose` 1; `MAX_IMAGE_PIXELS` 1; `ftypheic` in test_photo_prep.py 1.

## Next Phase Readiness

02-12 can build on `run_extraction` (add D-18 retry inside the same remaining budget, raise `VisionTimeout` from the adapter), `set_extraction_failed`, the empty `options` list on the extraction route and the demo branch of the upload route, then flip `WIRED["vision"]`. Before the deck claims photo upload, the developer should run one real photo through with the key and look at what comes back.

## Self-Check: PASSED

- FOUND: app/rx/photo.py, app/rx/vision_job.py, app/api/rx_upload.py, app/web/js/upload.js, tests/test_photo_prep.py, tests/test_rx_upload.py
- FOUND commits: 0403335, 076552c (ancestors of HEAD)
