---
phase: 01-skeleton-demo-mode
fixed_at: 2026-11-28T00:15:51Z
review_path: .planning/phases/01-skeleton-demo-mode/01-REVIEW.md
iteration: 1
findings_in_scope: 8
fixed: 8
skipped: 0
status: all_fixed
---

# Phase 1: Code Review Fix Report

**Fixed at:** 2026-11-28T00:15:51Z
**Source review:** .planning/phases/01-skeleton-demo-mode/01-REVIEW.md
**Iteration:** 1

**Summary:**
- Findings in scope: 8 (WR-01 to WR-08; IN-01 to IN-08 left untouched by instruction)
- Fixed: 8
- Skipped: 0

**Verification:** `bash scripts/test.sh` (SARVAM_API_KEY empty, run inside the app image in the main checkout) gave 330 passed, 6 skipped (276 passed, 6 skipped at dispatch; the 6 skips are the sample photo and fixture assets that are not committed). `bash scripts/smoke.sh` ended `SMOKE OK`. Edits and commits were made directly on `main` in the main checkout, not in an isolated worktree, as the dispatch instructed. Tests and smoke ran in Docker from that tree. No live Sarvam calls were made and `.env` was not read.

## Fixed Issues

### WR-01: No Host/Origin validation

**Files modified:** `app/security.py` (new), `app/main.py`, `app/config.py`, `docker-compose.yml`, `.env.example`, `tests/conftest.py`, `tests/test_security.py` (new)
**Commit:** a2ca07a
**Applied fix:** A pure-ASGI `HostOriginGuard` middleware (pure ASGI so the SSE stream is not buffered). Requests whose Host is not `localhost`, `127.0.0.1`, `::1` or listed in the new `ALLOWED_HOSTS` env var get 400. `ALLOWED_HOSTS` is comma-separated and accepts `*.suffix` patterns, for example `*.trycloudflare.com` for the probe tunnel. It is documented in `.env.example` and passed through `docker-compose.yml`. POST/PUT/PATCH/DELETE carrying an Origin that differs from the Host get 403. Requests with no Origin (curl, tests, the smoke script) pass. `docker compose up` at `http://localhost:8000` is unaffected. Tests set `ALLOWED_HOSTS=testserver` through an autouse fixture. Status: fixed. Host matching and the Origin rule are security logic, so a human may want to read `app/security.py` once.

### WR-02: Reply endpoints ignore the result of `end_call`

**Files modified:** `app/api/calls.py`, `app/db/schema.sql`, `app/db/connection.py`, `tests/test_calls_api.py`
**Commit:** 0a93cb9
**Applied fix:** `reply_to_call` and `reply_voice` now claim the active to ended transition first, and return 409 with a rollback if it was lost. They insert the two turns only after winning it, so only the winner writes turns and publishes `call.ended`. A `UNIQUE (call_id, seq)` index is added to `schema.sql`. `init_db` first runs `_dedupe_call_turns`, which keeps the first row of each pair, so an older database cannot abort startup when the index is created. Tests simulate the lost race with a stale `active` read. They failed when the claim was reverted, and they cover the index and the dedupe. Status: fixed. Concurrency fix verified by a simulated race only, not a real concurrent run.

### WR-03: A key flips all four capabilities to "live"

**Files modified:** `app/config.py`, `app/api/system.py`, `app/web/js/header.js`, `tests/test_capabilities.py`, `tests/test_pages.py`, `tests/test_providers.py`
**Commit:** e2c8b1d
**Applied fix:** `config.WIRED` records which capabilities have a live path (`stt` and `tts` true; `vision` and `llm` false, to be flipped when they are wired). With a key, only wired capabilities report live. Vision and the LLM report demo with the detail "key found, not used yet in this build". Overall status is derived as `demo`, `mixed` or `live`. The pill reads "Demo mode", "Partly live" or "Live" (Live only when all four are live), and the title reads "Nadi — demo mode", "Nadi — partly live" or "Nadi". `/api/capabilities` gains `status` and `pill`, and `header.js` computes the pill from the per-capability modes. The tests that pinned the old strings and the registry-versus-capabilities agreement were updated. Status: fixed. The static HTML title still says "demo mode" until `header.js` runs, as before.

### WR-04: The demo vision detail claims recorded output for 3 samples

**Files modified:** `app/samples.py`, `app/config.py`, `tests/test_samples.py`
**Commit:** cff2012
**Applied fix:** New `recorded_count(data_dir)` counts fixtures that parse, have no error and have a response. In demo mode the vision detail reads "Recorded output for N of 3 sample prescriptions" when N is greater than 0, and "Sample prescriptions: recorded output not yet available" otherwise. Today no fixtures are committed, so the second string shows. Tests cover 0, 1 and 3 fixtures, and a recorded-error or unreadable fixture, which is not counted.

### WR-05: A malformed 200 body escapes as an unhandled exception

**Files modified:** `app/providers/sarvam/client.py`, `app/providers/sarvam/stt.py`, `app/providers/sarvam/docai.py`, `tests/test_sarvam_resilience.py` (new)
**Commit:** 287be00
**Applied fix:** New `json_body(response)` in the Sarvam client raises `SarvamError(status, "bad_response", ...)` when the body is not JSON. It is used for the STT response and the Document AI submit, status and results bodies. The existing handlers (`reply_voice`, `probe_stt`, `run_extract`) already catch `SarvamError`, so no handler change was needed. A voice reply with an HTML 200 from STT returns 200 with no transcript and the call ends as replied. Document AI returns an error outcome. This also makes the `docai.py` docstring promise (failures become error outcomes) true. Tests cover STT HTML and empty bodies, all three Document AI stages, and the end-to-end voice reply.

### WR-06: Document AI fallback resubmits billable jobs

**Files modified:** `app/providers/sarvam/client.py`, `app/providers/sarvam/docai.py`, `tests/test_sarvam_resilience.py`
**Commit:** 93cf0b9
**Applied fix:** The format and schema fallback now runs only for a submit-time 400, 413, 415 or 422 (`FALLBACK_STATUSES`). 401, 403 and 5xx on submit give one submit and an error outcome. Poll and fetch `SarvamError`s are wrapped as `_Failed` carrying the job id, so a 404 during poll or results never submits a new job. `SarvamClient.request` gained `retry_server_errors` (default True). The Document AI submit POST passes False, so a 5xx is not retried, while a 429 and idempotent GETs still are. Tests cover 401/403, poll and fetch 404, the four intended fallback statuses, submit 5xx not retried, submit 429 retried once, and a status-GET 503 retried once. Status: fixed. STT and TTS POSTs still retry once on 5xx, because the review scoped the change to the Document AI submit.

### WR-07: Recorder leaves the microphone open

**Files modified:** `app/web/js/recorder.js`, `app/web/js/phone.js`, `app/web/js/probe.js`, `tests/test_pages.py`
**Commit:** 1b72836
**Applied fix:** `startRecording` stops the `getUserMedia` tracks and rethrows if `new MediaRecorder(...)` or `recorder.start()` throws. In `phone.js` and `probe.js`, hold-to-talk gets a `starting` flag (cleared in `finally`) and a `sending` flag for the in-flight upload. `begin` returns early while a recording is active or an upload is in flight. A press while a start is pending marks `pressed` and reuses that start, so no second recorder opens. There is no browser harness in the repo, so the Python tests pin the guards in the served JS source. Separately, the recorder error path was exercised in node with a fake `MediaRecorder` (a throwing constructor and a throwing `start()`), and both stopped both tracks and rethrew. Status: fixed. The hold-to-talk change is UI event logic that nothing here executes, so verify it on a real browser.

### WR-08: Stored `consent_text_version` is overwritten on every save

**Files modified:** `app/db/repo.py`, `tests/test_profile_api.py`
**Commit:** a785dd5
**Applied fix:** `consent_recorded_at` and `consent_text_version` now move together. They are re-stamped only on the first save with at least one consent given, or when either consent differs from the stored value. A save that changes no consent keeps both stored values. A first save with both consents false leaves both NULL, and the dashboard already renders NULL as "not recorded". Tests cover each case, including an old-version row that stays on its version until a consent changes.

## Skipped Issues

None. All eight in-scope findings were fixed.

---

_Fixed: 2026-11-28T00:15:51Z_
_Fixer: Claude (gsd-code-fixer)_
_Iteration: 1_
