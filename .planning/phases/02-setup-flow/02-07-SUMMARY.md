---
phase: 02-setup-flow
plan: 07
subsystem: dashboard-upcoming-doses
tags: [tracer, dashboard, upcoming-doses, ist, provenance, d-16, sos, not-scheduled]
status: complete

requires:
  - phase: 02-setup-flow
    provides: schedule engine upcoming() and MedSpec (02-01), medicines rows and store (02-04), confirm route publishing schedule.changed (02-05), readback helpers and the summary's honesty labels (02-06)
provides:
  - app/api/schedule.py: GET /api/schedule/upcoming?limit= (1..20, else 422) returning groups (day, IST time, meal, phase, medicines with count and food labels), sos, not_scheduled, provenance_notes and empty_reason
  - app/rx/store.py: active_medicines, med_specs (skips SOS, unsupported and dateless rows), provenance_label
  - app/web/js/upcoming.js: mountUpcoming(el), refetching on schedule.changed and clock.changed
  - dashboard "Upcoming doses" card (also shown, with its plain reason, when there is no profile)
  - CSS .upcoming and .provenance-note
affects: [phase 3 dashboard adherence (DASH-01 stays consent-gated, upcoming doses are not), 02-13 phrase and audio work (none), phase verification of DASH-02, SCHED-02, SCHED-03]

actuals:
  tokens: 5000
  tasks: 2
  commits: 3
plan_head_before: c45b7ea4dd755f4bdcd4b3b376d95641289a7a29
plan_head_after: 53ce0f9f094021e233e3c840eab5adb058251fe3

tech-stack:
  added: []
  patterns:
    - "The dashboard does no time maths: the endpoint feeds the saved rows through the same engine and the same readback labels (when_label, short_date, format_ist) the summary uses, so a dose time on the dashboard equals the one the caregiver confirmed"
    - "Provenance on every entry plus a de-duplicated provenance_notes list: the card says the source once at the top and labels single medicines only when their source differs from the note"

key-files:
  created:
    - app/api/schedule.py
    - app/web/js/upcoming.js
    - tests/test_upcoming_api.py
  modified:
    - app/rx/store.py
    - app/rx/readback.py
    - app/web/js/dashboard.js
    - app/web/css/app.css
    - tests/test_pages.py

key-decisions:
  - "Reused, not duplicated, the dose-time logic: ring times and grouping come from engine.upcoming, the 'after dinner' / 'at bedtime' wording from readback.when_label (renamed from the private _when, two call sites), dates from readback.short_date. 02-06's `_plan` works on in-session Medicine objects; the dashboard reads the saved rows, whose slots, food and dates `_plan` already produced, so it feeds engine.upcoming directly"
  - "A caregiver-added medicine carries 'Added by caregiver' (the summary card's wording from 02-06) instead of the hand-written fixture label, because it is not fixture data; its provenance_kind stays the column value"
  - "When scheduled medicines exist but nothing rings in the 3-day horizon, empty_reason is 'No doses are due in the next 3 days' (not in the plan, needed so the card never renders blank)"
  - "Group entries also carry time_label (HH:MM) and the endpoint is async like the other routes; patient id is 1 (single-patient app, as 02-05 already assumes)"

patterns-established:
  - "A card whose data can come from a hand-written fixture renders the label from the API response (provenance_notes), never from a hard-coded string in the JS"

requirements-completed: []

duration: 25min
completed: 2026-11-28
---

# Phase 2 Plan 07: Dashboard upcoming doses with the hand-written label Summary

**The caregiver dashboard now lists the next dose groups from the confirmed schedule in IST (with "When needed (no reminder)" and "Not scheduled" lists), and always shows "Hand-written fixture (not recorded output)" when any listed medicine came from a fixture.**

## What was built

- **Task 1 (tracer), commit afb7abe.** `GET /api/schedule/upcoming` reads the profile, the active medicines and the app clock, builds engine specs and returns the next groups ("Sat 28 Nov", "21:00", "after dinner", "Glycomet 500 (1 tablet)"). Walking the neat sample at Sat 28 Nov 2026 15:00 IST gives 21:00 after dinner (Glycomet 500), 22:00 at bedtime (Atorva 10), then Sun 29 Nov 08:30 after breakfast (Glycomet 500 and Telma 40; Telma has no food instruction so it joins the after-food group, D-07). No profile gives "Save a patient profile first", no confirmed prescription gives "No confirmed prescription yet". `upcoming.js` and the dashboard card refetch on `schedule.changed` and `clock.changed`.
- **Task 2 (TDD), commit c72b1b9.** RED first: four of the new tests failed before the code (the SOS test already passed since Task 1 listed SOS). Every medicine in groups, sos and not_scheduled now has `provenance_kind` and `provenance_label`; `provenance_notes` lists each distinct label once. Hand-written gives "Hand-written fixture (not recorded output)", recorded gives "Recorded Sarvam Document AI output", live gives null and adds no note. The card prints each note once at the top as `.provenance-note`; a medicine gets its own bracketed label only when its source is not already the single note. Combiflam (SOS) is in `sos` with "When needed — no reminder" and in no group; a "weekly" unsupported row (inserted through `store.finalise` in the test) is in `not_scheduled` with the pharmacist line and in no group. Tests pin the response and the served JS and CSS source. `"upcoming"` added to the served-modules test.
- **Deviation commit 53ce0f9.** See below.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 2 - Honesty/correctness] Caregiver-added medicines were labelled as hand-written fixtures**
- **Found during:** Task 2 review against 02-06's summary (its decision: an added card shows "Added by caregiver", not the fixture label)
- **Issue:** Labelling by `provenance_kind` alone would call a medicine the caregiver typed into a hand-written prescription a "hand-written fixture", and would disagree with the label the same card had on the summary screen.
- **Fix:** `_entry` uses `ADDED_LABEL` ("Added by caregiver") when `origin == "caregiver"`, else the kind label. A test confirms the mixed case gives both notes and labels each medicine.
- **Files modified:** app/api/schedule.py, tests/test_upcoming_api.py
- **Commit:** 53ce0f9

**2. [Rule 3 - Blocking] `readback._when` was private**
- **Issue:** The dashboard needs the same "after dinner" wording as the summary; importing a private name across modules was the alternative to duplicating it.
- **Fix:** Renamed to the public `when_label` (definition plus one call site). No behaviour change; all 02-06 tests still pass.
- **Commit:** afb7abe

Plan order note: Task 1's commit does not yet carry provenance fields (Task 2 adds them), so the tracer commit is not a release point on its own; both landed in this run.

## Verification

- `bash scripts/test.sh` (full suite, untruncated): **959 passed, 4 skipped** (947 passed, 4 skipped after 02-06; plus 12 new: 11 in tests/test_upcoming_api.py and the `upcoming` module case in tests/test_pages.py).
- `node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js`: exit 0.
- `bash scripts/smoke.sh`: SMOKE OK (run after the last code change).
- Acceptance greps: `/api/schedule/upcoming` in schedule.py 1, `mountUpcoming` in dashboard.js 2, `schedule.changed` in upcoming.js 1, `provenance_label` in schedule.py 3, `provenance_notes` in upcoming.js 1, hand-written label text in the test file 1, `"upcoming"` in test_pages.py 1, `innerHTML` across app/web/js 0.
- No Sarvam calls were made; tests and smoke ran with `SARVAM_API_KEY` empty; `.env` was not read.

## Known Stubs

None. Every field on the card comes from the saved medicines rows.

## Open items

- **Human check not done (needs a browser):** with `SARVAM_API_KEY= docker compose up --build`, confirm the printed sample, open /dashboard, press Next slot once, and check the card layout, the label, Combiflam under "When needed (no reminder)" and that the list moves on. The JS is covered by a syntax check and source pins, not by a rendering test.
- **Requirements left pending in REQUIREMENTS.md:** DASH-02 (the visual check above has not been done; the API half is tested), SCHED-02 and SCHED-03 (this plan only shows the grouping and the SOS list on the dashboard; 02-06 also lists them and left them pending, and the calls that ring per group are Phase 3). The phase verifier can close them.

## Threat Flags

None. The new route is read-only, behind the existing Host and same-origin guards, and returns the caregiver's own setup data (T-02-16 accepted). T-02-17 is mitigated: label on every entry, a note on the card, response and served JS pinned by tests. T-02-SC: no packages added.

## Self-Check: PASSED

- FOUND: app/api/schedule.py, app/web/js/upcoming.js, tests/test_upcoming_api.py
- FOUND commits: afb7abe, c72b1b9, 53ce0f9 (all ancestors of HEAD)
