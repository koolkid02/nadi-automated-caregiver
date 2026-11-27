---
phase: 01-skeleton-demo-mode
plan: 01
subsystem: infra
tags: [docker-compose, fastapi, sqlite, pydantic, pytest, demo-mode, vanilla-js]

requires: []
provides:
  - "docker compose up with no key serves localhost:8000 titled 'Nadi — demo mode'"
  - "Capability resolver (empty, whitespace or placeholder key = demo; else live) and GET /api/capabilities"
  - "SQLite (WAL) on the nadi-data volume; single-row patients table; PUT/GET /api/patient"
  - "Strict profile validation: Indian mobile, ordered meal times, two separate consents with timestamp and text version"
  - "Mobile-first profile form (textContent only)"
  - "scripts/test.sh (pytest in the image), scripts/smoke.sh (isolated compose smoke), scripts/check_js.mjs"
affects: [01-02, 01-03, 01-04, 01-05, 01-06, 01-07]

actuals:
  tokens: 11243
  tasks: 3
  commits: 3
plan_head_before: cd38821716792bf123507d5e44d99f866167b438
plan_head_after: a821aaf6b7a9946dbef13fcd7b737c90e9425f2f

tech-stack:
  added: [fastapi 0.165.0, uvicorn 0.54.0, python-multipart 0.0.34, pydantic 2.14.4, pydantic-settings 2.16.3, httpx 0.29.0, APScheduler 3.11.3, tzdata 2026.6, rapidfuzz 3.14.6, jellyfish 1.3.0, presidio-analyzer 2.2.366, spacy 3.8.18, pillow 13.0.0, pytest 9.2.0, pytest-asyncio 1.5.0]
  patterns:
    - "Routers auto-discovered from app/api (module with a `router` attribute); main.py is never edited to add one"
    - "One sqlite3 connection per request via a FastAPI dependency"
    - "app/clock.py is the only wall-clock reader"
    - "Tests and smoke run in demo mode: SARVAM_API_KEY exported empty so a local .env cannot leak a real key"

key-files:
  created:
    - Dockerfile
    - docker-compose.yml
    - .dockerignore
    - .env.example
    - requirements.txt
    - requirements-dev.txt
    - app/main.py
    - app/config.py
    - app/clock.py
    - app/patients.py
    - app/db/schema.sql
    - app/db/repo.py
    - app/api/system.py
    - app/api/patient.py
    - app/web/js/setup.js
    - scripts/smoke.sh
    - scripts/test.sh
    - tests/test_profile_api.py
  modified: []

key-decisions:
  - "Consent timestamp moves only when a consent value changes; upsert uses BEGIN IMMEDIATE so concurrent saves cannot read stale consents"
  - "Meal-time order errors carry loc 'meal_times' and get their own inline error slot in the form"
  - "Host port bound to APP_BIND (default 127.0.0.1); no env_file, no version key, no platform pin"

requirements-completed: [INFRA-01, INFRA-02, PROF-01, PROF-02, PROF-03]

duration: not tracked (spread over a resumed session)
completed: 2026-11-28
status: complete
---

# Phase 1 Plan 01: Walking Skeleton Summary

**No-key `docker compose up` serves "Nadi — demo mode" and a caregiver profile form (validated Indian mobiles, ordered meal times, two separate consents) that persists in SQLite across reload and container restart.**

## Measurements (plan 01-07 copies these into 01-PROBES.md)

- First clean build: **57 s** (`docker compose build`, `python:3.11-slim` already pulled, pip layer included).
- Image `wisprflowchallenge-nadi:latest`: **720 MB** per `docker image ls`. The pip install layer is 404 MB; app, data, scripts and tests layers are under 0.2 MB combined.
- Cached rebuild plus the full smoke run: about 13 s.

## Accomplishments

- Tracer (Task 2, commit a7373a2): Compose, FastAPI with 1 uvicorn worker, SQLite on the `nadi-data` volume, and the HTML/JS page run end to end. `bash scripts/smoke.sh` prints SMOKE OK, including the profile surviving `docker compose restart`. `.dockerignore` and `.env.example` are in the first code commit.
- Capability resolver (per D-04): empty, whitespace, `changeme` or `Your-Key-Here` gives four demo capabilities and the demo-mode title; any other non-empty value gives four live. The key is never in a response body or log line (startup logs only "Sarvam key present: yes/no"); a test asserts this.
- Task 3 (TDD): 16 profile tests written first and committed RED (073a08e, 11 failing on behavior), then GREEN (a821aaf). All 30 tests pass in the image.
- Tracer feedback gate: the end-to-end smoke and capability tests were re-run on the committed tree and again after Task 3; both pass.

## Task Commits

1. Task 1: package legitimacy checkpoint, approved by the user, no files.
2. Task 2: a7373a2 `feat(01-01): walking skeleton - compose, demo-mode page, profile in SQLite`
3. Task 3 RED: 073a08e `test(01-01): failing profile validation, meal-time and consent tests (RED)`
4. Task 3 GREEN: a821aaf `feat(01-01): strict profile validation, ordered meal times, separate consents (GREEN)`

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Consent timestamp read-then-write race**
- **Found during:** Task 3
- **Issue:** The plan said "one INSERT ... ON CONFLICT inside `with conn:`", but the new rule (timestamp moves only when a consent changes) needs the stored consents read first. Under `with conn:` the read happens before the write lock is taken, so two concurrent saves could decide from stale values.
- **Fix:** `upsert_patient` runs `BEGIN IMMEDIATE`, reads the stored consents, then does the single upsert, then `COMMIT` (rollback on error).
- **Files modified:** `app/db/repo.py`
- **Commit:** a821aaf

**2. [Rule 3 - Blocking] pytest-asyncio loop-scope warning**
- **Found during:** Task 2
- **Issue:** Every test run printed a pytest-asyncio deprecation warning.
- **Fix:** Set `asyncio_default_fixture_loop_scope = function` in `pytest.ini`.
- **Commit:** a7373a2

**3. [Process] Protected-branch halt**
- The pre-commit assertion halted because HEAD is on `main`, which the guard treats as protected. I did not override it. The user then set `git.allow_default_branch_commits: true` and I resumed. The `config.json` change is included in the final docs commit.

## Package install

All 15 pins in `requirements*.txt` installed as pinned. No substitutions were needed.

## Known Stubs

None. The `/api/capabilities` live detail for the LLM row says "key found (not used yet in this build)" by design; no feature calls the LLM in Phase 1.

## Deferred Issues

- The Task 3 `<human-check>` (375 px layout, Hindi name, save then reload then restart, no sideways scroll) was not done; it needs a real browser. The API and persistence parts are covered by tests and smoke; the layout is not. It is still open for the end-of-phase verification.
- Starlette prints a deprecation warning that `TestClient` with `httpx` is deprecated (suggests `httpx2`). It is harmless today and out of scope.

## Threat Flags

None beyond the plan's threat model. Mitigations done: T-01-01 (`.dockerignore`, named COPYs, empty `.env.example`, key-shape git-grep gate), T-01-02 (key never logged or returned, tested), T-01-03 (no innerHTML, length and control-character checks), T-01-04 (APP_BIND default 127.0.0.1), T-01-05 (consent timestamp and text version stored), T-01-SC (pins plus the Task 1 checkpoint).

## Self-Check: PASSED

- Files exist: Dockerfile, docker-compose.yml, .dockerignore, .env.example, app/main.py, app/patients.py, app/db/repo.py, app/web/js/setup.js, scripts/smoke.sh, tests/test_profile_api.py.
- Commits a7373a2, 073a08e and a821aaf are ancestors of HEAD.
- `bash scripts/smoke.sh` prints SMOKE OK; `bash scripts/test.sh` runs 30 passed.
