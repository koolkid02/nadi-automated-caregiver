---
phase: 02-setup-flow
plan: 05
subsystem: rx-api-ui
tags: [tracer, api, confirmation-screen, photo-lifecycle, janitor, closed-choice, voice-io, provenance]
status: complete

requires:
  - phase: 02-setup-flow
    provides: schedule engine (02-01), matcher and doubt policy (02-02), hand-written fixtures (02-03), reducer and store (02-04)
provides:
  - app/api/rx.py: POST /api/rx/sample/{id}, GET /api/rx/active, GET /api/rx/{id}, POST answer, confirm, reopen, abandon, GET photo; helpers build_ctx and respond
  - app/web/js/voice_io.js (unlockAudio, speak, stopSpeaking) and app/web/js/confirm.js (mountConfirm)
  - samples.js tile select starts a session and resumes GET /api/rx/active
  - startup janitor call in the lifespan (app/main.py run_janitor)
  - tests/conftest.py fixtures rx_env, rx_open, rx_client, rx_walk (reused by later plans and the 02-13 smoke)
  - CSS .card--current, .field--doubt, .rx-line, .rx-options, .rx-summary, .rx-provenance, .tag--check
affects: [02-06 duplicate caution and SOS speech, 02-07 upcoming doses (listens for schedule.changed), 02-08 utterance parser, 02-09 language switch, 02-11 and 02-12 live photo, 02-13 audio pregeneration and smoke]

actuals:
  tokens: 17900
  tasks: 3
  commits: 3
plan_head_before: 7b0ac2579027318412971f0e146e202e8544326d
plan_head_after: 7c7498c1c9e8b90c50123d6b310f9334913c9ee4

tech-stack:
  added: []
  patterns:
    - "Each route opens its own connection, loads the session, applies one input, saves with a version check, closes, and only then voices the lines (gather over tts.audio_url, a failed lookup becomes no audio, never a 500)"
    - "Commit first, unlink second: confirm writes rows, publishes schedule.changed, then deletes the copy; a failed unlink is logged and swept by the janitor"
    - "The server decorates the reducer's view (provenance_line, photo_url, ingredients_line, origin_label) so the screen never decides anything"
    - "One matcher per loaded reference data, cached on app.state"

key-files:
  created:
    - app/api/rx.py
    - app/web/js/confirm.js
    - app/web/js/voice_io.js
    - tests/test_rx_flow.py
    - tests/test_photo_lifecycle.py
  modified:
    - app/main.py
    - app/web/js/samples.js
    - app/web/css/app.css
    - tests/conftest.py
    - tests/test_pages.py

key-decisions:
  - "Orchestrator decision honoured: an unmatched brand kept as written is still read back with 'Is that correct?' before it is confirmed (no change to 02-04 behaviour)"
  - "The conversation block (Nadi's line, options, Confirm schedule, Hear again, Start over) sits above the photo and list so on a phone the question is never scrolled away behind the photo"
  - "A restored screen (reload, restart) shows captions only and a Hear again button; it never autoplays because there is no tap to unlock audio"
  - "Start over and a second sample both abandon (commit) and then delete the copy; a confirmed or superseded prescription cannot be abandoned (409)"
  - "The photo on the confirmation screen opens the existing zoom overlay in samples.js (passed in as a callback), so the overlay and Escape handling stay in one place"

patterns-established:
  - "Stale screen is 409 (version), an option that was not offered or a refused move is 422, unknown ids are 404 before any SQL or path"
  - "rx_walk(client, turn): Correct at read-backs, the value as read at a field (else the first option), the first option at a duration, Keep at an unmatched name or an unsupported medicine"

requirements-completed: [CONF-04, CONF-08]

duration: 14min
completed: 2026-11-28
---

# Phase 2 Plan 05: The Phase Tracer Summary

**By tap, a caregiver picks a sample, hears Nadi read each medicine one sentence at a time beside the photo, answers every doubtful field as a closed choice, confirms the summary, and a dated schedule is saved while the photo copy is deleted.**

## Accomplishments

- Tracer (Task 1): `POST /api/rx/sample/printed` returns the first turn ("Dolo, one tablet, in the morning and at night, after food, for 5 days." then "Which strength: 500 or 650?", with 650 nowhere before the question). Walking the printed sample to the summary and confirming writes three `hand_written` rows (Dolo 650 from 28 Nov to 2 Dec, Pan 40, Combiflam SOS with empty slots), publishes `schedule.changed`, deletes the uploads copy and leaves `samples/printed.jpg` byte-identical. A stale `expected_version` is 409, an option that was not offered is 422, a bare yes at a closed choice only re-asks.
- Persistence and privacy (Task 2): reopen (D-03), Start over, `GET /api/rx/active`, a second sample abandoning the first and deleting its copy, the lifespan janitor, and the `rx_walk` fixture. Pinned by tests: confirm leaves `uploads/` empty and photo 404; a failed confirm keeps the photo; Start over deletes it; a restart resumes the same question and removes an orphan upload; a prescription idle two days is abandoned with its photo at startup; ids that fail the pattern are 404 before any filesystem access.
- Screen (Task 3): current card highlighted and scrolled into view, doubtful fields carry a "check" word plus a tinted bar (never colour alone), confirmed cards say Confirmed and say "Tap to change this one", tapping a card reopens it (keyboard too), Start over, and the label "Hand-written fixture (not recorded output)" sits on top (D-16). Field provenance is a word, not an invented score: "set by you" for a caregiver answer, "from Nadi's medicine list" for a match.
- Real-browser check (headless Chrome through CDP against a no-key `docker compose` project, since torn down): at 1280 and 375 px the screen renders with the photo placeholder, label, highlighted card and check tags; tapping 650 then Correct moved to Pan 40 with Dolo shown as Confirmed and "set by you"; a scripted tap-through of every question and Confirm schedule ended on "The schedule is saved." with `GET /api/rx/active` returning 204 and no console errors. No audio was heard (headless).

## Task Commits

1. **Task 1 (tracer):** `7213cd0` feat: tracer from sample tile to saved schedule by tap, photo copy deleted after confirm
2. **Task 2:** `acc568c` feat: the photo lives only until confirm; reopen, start over, resume and the startup janitor
3. **Task 3:** `7c7498c` feat: confirmation screen at phone and laptop width

Tracer feedback gate: no `gate="blocking-human"`; the automated verify (rx_flow and samples tests, JS syntax check, `scripts/smoke.sh`) was re-run end to end after Task 1 and passed before Tasks 2 and 3 expanded.

## Verification (real counts)

- `bash scripts/test.sh` full run in the image: **904 passed, 4 skipped** (879 passed, 4 skipped before this plan; +25 new: 12 rx_flow, 8 photo_lifecycle, 3 source pins in test_pages and the two new modules in test_js_modules_are_served). The 4 skips are unchanged (3 sample-photo checks, 1 phrase-audio check waiting for plan 02-13).
- `bash scripts/smoke.sh`: SMOKE OK (also after Task 1).
- `node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js`: exit 0. `cat app/web/js/*.js | grep -c innerHTML`: 0. `git diff eedbb43 -- app/web/js/phone.js app/web/js/probe.js`: empty.
- Acceptance greps: `/api/rx/sample/{sample_id}` in rx.py 1, `schedule.changed` in rx.py 1, `export function mountConfirm` 1, `/api/rx/sample/` in samples.js 1, `janitor` in main.py 4, `/abandon` 1, `/reopen` 1, `def rx_walk` 1, `/api/rx/active` in samples.js 1, `card--current` and `field--doubt` in app.css 1 each, `"confirm"` in test_pages.py 1.
- Mutation checks (not committed): removing the `delete_photo` call after confirm and the `run_janitor` call made 4 tests fail (tracer, confirm-leaves-no-photo, restart and orphan, stale at startup). Reverted.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Doubtful "check" tag ran into the confidence word**
- **Found during:** Task 3, headless-Chrome screenshot
- **Issue:** the tag text's leading space collapsed inside an inline-block, so "medium" and "check" touched
- **Fix:** `.tag { margin-left: 8px }`
- **Files modified:** app/web/css/app.css
- **Commit:** 7c7498c

### Plan interpretation

**2. Resume without sound.** A restored confirmation (page reload, restart) shows the current question as a caption and a "Hear again" button but does not speak by itself, because browsers refuse audio without a tap. Picking a tile and every answer do speak.

**3. The 02-04 interpretation on Keep as written** was settled by the orchestrator (keep reading it back); no code change here.

**4. The `respond` helper takes the RxTurn** (`respond(request, rx_id, session, turn, ctx)`) rather than a bare says list, so one place decorates the view and voices the lines. Same behaviour as described.

## Requirements

Marked complete: **CONF-04** (closed choices cannot be passed by a bare yes, now true through the tap screen and the API) and **CONF-08** (summary, confirm, schedule rows).

Left **Pending**, and why:
- RX-02: every card shows each field with confidence and the matched ingredients, but extraction is still the hand-written fixtures; the live read is 02-11 and 02-12.
- RX-05: the copy is deleted after confirm, on Start over and at startup, proven by tests; but a caregiver cannot upload a real photo yet (02-11, 02-12), so the requirement is not true for the photos it is about.
- CONF-01: read aloud one at a time beside the photo works with the browser voice or committed audio when present, but no committed audio exists for the new phrases (02-13) and a device may have no Hindi voice (captions then carry it).
- CONF-06: tap works; typed answers are plan 02-08.
- VOICE-01: Hindi lines are spoken only through a browser voice until 02-13 pre-generates audio; not heard in this run.

## Known Stubs

None in the code. The sample photos (`data/samples/*.jpg`) are not in the repo (a user action, unchanged), so the screen shows "Photo not added yet" in a fresh clone; the flow works either way.

## Notes for later plans

- The human-check in Task 3 (listen to the read-back, Hindi run, 375 px by eye) is only partly done: layout and flow were verified in headless Chrome, audio and the Hindi voice were not. Worth ten minutes by ear before the deck.
- `POST /answer` already accepts `type: "intent"` and `"text"`; the reducer re-asks for intents at a closed choice and refuses text for now, so 02-08 only has to add its parser in front of `apply_input`.
- `GET /api/rx/{id}` returns `{status, view{photo_url, error}}` with no `say` or `awaiting` for extracting, failed, abandoned and superseded prescriptions; the screen shows "no longer being confirmed" for those, so 02-11 and 02-12 add their own state display in confirm.js.
- 02-07 can subscribe to `schedule.changed` (data: `{prescription_id}`); `rx_walk` is in tests/conftest.py.
- Option labels are shown as stored by the reducer; a language switch (02-09) must re-localise them server-side.

## Threat Flags

None. New endpoints are all under `/api/rx/*` and covered by T-02-11 to T-02-13 (ids checked before SQL or paths, option allowlist, textContent only, `data/samples` read-only, commit then unlink). T-02-SC: no packages added.

## Self-Check: PASSED

Files exist: app/api/rx.py, app/web/js/confirm.js, app/web/js/voice_io.js, tests/test_rx_flow.py, tests/test_photo_lifecycle.py. Commits 7213cd0, acc568c, 7c7498c are ancestors of HEAD; `git rev-list --count 7b0ac25..HEAD` is 3 before this summary.
