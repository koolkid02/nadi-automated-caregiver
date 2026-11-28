---
phase: 01-skeleton-demo-mode
reviewed: 2026-11-28T00:00:00Z
depth: standard
files_reviewed: 62
files_reviewed_list:
  - .dockerignore
  - .env.example
  - .gitignore
  - Dockerfile
  - docker-compose.yml
  - requirements.txt
  - requirements-dev.txt
  - pytest.ini
  - app/__init__.py
  - app/api/audio.py
  - app/api/calls.py
  - app/api/demo.py
  - app/api/pages.py
  - app/api/patient.py
  - app/api/probe.py
  - app/api/samples.py
  - app/api/system.py
  - app/calls/bus.py
  - app/calls/orchestrator.py
  - app/calls/slots.py
  - app/calls/turns.py
  - app/clock.py
  - app/config.py
  - app/db/connection.py
  - app/db/repo.py
  - app/db/schema.sql
  - app/main.py
  - app/patients.py
  - app/providers/base.py
  - app/providers/demo.py
  - app/providers/demo_vision.py
  - app/providers/registry.py
  - app/providers/sarvam/adapters.py
  - app/providers/sarvam/client.py
  - app/providers/sarvam/docai.py
  - app/providers/sarvam/stt.py
  - app/providers/sarvam/tts.py
  - app/refdata/loader.py
  - app/samples.py
  - app/speech.py
  - app/voice.py
  - app/web/index.html
  - app/web/phone.html
  - app/web/probe.html
  - app/web/css/app.css
  - app/web/js/app.js
  - app/web/js/dashboard.js
  - app/web/js/header.js
  - app/web/js/phone.js
  - app/web/js/probe.js
  - app/web/js/recorder.js
  - app/web/js/samples.js
  - app/web/js/setup.js
  - app/web/js/sse.js
  - data/samples/printable_printed.html
  - scripts/check_js.mjs
  - scripts/fresh_clone_smoke.sh
  - scripts/pregen_audio.py
  - scripts/prepare_samples.py
  - scripts/probes/probe_docai.py
  - scripts/probes/probe_tts.py
  - scripts/probes/report_stt.py
  - scripts/probes/run.sh
  - scripts/smoke.sh
  - scripts/test.sh
findings:
  critical: 0
  warning: 8
  info: 8
  total: 16
  necessity: 1
status: issues_found
---

# Phase 1: Code Review Report

**Reviewed:** 2026-11-28
**Depth:** standard
**Files Reviewed:** 62 (tests/ excluded by scope; app/web/css/app.css only skimmed)

## Summary

Phase 1 is in good shape for what it set out to do. I found no critical (BLOCKER-tier) defects. Checked and found sound:

- **Path handling:** `/audio/{name}` is whole-matched against `[0-9a-f]{16}\.mp3`, and sample ids go through an allowlist before any path is built.
- **Uploads:** audio is size-capped before parsing and nothing is written to disk.
- **XSS:** there is no `innerHTML`, `outerHTML`, `insertAdjacentHTML` or `eval` anywhere in `app/web/js`. Every server string reaches the DOM through `textContent` or an input `.value`.
- **Key handling:** the key lives only in the client headers. The client repr hides it, errors carry status, code and message only, and httpx/httpcore are pinned to WARNING.
- **SQLite:** `INSERT OR IGNORE` on the `(patient_id, kind, slot_at)` unique index makes "one call per slot" hold even if the scheduler tick and the time-travel button race. No transaction is held across an await.
- **Compose and image:** fresh-clone `docker compose up` with no keys is coherent. Compose uses `${SARVAM_API_KEY:-}` and an empty key means demo mode. The volume directory is pre-chowned to the non-root user, the healthcheck needs no curl, and `.env` cannot enter an image layer. There is a single uvicorn worker.

The findings below are mostly honesty mismatches (the project's "only claim what's built" rule), a few robustness gaps where non-Sarvam exceptions escape the provider layer, a double-submit race on call replies, and the absence of any Host/Origin protection on an unauthenticated localhost PII app.

## Warnings

### WR-01: No Host/Origin validation: CSRF on body-less POSTs and DNS-rebinding read of patient PII

**File:** `app/api/demo.py:31,64`, `app/api/calls.py:120,269`, `app/api/patient.py:42`, `app/main.py:96-105`
**Issue:** The app has no authentication, no `TrustedHostMiddleware` and no Origin check. Two consequences, even with the default `127.0.0.1` bind:

1. `POST /api/demo/reset`, `POST /api/demo/time-travel`, `POST /api/calls/{id}/answer` and `POST /api/calls/{id}/decline` take no body and no custom header. They are "simple" cross-site requests, so any web page open in the judge's browser can fire them with `fetch(..., {mode: 'no-cors'})`. `reset` deletes all call records and moves the clock.
2. Because the `Host` header is never checked, a DNS-rebinding page can read `GET /api/patient` (patient and caregiver names and full phone numbers) from `localhost:8000`.

Both matter more because the README/deck pitch this as a demo judges will run on their own machines.
**Fix:** Add host validation and an Origin guard for unsafe methods in `create_app`:
```python
from starlette.middleware.trustedhost import TrustedHostMiddleware
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])

@app.middleware("http")
async def same_origin_for_writes(request, call_next):
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if origin and urlparse(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "cross-origin write refused"}, status_code=403)
    return await call_next(request)
```
If a tunnel (cloudflared/ngrok) is used for the phone demo, make the allowed hosts configurable via an env var.

### WR-02: Reply endpoints ignore the result of `end_call`, so a double submit writes duplicate turns and events

**File:** `app/api/calls.py:161-181` (`reply_to_call`), `app/api/calls.py:245-265` (`reply_voice`)
**Issue:** Both handlers check `row["state"] != "active"`, then insert two `call_turns` rows with fixed `seq` 2 and 3, then call `end_call(...)` and discard its boolean. The table has no `UNIQUE(call_id, seq)`. Two concurrent replies (double tap, or the same call open on two screens) both pass the state check. Both then insert turns and both publish `call.ended` with `replied`. The result is duplicate transcript rows and duplicate events, and both clients get a 200 closing turn. `reply_voice` widens the window with the STT await between its two checks.
**Fix:** Claim the transition first and bail if it was lost, inserting turns only after you own it:
```python
if not end_call(conn, call_id, "replied", now, ("active",)):
    conn.rollback()
    raise HTTPException(status_code=409, detail="call is not active")
conn.execute("INSERT INTO call_turns ...")  # seq 2
conn.execute("INSERT INTO call_turns ...")  # seq 3
conn.commit()
```
Also add `CREATE UNIQUE INDEX IF NOT EXISTS ux_turn_seq ON call_turns (call_id, seq)` as a backstop.

### WR-03: A key flips all four capabilities to "live" and the pill and title drop "demo mode", though the LLM provider is always null and vision has no caller

**File:** `app/config.py:70-77`, `app/providers/registry.py:36`, `app/web/js/header.js:176-187`
**Issue:** `resolve_capabilities` marks every capability `live` the moment a key exists. But `build_providers` always installs `NullLLM` ("Phase 1 even with a key"). `SarvamVisionProvider` is built but no route ever calls it. The samples endpoint still serves only recorded fixtures, as its own note says. `anyDemo` in `header.js` is then false, so the pill reads "Live" and the page title becomes plain "Nadi". That contradicts the project's honesty rule and INFRA-02's intent that the pill may say Live only when nothing is demo. The per-capability detail string hedges ("not used yet in this build"), but the mode, pill and title do not.
**Fix:** Derive each capability's mode from what is actually wired, not from key presence alone. For example, add `llm_wired = False` and `vision_wired = False` flags in config and flip them as the later phases land:
```python
def resolve_capabilities(settings):
    key = has_sarvam_key(settings)
    wired = {"vision": False, "stt": True, "tts": True, "llm": False}  # update per phase
    ...  mode = "live" if (key and wired[name]) else "demo"
```
with the details updated to say "key found, not used in this build" for the unwired ones.

### WR-04: The demo-mode vision detail claims recorded output for 3 samples, but no photos or fixtures are committed

**File:** `app/config.py:58` (also `app/api/samples.py:25-26,59-63`)
**Issue:** `_DEMO_DETAIL["vision"]` says "Recorded output for 3 sample prescriptions". The committed tree has no `data/samples/*.jpg` and no `data/samples/fixtures/` (`git ls-files data` shows only `printable_printed.html` and `SAMPLE_SCRIPTS.md`). The fresh-clone smoke itself records `"status":"missing"` for every sample. A judge opening the mode popover is told something the code cannot deliver. The 01-07 summary discloses the deferral, but the UI string does not.
**Fix:** Make the string conditional on fixtures being present. For example, have `/api/capabilities` or `resolve_capabilities` take a `has_fixtures` flag from `list_samples`. Until then use a truthful string such as "Sample viewer only; recorded output not added yet". Do not ship the claim until the Document AI probe fixtures are committed.

### WR-05: Provider calls only handle `SarvamError`; a malformed 200 body escapes as an unhandled exception

**File:** `app/providers/sarvam/stt.py:63`, `app/providers/sarvam/docai.py:141,169,180`, `app/api/calls.py:236`, `app/api/probe.py:168`
**Issue:** `SarvamClient.request` converts HTTP statuses and network errors into `SarvamError`. But `response.json()` in `SarvamSTT.transcribe`, `submit_extract`, `wait_for_job` and `fetch_results` raises `json.JSONDecodeError` (a `ValueError`) if a gateway or proxy returns an HTML or empty 200. `reply_voice` catches only `(SarvamError, ProviderUnavailable)` and `probe_stt` only `SarvamError`. The effect is a 500 and the call left `active` until the 5-minute timeout, instead of the intended "reply acknowledged, not transcribed" path. The `docai.py` module docstring promises "failures become `ExtractOutcome(status="error")`, never exceptions", which is untrue for this case.
**Fix:** Wrap the JSON parsing in the provider layer and raise `SarvamError(resp.status_code, "bad_response", ...)` on `ValueError`, as `tts.py` already does. Also catch `ValueError` in `run_extract`'s loop.

### WR-06: Document AI fallback logic resubmits billable jobs on auth failures, and POST submit is retried on 5xx

**File:** `app/providers/sarvam/docai.py:295-311`, `app/providers/sarvam/client.py:94-97`
**Issue:**
- `run_extract` treats every 4xx except 429 as "the file type or the schema was rejected" and retries with a ZIP, then a flat schema. That includes 401/403 (bad or expired key) and a 404 from the status or results poll, which happen after a job exists. A bad key therefore makes three submit calls. A 404 during polling submits a brand-new extraction job while the first may still be running.
- `SarvamClient.request` retries any request once on 500/502/503/504, including the non-idempotent `POST /doc-ai/v1/job/extract`. A 5xx that was returned after the job was created yields two jobs.
**Fix:** Restrict the format/schema fallback to 400 and 422 at submit time only, and track a `submitted` flag so poll or fetch errors never resubmit:
```python
client_error = exc.status in (400, 413, 415, 422) and not submitted
```
In `SarvamClient.request`, retry only 429, or pass `retry=False` for the submit POST.

### WR-07: Recorder leaves the microphone open on startup failure and on overlapping presses

**File:** `app/web/js/recorder.js:41-44,88`, `app/web/js/phone.js:321-340`, `app/web/js/probe.js:165-186`
**Issue:**
1. In `startRecording`, `getUserMedia` succeeds before `new MediaRecorder(stream, { mimeType })` and `recorder.start()`. If either throws (for example `isTypeSupported` lied, or Safari rejects the options), the stream's tracks are never stopped and the mic indicator stays on.
2. In `wireMic.begin` (and in probe.js), `pressed` is reset on release, but `begin` has no in-flight guard across the `await startRecording`. A press, quick release, then a second press while the first `getUserMedia` is pending starts two recorders. Both see `pressed === true` when they resolve. The second assignment to `recording` orphans the first controller, which keeps recording and ticking until its 15 s auto-stop and then calls `end()` on shared state.
**Fix:** Wrap setup in `try { ... } catch (e) { stopTracks(stream); throw e; }`. Add a `starting` flag set before `startRecording` and cleared in `finally`, and return early from `begin` while it is set. Alternatively, key the controller by a per-press token and cancel stale ones.

### WR-08: Stored `consent_text_version` is overwritten on every save without moving `consent_recorded_at`

**File:** `app/db/repo.py:63-84`, `app/api/patient.py:69`
**Issue:** `consent_recorded_at` is deliberately preserved when the consent booleans do not change. But `consent_text_version` is always set to the current constant. If the consent wording is ever revised, re-saving the profile stamps the new version onto an old consent timestamp, so the record claims the patient agreed to text they never saw. Separately, `changed` is true for the first save even when both consents are false, so a "Recorded" timestamp appears for a patient who consented to nothing.
**Fix:** Store the version together with the timestamp: when `changed` is false, keep the stored `consent_text_version` too. When `stored is None` and both consents are 0, leave `consent_recorded_at` and the version NULL.
```python
"consent_text_version": values["consent_text_version"] if changed_and_any else stored["consent_text_version"],
```

## Info

### IN-01: `sse.js` binds the first registered event type twice

**File:** `app/web/js/sse.js:29-45`
**Issue:** `onEvent` sets `handlers.set(type, [])` and only then calls `ensureSource()`. On the first call `ensureSource` creates the EventSource and binds every key in `handlers`, including this type. Then `if (isNew && source) bind(type)` binds it again. The first-registered type (currently `clock.changed` from the header) therefore invokes each handler twice per event. It is harmless today because `apply` is idempotent, but if any module ever registers a non-idempotent handler first, for example `call.incoming` on a page without the header, it would fire twice.
**Fix:** Call `ensureSource()` before `handlers.set(...)`, or track bound types in a `Set` and skip those already bound.

### IN-02: Necessity: dependencies for a later phase are installed and smoke-checked in the judge-facing image

**File:** `requirements.txt:9-12`, `Dockerfile:18`
**Category:** necessity
**Issue:** `rapidfuzz`, `jellyfish`, `presidio-analyzer` and `spacy` are installed, and the Dockerfile's build-time import smoke imports `presidio_analyzer`, `rapidfuzz` and `jellyfish`. No file under `app/` or `scripts/` imports any of them (grep of `^(import|from) (presidio|rapidfuzz|jellyfish|spacy)` is empty). They are Phase 2 matching and PII dependencies. In Phase 1 they only lengthen the fresh-clone `docker compose up --build` (spaCy and numpy wheels are the bulk) and add a build-failure surface, against the project constraint that judges run `docker compose up` on a fresh clone. This rests on judgment: whether to pre-pin early is a scope call.
**Fix:** Add them in the phase that first imports them, or leave them listed with a comment. Drop `presidio_analyzer` from the build-time smoke until it is used.

### IN-03: Call-turn API imports its limits from the developer-only probe module

**File:** `app/api/calls.py:14`
**Issue:** The production reply path imports `EXT_BY_MIME`, `MAX_AUDIO_BYTES` and `MAX_BODY_BYTES` from `app.api.probe`, a module documented as a developer probe that can be disabled or removed. Any edit to probe limits silently changes patient-call limits, and removing the probe breaks the call router at import time, which `include_api_routers` would surface as a startup failure.
**Fix:** Move the audio constants to a shared module such as `app/audio_limits.py` or `app/voice.py`, and import from there in both routers.

### IN-04: Phone-number masking on the dashboard is cosmetic; the API returns full numbers unauthenticated

**File:** `app/web/js/dashboard.js:22-28`, `app/api/patient.py:42-48`
**Issue:** `maskPhone` (threat T-01-08) hides all but the last four digits of the caregiver number in the UI, but `GET /api/patient` returns both full phone numbers to any caller. The masking gives a false sense of protection. It is only meaningful if the endpoint also masks, or if the mask is documented as a shoulder-surfing measure only.
**Fix:** Either return a masked caregiver number from the API for the dashboard (keep the full value for the setup form via a separate `?full=1` that stays same-origin guarded, see WR-01), or reword the threat mitigation as "display-only masking".

### IN-05: Open SSE streams stall uvicorn graceful shutdown

**File:** `Dockerfile:36` (CMD), `app/api/calls.py:58-78`
**Issue:** `/api/events` streams forever, and uvicorn is started without `--timeout-graceful-shutdown`. With any browser tab open, `docker compose restart` or `stop` waits out Docker's 10 s kill timer, and the lifespan `finally` (scheduler shutdown) never runs. `scripts/smoke.sh` happens to pass because curl has already gone.
**Fix:** Add `"--timeout-graceful-shutdown", "3"` to the CMD, and optionally have the stream loop break when the app is shutting down.

### IN-06: An invalid `LOG_LEVEL` crashes startup

**File:** `app/main.py:74-75`
**Issue:** `logging.basicConfig(level=settings.log_level.upper())` raises `ValueError: Unknown level` for a value such as `verbose` or `trace`. That kills the lifespan, so the container restarts in a loop (`restart: unless-stopped`) while `/health` never answers. `.env.example` lists the valid values only in a comment.
**Fix:** Fall back to INFO: `level = getattr(logging, settings.log_level.upper(), None); level = level if isinstance(level, int) else logging.INFO`.

### IN-07: No repository README to carry the run and variable instructions

**File:** repository root (no `README.md`); `.env.example:1-21`
**Issue:** The project constraints say `.env.example` plus the README list every variable, and that judges run `docker compose up` on a fresh clone. Only `data/README.md` exists. A judge has no instructions on the demo flow, the `/phone` page, the `/probe` flag, or that the mic needs localhost or HTTPS. The 01-07 summary leaves docs to a later phase, but this is the first thing a fresh-clone judge hits.
**Fix:** Add a short root README (run command, port and bind variables, demo-mode explanation, the pages, the mic and HTTPS caveat) before the code freeze.

### IN-08: "Answered on another screen" is also shown when the call simply expired

**File:** `app/web/js/phone.js:250-253`, `app/api/calls.py:132-134`
**Issue:** The server returns 409 for both "already answered elsewhere" and "ring timed out (no_answer) or was declined". The phone always renders "Answered on another screen". A caregiver who taps Answer 31 seconds after the ring sees a wrong explanation.
**Fix:** Include the call's current state or outcome in the 409 detail, and render "Missed call" for `no_answer` and "Call ended" for others.

---

_Reviewed: 2026-11-28_
_Reviewer: Claude (gsd-code-reviewer)_
_Depth: standard_
