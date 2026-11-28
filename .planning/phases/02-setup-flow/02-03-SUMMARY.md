---
phase: 02-setup-flow
plan: 03
subsystem: rx
tags: [demo-fixtures, honesty, provenance, samples, normaliser, fresh-clone]
status: complete

requires:
  - phase: 01-foundation
    provides: app/samples.py viewer and normaliser, RecordedVisionProvider, fresh_clone_smoke.sh
provides:
  - data/samples/fixtures/{printed,neat,messy}.json: three hand-written fixtures (provenance.kind hand_written, no image hash) with deliberate doubt
  - app/samples.py: cards_from_response (the one normaliser), recorded_count (kind recorded only), hand_written_count
  - app/config.py: honest vision demo detail for recorded, hand-written, mixed and no fixtures
affects: [02-04 finalise and read-back, 02-05 live upload, 02-11 Setup page, 04 eval]

actuals:
  tokens: 16000
  tasks: 2
  commits: 2
plan_head_before: a3ecacbd7aeb845a04bfd40db5bb4162dae802f4
plan_head_after: 083b4f6b43b18597154b481b8a3bd8fcf0586c98

tech-stack:
  added: []
  patterns:
    - "The label follows provenance.kind: anything that is not exactly recorded is labelled Hand-written fixture (not recorded output)"
    - "One normaliser, cards_from_response(response, schema_variant=None), shared by sample fixtures and later live uploads"
    - "Null fields in a fixture carry confidence 0.0, the documented Document AI behaviour for a field not found"

key-files:
  created:
    - data/samples/fixtures/printed.json
    - data/samples/fixtures/neat.json
    - data/samples/fixtures/messy.json
  modified:
    - app/samples.py
    - app/config.py
    - tests/test_samples.py
    - tests/test_demo_assets.py
    - scripts/fresh_clone_smoke.sh

key-decisions:
  - "_is_flat now takes the body and schema_variant (not the whole fixture) so cards_from_response needs no fixture wrapper; _cards is a thin caller"
  - "hand_written_count counts any usable fixture whose kind is not exactly recorded, so an unknown or synthetic kind can never inflate the recorded count"
  - "Fixture confidences outside the doubt cases sit between 0.84 and 0.93 (messy Augmentin and Pan-D fields between 0.72 and 0.85, kept mixed on purpose)"

patterns-established:
  - "Hand-written fixture contract: fixture_version 1, kind hand_written, provider names SAMPLE_SCRIPTS.md, schema_variant array, endpoint/recorded_at/latency_ms/job_*/upload/image_sha256 all null, plus a provenance note"

requirements-completed: []

duration: 15min
completed: 2026-11-28
---

# Phase 2 Plan 03: Hand-Written Sample Fixtures and One Normaliser Summary

**With no key, picking Printed, Neat or Messy now shows three medicine cards with per-field confidence, each labelled "Hand-written fixture (not recorded output)", and the capability popover never counts them as recorded Sarvam output.**

## Accomplishments

- Three fixtures written by hand from `data/samples/SAMPLE_SCRIPTS.md` with the deliberate doubt the closed-choice flow needs:
  - printed: Dolo 650 with strength 650 at 0.55 ("500 or 650?"), Pan 40 (the Pan 40 / Pan-D pair), Combiflam with no strength, SOS and no duration.
  - neat: "Glucomet 500" at 0.58 (a misread of Glycomet 500), Telma 40 with no food relation, Atorva 10 with no food and no duration.
  - messy: Augmentin 625 Duo with 1-1-1 at 0.45, Pan-D capsule with food AC at 0.62, and Shelcal 500 as the clean one (every field 0.84 or higher).
- `recorded_count` counts only `provenance.kind == "recorded"`; `hand_written_count` is new. The vision detail reads "Hand-written fixtures for N of 3 sample prescriptions (not recorded output)", "Recorded output for N of 3 sample prescriptions", the two joined with a semicolon, or the old "recorded output not yet available" string.
- `cards_from_response` is public and is now the only card builder; `_cards` just passes the fixture's response and `schema_variant`. It returns `[]` for None, a list, a string, a number, `{}`, `{"result": "x"}` and a non-list `medicines`, and invents no value or confidence.
- `scripts/fresh_clone_smoke.sh` requires `has_fixture` for every tile, tolerates missing photos (prints "photos not added yet"), accepts either label on `/api/samples/printed` and says which it saw, and checks the vision capability text.

## Task Commits

1. **Task 1 (tracer): three hand-written fixtures, honest counts and labels** - `1d9e201`
2. **Task 2: cards_from_response and the fresh-clone smoke update** - `083b4f6`

Tracer feedback gate: no `gate="blocking-human"`; the automated verify (targeted tests, then the full suite) was re-run end to end and passed before Task 2 expanded.

## Verification (real counts)

- Targeted run after Task 1: 81 passed, 3 skipped.
- Full suite before the final commit: **807 passed, 3 skipped** (was 782 passed, 6 skipped after 02-02). The 3 fixture checks in `tests/test_demo_assets.py` now run; the 3 remaining skips are the sample-photo checks (photos are a user action).
- `bash scripts/fresh_clone_smoke.sh`: `FRESH CLONE OK`, with output "photos not added yet: printed, neat, messy", "saw the label 'Hand-written fixture (not recorded output)'" and "vision capability: Hand-written fixtures for 3 of 3 sample prescriptions (not recorded output)".
- Acceptance greps: 3 fixture files; `"kind": "hand_written"` once in printed.json; zero fixtures say recorded; `def hand_written_count` once; `image_sha256": null` once in messy.json; `def cards_from_response` once.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Test expectation for the Pan-D card title**
- **Found during:** Task 1
- **Issue:** My new test expected the title "Pan-D"; the existing `_title` appends the strength when the brand does not already contain that number, so the card reads "Pan-D 40".
- **Fix:** The test expects "Pan-D 40". No product code change; the fixture matches the plan (brand "Pan-D", strength "40").
- **Files modified:** tests/test_samples.py
- **Commit:** 1d9e201

Otherwise, plan executed as written. Tests added beyond the plan list: real-data-dir tests for neat and messy doubt, per-field confidence on every real card, mixed recorded plus hand-written counts, the kind-not-provider counting rule, and the RecordedVisionProvider on the real fixtures (answers for sample ids, refuses other ids and any image bytes because no hash is recorded).

## Known Stubs

None in the code. The fixtures themselves are the intentional stand-in for recorded Document AI output (D-16): they are labelled hand-written everywhere they surface and swap for recorded probe output with no code change. The sample photos remain a user action (the viewer still says "Photo not added yet").

## Requirement status

RX-02 is left **pending** in REQUIREMENTS.md. This plan delivers its demo-mode half (every field of every sample medicine carries a confidence level and is shown on the card), but the live extraction path (a caregiver's own photo through Document AI, with the confidences coming from a real provider) is built in later Phase 2 plans, so RX-02 is not satisfied end to end here.

## Threat surface

No new surface. T-02-06 mitigated (recorded_count requires kind recorded, tests assert the capability text never says "Recorded output for" with hand-written fixtures); T-02-07 mitigated (fictional content only, no hash, no headers, the credential header name check still runs over data/); T-02-SC no packages added.

## Self-Check: PASSED

- FOUND: data/samples/fixtures/printed.json, neat.json, messy.json
- FOUND: commits 1d9e201 and 083b4f6 are ancestors of HEAD
