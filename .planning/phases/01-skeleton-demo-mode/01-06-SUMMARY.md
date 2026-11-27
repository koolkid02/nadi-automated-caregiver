---
phase: 01-skeleton-demo-mode
plan: 06
subsystem: ui
tags: [sample-viewer, document-ai, fixtures, provenance, confidence, demo-mode, fastapi, vanilla-js]

requires:
  - phase: 01-02
    provides: "Setup page with the #samples-section container, UI kit classes (.tile, .thumb, .overlay, .conf--*)"
  - phase: 01-03
    provides: "Probe fixture contract (fixture_version 1, provenance, response, error), Document AI schemas"
provides:
  - "app/samples.py: allowlist of the three samples, fixture loading, normalisation of any recorded shape to SampleView"
  - "GET /api/samples, /api/samples/{id}, /api/samples/{id}/image (allowlisted ids only)"
  - "samples.js on the Setup page: three tiles, photo with tap-to-zoom, one card per medicine with confidence"
  - "RecordedVisionProvider (demo VisionProvider): recorded output for the three samples or an exact image hash only"
affects: [01-07, 02-confirmation]

actuals:
  tokens: 10500
  tasks: 2
  commits: 3
plan_head_before: 7a45ffdf3e2ebcf3377f96b6ba43d3646624786e
plan_head_after: ab02d70fcb7cdbf6e517c1502a029c9d64b1b385

coverage:
  - deliverable: "Setup page shows three sample tiles; picking one shows the photo beside one card per medicine with brand, strength, pattern, food, duration and a confidence indicator"
    verification:
      - {kind: test, ref: "tests/test_samples.py#test_synthetic_fixture_gives_three_cards_in_prescription_order", status: pass}
      - {kind: test, ref: "tests/test_samples.py#test_cards_carry_confidence_levels_and_not_read", status: pass}
    human_judgment: true
    rationale: "Layout, readability at 375 px and the look of the cards were not viewed in a browser; the plan's human-check is still open"
  - deliverable: "Missing, recorded-error and null-field states say so and show no substitute data"
    verification:
      - {kind: test, ref: "tests/test_samples.py#test_missing_fixture_says_not_available_and_shows_nothing_else", status: pass}
      - {kind: test, ref: "tests/test_samples.py#test_recorded_error_becomes_an_error_view_with_no_cards", status: pass}
    human_judgment: false
  - deliverable: "Provenance line on every card set; anything not recorded says 'Hand-written fixture (not recorded output)' (D-14)"
    verification:
      - {kind: test, ref: "tests/test_samples.py#test_provenance_is_recorded_only_when_kind_is_recorded", status: pass}
      - {kind: test, ref: "tests/test_samples.py#test_any_other_kind_keeps_the_hand_written_label", status: pass}
    human_judgment: false
  - deliverable: "Normaliser reads the array schema, the flat six-slot schema, nested and dotted confidence keys, and reports 'confidence not given' when there is none"
    verification:
      - {kind: test, ref: "tests/test_samples.py#test_flat_schema_gives_one_card_per_non_empty_slot_in_slot_order", status: pass}
      - {kind: test, ref: "tests/test_samples.py#test_dotted_annotation_keys_give_the_same_confidences_as_nested", status: pass}
      - {kind: test, ref: "tests/test_samples.py#test_no_annotations_means_every_level_is_none_and_nothing_is_invented", status: pass}
    human_judgment: false
  - deliverable: "Demo Vision provider returns canned output only for the three sample ids or an exact recorded image hash"
    verification:
      - {kind: test, ref: "tests/test_samples.py#test_provider_refuses_any_other_bytes", status: pass}
      - {kind: test, ref: "tests/test_samples.py#test_provider_refuses_an_unknown_sample_id", status: pass}
    human_judgment: false
  - deliverable: "Tap-to-zoom overlay closes on tap or Escape and returns focus to the thumbnail"
    verification:
      - {kind: test, ref: "tests/test_samples.py#test_viewer_js_has_zoom_overlay_that_closes_on_tap_or_escape", status: pass}
    human_judgment: true
    rationale: "The test only checks the module contains the overlay and Escape handling; the behaviour itself needs a browser"

tech-stack:
  added: []
  patterns:
    - "Every id is checked against SAMPLES before any path is built; routes return 404 'unknown sample' otherwise"
    - "Fixture values are shown as recorded: no correction, no guessing, a confidence outside 0..1 counts as not given"
    - "Anything whose provenance.kind is not 'recorded' carries the hand-written label, with no way to hide it"
    - "Viewer DOM is createElement/textContent only because fixture strings are untrusted OCR text"

key-files:
  created:
    - app/samples.py
    - app/api/samples.py
    - app/providers/demo_vision.py
    - app/web/js/samples.js
    - tests/fixtures/docai_extract_synthetic.json
    - tests/test_samples.py
  modified:
    - app/web/js/setup.js
    - app/web/css/app.css

key-decisions:
  - "A recorded fixture that contains an error becomes status 'error' with the message 'Recorded result: extraction failed (HTTP {status}: {message})'; the HTTP part is dropped when the recorded status is null (a timeout), so it never reads 'HTTP None'"
  - "A confidence is accepted only as a number in 0..1 (bare or under 'confidence'); anything else, including a boolean or 1.7, reads as 'confidence not given' rather than being rescaled"
  - "Card title is '{brand} {strength}' but drops the strength when its number already appears in the brand, so 'Dolo 650' with strength 650 reads 'Dolo 650'; the card body still lists both fields as recorded"
  - "RecordedVisionProvider never returns a recorded error or an empty response as output; it raises NotASampleError instead"

patterns-established:
  - "Plan 01-07 must wire RecordedVisionProvider as the demo VisionProvider; it returns the stored response whatever the provenance kind is, so the UI, not the provider, carries the provenance label"

requirements-completed: []

duration: 5 min
completed: 2026-11-28
status: complete
---

# Phase 1 Plan 06: Sample Prescription Viewer Summary

**Setup-page viewer that turns a recorded Document AI fixture (array or flat schema, nested or dotted confidences, or a recorded error) into photo-beside-medicine-cards with an honest provenance line, plus a demo Vision provider that structurally cannot return canned output for anything but the three samples.**

RX-03 is deliberately left pending in REQUIREMENTS.md: the viewer works, but the real recorded fixtures and photos only exist after the probe run in plan 01-07. Until then each tile says "Recorded output not available yet".

## What you do next

1. Plan 01-07 produces the real photos and recorded fixtures with you; the viewer reads `data/samples/{id}.jpg` and `data/samples/fixtures/{id}.json` as they are.
2. When you want to see it: temporarily copy `tests/fixtures/docai_extract_synthetic.json` to `data/samples/fixtures/printed.json` and any JPEG to `data/samples/printed.jpg`, run `docker compose up --build`, open http://localhost:8000/setup at laptop width and at 375 px, then delete both files (they must not be committed). Expected: three tiles, Printed shows the photo beside Dolo 650, Pan 40, Combiflam; the provenance line reads "Hand-written fixture (not recorded output)"; tapping the photo zooms it and tapping again closes it; Neat and Messy say "Recorded output not available yet".

## Accomplishments

- Tracer (Task 1, a4aa163): `/api/samples` returns exactly printed, neat, messy in order. `/api/samples/{id}` returns a missing view when there is no fixture, otherwise ordered medicine cards with per-field confidence levels (high at 0.8 and above, medium at 0.5 and above, low below, none when not given) and a provenance line. `GET /api/samples/{id}/image` serves the JPEG or 404. `samples.js` is mounted on `#samples-section`. Tracer gate: `bash scripts/test.sh tests/test_samples.py` and the JS syntax check were re-run on the committed tree before Task 2 (15 passed, JS clean).
- Task 2 (TDD): RED 5108726, GREEN ab02d70. The viewer now reads the flat six-slot schema (one card per slot with any value, in slot order, confidences from `m{n}_{field}`), dotted annotation keys (`medicines[0].brand`, `medicines.0.brand`), bare-number confidences, and recorded errors. `RecordedVisionProvider` answers for a sample id with a usable fixture, or for image bytes whose sha256 equals a fixture's `provenance.image_sha256`; everything else raises `NotASampleError("Demo mode: pick one of the sample prescriptions, or add an API key to read your own.")`. The zoom overlay closes on tap or Escape and returns focus to the thumbnail button.
- Prohibition checks (RX-03): tests assert the hand-written label for every provenance kind except `recorded`, and that canned output is refused for unknown ids, unknown bytes, a sample with no fixture, a fixture with a recorded error, and a fixture with no recorded image hash.

## Task Commits

1. Task 1 (tracer): a4aa163 `feat(01-06): sample viewer tracer, tiles to photo and medicine cards from the recorded fixture`
2. Task 2 RED: 5108726 `test(01-06): failing tests for flat schema, dotted confidences, recorded errors and the demo Vision provider (RED)`
3. Task 2 GREEN: ab02d70 `feat(01-06): viewer handles flat schema, dotted confidences and recorded errors; demo Vision provider for the three samples only (GREEN)`

## TDD Gate Compliance

- RED: 15 of 39 tests failed on the committed RED tree, covering dotted keys, flat schema, recorded error, API error view, the provider and the zoom module. Target test `tests.test_samples#test_recorded_error_becomes_an_error_view_with_no_cards` was validated with `gsd_run check tdd-red-evidence` on a JUnit XML report from the real run: `RED_EVIDENCE_OK`, reason `target_test_failed`.
- Semantic assessment: the target ran and failed on the planned assertion (`assert 'ok' == 'error'`), because `normalize_fixture` ignored the recorded error. It is not a collection, import or fixture fault. The provider tests fail with a missing-module import at test run time by design (the module is imported inside each test so the viewer tests still run); the dotted, flat and error tests are the assertion-level RED.
- GREEN: all 39 tests pass after implementation. No REFACTOR commit was needed.
- Several tests in the RED set pass before implementation on purpose (no annotations, out-of-range confidences, array order, fixture values never corrected). They guard behaviour that Task 1 already had and that the GREEN changes must not break.

## Verification

- `bash scripts/test.sh tests/test_samples.py`: 39 passed. Full `bash scripts/test.sh`: 240 passed (201 at dispatch plus 39 new).
- `node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js`: exit 0, no SYNTAX line.
- `bash scripts/smoke.sh`: SMOKE OK.
- Acceptance greps: `Hand-written fixture (not recorded output)` in samples.py 1; `Recorded output not available yet` in api/samples.py 1; `"hand_written"` in the synthetic fixture 1; `mountSamples` in setup.js 2; `innerHTML` across app/web/js 0; `class NotASampleError` 1; `image_sha256` in demo_vision.py 1; `Recorded result: extraction failed` in samples.py 1; `def test_` in test_samples.py 30; `git ls-files --error-unmatch data/samples/fixtures/printed.json` exits 1; `git status --porcelain data/samples/fixtures` empty.
- Not run: the plan's human-check (browser at laptop width and 375 px). See Deferred Issues.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 3 - Blocking] Layout classes were not in the UI kit**
- **Found during:** Task 1
- **Issue:** The plan relies on existing classes, but the two-column photo and cards area that stacks on narrow screens, the three-tile grid and the thumbnail size cap have no CSS. `app/web/css/app.css` was not in the plan's file list.
- **Fix:** Added `.sample-tiles`, `.tile__img`, `.sample-layout` (single column, two columns from 560 px) and `.thumb-btn`.
- **Files modified:** `app/web/css/app.css`
- **Commits:** a4aa163, ab02d70

**2. [Rule 2 - Missing critical] A corrupt fixture file would have been a 500**
- **Found during:** Task 1
- **Issue:** `load_fixture` raises on invalid JSON; an unhandled error would break the Setup page for that tile.
- **Fix:** `load_fixture` raises `ValueError` for non-JSON or non-object files and the route turns it into an error view ("The recorded fixture file could not be read"), covered by a test. Nothing is substituted.
- **Files modified:** `app/samples.py`, `app/api/samples.py`
- **Commit:** a4aa163

**3. [Rule 1 - Bug] Card title read "Dolo 650 650"**
- **Found during:** Task 1
- **Issue:** The plan's header "{brand} {strength}" duplicates the number when the brand already includes it (the plan's own example is "Dolo 650").
- **Fix:** The header drops the strength when its number already appears in the brand. The body still shows both fields exactly as recorded.
- **Files modified:** `app/samples.py`
- **Commit:** a4aa163

**4. [Rule 3 - Blocking] `normalize_fixture` signature and the "not available" message location**
- **Found during:** Task 1
- **Issue:** The acceptance check wants the string `Recorded output not available yet` in `app/api/samples.py`, so the message constant lives there rather than in `app/samples.py`. `normalize_fixture(fixture)` also gained an optional `sample_id` so the route labels the view by the id it looked up, not an id inside the file.
- **Fix:** As described; the documented one-argument call still works.
- **Files modified:** `app/samples.py`, `app/api/samples.py`
- **Commit:** a4aa163

**Total deviations:** 4 auto-fixed (1 Rule 1, 1 Rule 2, 2 Rule 3). **Impact:** none on scope or behaviour the plan specified.

## Known Stubs

None. The "Recorded output not available yet" state is intended behaviour until plan 01-07 produces the real fixtures; no data is faked. The synthetic fixture lives only under `tests/fixtures/` and is labelled hand-written.

## Deferred Issues

- Human-check not done: layout, zoom and card readability at laptop width and 375 px were not viewed in a browser (the executor cannot view one). Logged in `.planning/WINDOWS.md` as an unrun verify.
- `RecordedVisionProvider` returns the stored response whatever the fixture's provenance kind is. A hand-written fixture with a matching image hash would be returned as output; the label travels with the fixture view, not the provider. Plan 01-07 should keep the provenance label wherever it surfaces provider output.
- The array-field annotation shape in the live Document AI response is still unverified; the viewer accepts nested, dotted and flat shapes and shows "confidence not given" for anything else. The probe in plan 01-07 settles which shape is real.
- Starlette `TestClient` httpx deprecation warning (carried over, out of scope).

## Threat Flags

None beyond the plan's threat model. Mitigations done: T-01-22 (canned output only for the 3 ids or an exact sha256 match, tested), T-01-23 (textContent only, zero `innerHTML` across `app/web/js`), T-01-24 (id checked against SAMPLES before any path is built, traversal-style ids tested), T-01-SC (no packages added).

## Self-Check: PASSED

- Files exist: app/samples.py, app/api/samples.py, app/providers/demo_vision.py, app/web/js/samples.js, tests/fixtures/docai_extract_synthetic.json, tests/test_samples.py.
- Commits a4aa163, 5108726 and ab02d70 are ancestors of HEAD.
- `bash scripts/test.sh` runs 240 passed; `bash scripts/smoke.sh` prints SMOKE OK.
