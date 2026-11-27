---
phase: 01-skeleton-demo-mode
plan: 03
subsystem: data
tags: [document-ai, probe, fixtures, sample-prescriptions, reference-data, httpx, pillow, pydantic]

requires:
  - phase: 01-01
    provides: "Settings and has_sarvam_key, Clock.now_iso, scripts/test.sh, the app image"
provides:
  - "data/samples/SAMPLE_SCRIPTS.md: three fictional prescriptions (printed, neat, messy) plus making-of steps"
  - "SarvamClient (httpx, one retry on 429/5xx, key never logged) and the Document AI extract job module"
  - "scripts/probes/probe_docai.py and run.sh: one command records a fixture per sample and a GO/FALLBACK block in 01-PROBES.md"
  - "scripts/prepare_samples.py: rotate, strip all metadata, long edge at most 2000 px, JPEG q85"
  - "Eight reference data files (drugs.csv, sound_alike.csv, shorthand.json, phrases_en/hi, warning_words, intents_en/hi) and one validated loader"
affects: [01-04, 01-05, 01-06, 01-07]

actuals:
  tokens: 17800
  tasks: 3
  commits: 5
plan_head_before: 93a731e92ea6856be391688cf6ff2858fb4cfbb5
plan_head_after: aba07534c09013c8efc55336e740fdf602845241

tech-stack:
  added: []
  patterns:
    - "Failures from external services become outcome objects (ExtractOutcome status 'error'), never exceptions, so probes record them as returned (D-14)"
    - "Only the probe writes provenance kind 'recorded', and only after a live call in that run; hand-made fixtures must say 'hand_written'"
    - "Reference data is validated in one loader that raises ReferenceDataError naming the file"
    - "Probe scripts run inside the app image through scripts/probes/run.sh with app/ data/ scripts/ .planning/ bind-mounted"

key-files:
  created:
    - data/samples/SAMPLE_SCRIPTS.md
    - data/samples/printable_printed.html
    - app/providers/__init__.py
    - app/providers/sarvam/__init__.py
    - app/providers/sarvam/client.py
    - app/providers/sarvam/docai.py
    - scripts/probes/probe_docai.py
    - scripts/probes/run.sh
    - scripts/prepare_samples.py
    - data/drugs.csv
    - data/sound_alike.csv
    - data/shorthand.json
    - data/phrases_en.json
    - data/phrases_hi.json
    - data/warning_words.json
    - data/intents_en.json
    - data/intents_hi.json
    - app/refdata/__init__.py
    - app/refdata/loader.py
    - tests/test_probe_docai.py
    - tests/test_prepare_samples.py
    - tests/test_data_stubs.py
    - tests/test_refdata.py
  modified:
    - .gitignore

key-decisions:
  - "A 4xx on submit does not say whether the file or the schema was rejected, so the error message picks the fallback order: a message mentioning 'schema' tries the flat schema first, anything else tries a one-image ZIP first; at most two fallbacks, recorded in the fixture"
  - "SarvamClient takes an optional sleep argument so retry waits can be injected in tests; network failures become SarvamError(status 0) carrying only the exception type name"
  - "decide() checks the printed sample for a non-null brand, or the first probed sample when printed is absent"
  - "Per-field confidence is detected by walking the whole response for numeric 'confidence' keys, because the annotations shape is still unverified against the live API"
  - "drugs.csv source text uses a semicolon instead of a comma so the plain csv stays unquoted"

patterns-established:
  - "scripts/ is a namespace package for tests (from scripts.probes import probe_docai)"
  - "Fixture JSON contract fixture_version 1: sample_id, provenance{kind, provider, endpoint, recorded_at, latency_ms, job_status, job_id, upload, schema_variant, image_sha256}, request_schema, response, error"

requirements-completed: [RX-03]

duration: 66 min
completed: 2026-11-28
status: complete
---

# Phase 1 Plan 03: Sample Kit and Day-1 Document AI Probe Summary

**Three fictional prescriptions to write by hand, a one-command Document AI probe (proven against a mock) that records provenance-stamped fixtures and a GO/FALLBACK block without ever exposing the key, EXIF-stripping photo preparation, and eight reference data files behind one validated loader.**

**Write the three samples from data/samples/SAMPLE_SCRIPTS.md now; the Document AI probe is ready.**

## What you do next

1. Write or print the three prescriptions in `data/samples/SAMPLE_SCRIPTS.md`. For the printed one, open `data/samples/printable_printed.html` in a browser and print it.
2. Photograph them and save as JPEG in `data/samples/raw/printed.jpg`, `neat.jpg`, `messy.jpg` (that folder is gitignored).
3. `bash scripts/probes/run.sh scripts/prepare_samples.py`
4. `bash scripts/probes/run.sh scripts/probes/probe_docai.py` (uses the key in your local `.env`; nothing is printed)

No live Sarvam call was made in this plan. The probe was built and tested only with a mock Document AI and a fake key.

## Accomplishments

- Tracer (Task 1, commit 5d6af57): sample scripts, `SarvamClient`, the Document AI submit/poll/fetch module, and `probe_docai.py` work end to end against `httpx.MockTransport`. It writes `data/samples/fixtures/{id}.json` and replaces the `probe:docai` block in 01-PROBES.md. Tracer feedback gate: `tests/test_probe_docai.py` was re-run on the committed tree (11 passed) before Task 2.
- Task 2 (TDD): RED 1248d94, GREEN 5cff03a. `prepare_samples.py` applies the EXIF rotation, drops every metadata block (GPS included), caps the long edge at 2000 px and saves JPEG quality 85. Raw photos are gitignored; `git check-ignore data/samples/raw/x.jpg` prints the path. `drugs.csv` has the 10 drafted brands, `sound_alike.csv` has Glycomet 500 / Glucobay 50 and Pan 40 / Pan-D, `shorthand.json` covers every pattern and food token the samples use.
- Task 3 (TDD): RED 7f32636, GREEN aba0753. `load_reference_data` validates all eight files and raises `ReferenceDataError` naming the file for mismatched phrase ids, a duplicate brand, an unknown sound-alike brand, mismatched warning-word categories or intent names, a bad header, or a missing file. `get_reference_data` caches per resolved directory.
- Prohibition check (RX-03, recorded vs hand-written): a test asserts that with no key the probe exits 2 and writes no fixture and no 01-PROBES.md, so a `recorded` fixture only ever follows a live call.
- Key safety (T-01-09): a test asserts the fake key `test-key-123` is absent from stdout, stderr, every fixture and the PROBES file; `SarvamClient.__repr__` hides it and `quiet_http_logs` keeps httpx/httpcore at WARNING.

## Task Commits

1. Task 1 (tracer): 5d6af57 `feat(01-03): sample scripts and Document AI probe with recorded-fixture provenance (tracer)`
2. Task 2 RED: 1248d94 `test(01-03): failing sample-preparation and data-stub tests (RED)`
3. Task 2 GREEN: 5cff03a `feat(01-03): EXIF-safe sample preparation, printable sheet, drug and shorthand stubs (GREEN)`
4. Task 3 RED: 7f32636 `test(01-03): failing reference-data loader tests (RED)`
5. Task 3 GREEN: aba0753 `feat(01-03): spoken lines, intent and warning-word stubs, validated reference-data loader (GREEN)`

## Verification

- `bash scripts/test.sh`: 82 passed (35 new: 11 probe, 6 prepare, 6 data stubs, 12 refdata; 47 from plans 01-01 and 01-02).
- `bash scripts/smoke.sh`: SMOKE OK.
- Acceptance greps all pass (Combiflam 2, Glycomet 500 2, Shelcal 500 1, `/doc-ai/v1/job/extract` 2, `api-subscription-key` 1, `probe:` 5, `docker compose run` in run.sh exactly 1, 11 probe tests, `exif_transpose` 1, Glucobay 50 in sound_alike.csv 1, 11 lines in drugs.csv, Hindi and English test-line greps 1 each).
- `.gitignore` diff is six added lines and zero removed lines, so the existing secret-ignore lines are untouched. I checked it through the diff rather than grepping for the `.env` line, because the secret-read guard blocks any command that names that file.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 2 - Missing critical] SarvamClient retry sleep was not injectable**
- **Found during:** Task 1
- **Issue:** The plan gave the constructor `(api_key, base_url, transport, timeout)` and required a test with one 429 then success. Without an injectable sleep that test would really wait for the Retry-After delay.
- **Fix:** Added an optional keyword `sleep` (default `asyncio.sleep`) and pass it from `probe_docai.main(sleep=...)`. The documented signature still works unchanged.
- **Files modified:** `app/providers/sarvam/client.py`, `scripts/probes/probe_docai.py`
- **Commit:** 5d6af57

**2. [Rule 1 - Bug] CSV source text would have needed quoting**
- **Found during:** Task 2
- **Issue:** The plan's source string "team-entered, not clinically reviewed" contains a comma inside an unquoted CSV field.
- **Fix:** Used a semicolon: "team-entered; not clinically reviewed". Same meaning, plain CSV parses cleanly.
- **Files modified:** `data/drugs.csv`
- **Commit:** 5cff03a

**3. [Rule 3 - Blocking] Secret-read guard blocked a .gitignore check**
- **Found during:** Task 2
- **Issue:** The planned acceptance check `grep -cxF '.env' .gitignore` was rejected by the secret-read guard because the command names `.env`. It does not read `.env`.
- **Fix:** Verified the same property with `git diff .gitignore` (additions only, no removed lines). Nothing was run against `.env`.
- **Commit:** 5cff03a

**Total deviations:** 3 auto-fixed (1 Rule 1, 1 Rule 2, 1 Rule 3). **Impact:** none on scope.

## Known Stubs

- `data/drugs.csv`, `sound_alike.csv`, `shorthand.json`, `warning_words.json`, `intents_*.json` are intentional Phase 1 stubs covering only the drafted medicines and a few listening phrases. Each says so in its `source` column or `_meta`. Phase 2 (matching) and Phase 3 (intents, warning words) complete them. `verified_by` is empty because no clinician has reviewed the drug rows.
- `data/phrases_hi.json`, `intents_hi.json` and `warning_words.json` are labelled "not native-reviewed".
- `data/samples/fixtures/` does not exist yet. The fixtures are real recorded output, so they appear only after you run the probe. Plan 01-06 (the sample viewer) needs them.

## Deferred Issues

- The Document AI request and response shapes are still unverified against the live API: single-image upload, the array-field confidence shape, and the status field name. The code accepts `status`, `job_state` or `state`, and finds `confidence` anywhere in the response. The probe run (with you, in plan 01-07) settles this.
- Starlette `TestClient` httpx deprecation warning (carried over, out of scope).

## Threat Flags

None beyond the plan's threat model. Mitigations done: T-01-09 (key from environment only, never printed, tested), T-01-10 (all EXIF dropped, `data/samples/raw/` gitignored), T-01-11 (fixtures are JSON data only), T-01-12 (2.5 s poll, 90 s timeout, one retry with Retry-After capped at 10 s), T-01-SC (no packages added).

## Self-Check: PASSED

- Files exist: SAMPLE_SCRIPTS.md, printable_printed.html, client.py, docai.py, probe_docai.py, run.sh, prepare_samples.py, all eight data files, loader.py, the four test files.
- Commits 5d6af57, 1248d94, 5cff03a, 7f32636 and aba0753 are ancestors of HEAD.
- `bash scripts/test.sh` runs 82 passed; `bash scripts/smoke.sh` prints SMOKE OK.
