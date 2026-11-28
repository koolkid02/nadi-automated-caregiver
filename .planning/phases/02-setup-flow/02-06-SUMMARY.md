---
phase: 02-setup-flow
plan: 06
subsystem: rx-summary-rules-edit
tags: [tracer, summary, ist-dose-times, sos, unsupported, duplicate-caution, typed-edit, add-remove, provenance]
status: complete

requires:
  - phase: 02-setup-flow
    provides: schedule engine and patterns (02-01), matcher and ingredients (02-02), hand-written fixtures (02-03), reducer and store (02-04), confirmation API and screen (02-05)
provides:
  - app/rx/machine.py: view.summary (dose groups per meal slot, per-medicine times and dates lines, provenance label, sos_note, dup_cautions), the shared `_plan` behind the summary and finalise_rows, SOS and duplicate caution said once before the summary, the unsupported turn with pattern correction, validate_edit, edit_medicine, add_medicine, remove_medicine
  - app/rx/readback.py: times_line, dates_line, dose_groups, count_word, dup_caution
  - app/api/rx_edit.py: POST /api/rx/{id}/medicines, POST /api/rx/{id}/medicines/{mid}/edit, DELETE /api/rx/{id}/medicines/{mid}
  - app/web/js/confirm.js: summary groups and notes, per-card label, Not scheduled section, pattern buttons for an unreadable pattern, inline Edit form, Add medicine, two-tap Remove
affects: [02-07 upcoming doses (summary dates equal saved dates), 02-08 utterance parser (text answers still not accepted by apply_input), 02-09 language switch, 02-13 audio pregeneration (sos_explain and dup_caution phrases need committed audio)]

actuals:
  tokens: 18200
  tasks: 3
  commits: 3
plan_head_before: f523d9b9d4b613b1f801c49d659a2c828d61e748
plan_head_after: b041e046704e781b8135635c5befa3ee9224df53

tech-stack:
  added: []
  patterns:
    - "One calculation (`_plan`: resolve_slots + course_dates with ctx.now and ctx.meals) feeds both the summary preview and finalise_rows, so what the caregiver sees is what is saved"
    - "A typed correction is a pending edit exactly like a tapped one: validated, applied with source caregiver_text, read back, and only an explicit Correct confirms it; Undo restores the snapshot"
    - "Invalid typed fields are 422 {errors: {field: message}} and change nothing; stale version 409; id pattern 404 before any lookup"

key-files:
  created:
    - app/api/rx_edit.py
    - tests/test_summary_rules.py
    - tests/test_rx_edit.py
  modified:
    - app/rx/machine.py
    - app/rx/readback.py
    - app/rx/model.py
    - app/web/js/confirm.js

key-decisions:
  - "The summary shows the real ring time of each slot: before-food at meal-30, after-food and no-instruction at meal+30, bedtime at bedtime. 'after food' is the label of the meal+30 slot for both PC and no-instruction medicines; the per-medicine line says 'after breakfast'"
  - "A caregiver-added card's summary label is 'Added by caregiver' (not the hand-written fixture label), because that card is not fixture data"
  - "Unsupported stays awaiting kind 'confirm' with reason 'unsupported' (as built in 02-04 and used by rx_walk) rather than a new kind 'unsupported'; a new kind 'edit' is used for a blank added card"
  - "A typed brand that matches exactly with no sound-alike partner is settled (caregiver_text); a near, sound-alike or unmatched typed name keeps source 'typed' so the normal doubt questions are still asked (Telma 40 / Telma H)"
  - "A typed form other than tablet or capsule (cream, syrup, ...) makes the medicine unsupported 'form'; only a caregiver-typed form is affected, extraction is untouched"

patterns-established:
  - "Removed cards leave the list on the screen; the view still carries them with status removed"
  - "Remove is two taps on the screen ('Really remove?'); the server has no undo for a removal, Add medicine brings a card back"

requirements-completed: [CONF-03, SCHED-05]

duration: 40min
completed: 2026-11-28
---

# Phase 2 Plan 06: Summary, rules and typed edits Summary

**The summary shows IST dose times per meal slot with each medicine's dates and the hand-written label on every fixture card, Nadi explains SOS once and says the duplicate-ingredient caution once, unsupported medicines can only be kept without reminders or removed, and the caregiver can type a correction, add a missed medicine or remove a wrong one with every change read back.**

## Accomplishments

- Tracer (Task 1): with the app clock at Sat 28 Nov 2026 15:00 IST the printed sample's summary has a Breakfast group (07:30 before food: Pan 40, 08:30 after food: Dolo 650), a Dinner group (21:00 after food: Dolo 650), Dolo 650 "from 28 Nov to 2 Dec", Pan 40 "from 29 Nov to 12 Dec", Combiflam "When needed — no reminder", and "Hand-written fixture (not recorded output)" on all three cards. After confirm the saved medicines rows carry the same dates (a test compares them). An ongoing medicine reads "No end date (ongoing)".
- Rules (Task 2): after the last medicine Nadi says the SOS explanation once, then exactly "Two medicines contain paracetamol — please confirm with your doctor." once, then the summary; reopening and re-confirming a card repeats neither, and the summary keeps both. Pan 40 plus Pan-D gives the pantoprazole caution; no shared ingredient or an unmatched medicine gives none. Weekly, syrup and Lantus (insulin by ingredient even with a tablet form) say "{brand}: I can't schedule this — please ask your doctor or pharmacist." and offer only Keep without reminders or Remove (plus Undo after a typed change); kept ones save empty slots and no dates and sit under "Not scheduled". An unreadable pattern ("1-0-l") also offers the known patterns and then reads back normally. Hindi caution text is pinned.
- Edits (Task 3): typed strength, form, dose, pattern, food, duration and brand use the tap rules (a matched family's strength must be one of its own, duration 1..365 or ongoing, a blank pattern refused, weekly accepted and routed to the unsupported turn). Each valid edit is read back with Correct, Change and Undo change. Add medicine appends an empty "Added by caregiver" card with the cursor on it, waiting for the form; Telma 40 then runs the Telma / Telma H question. Remove drops a card from the list, summary and saved rows and moves on if it was the current one.
- Real-browser check (headless Chrome through CDP against a no-key compose project, since torn down): at 1280 and 375 px the summary shows the groups, notes and labelled cards; Add medicine opened the form, an invalid duration showed its message under the field, the fixed form was read back, the added card reached the summary labelled "Added by caregiver", Remove dropped a card from the list, and Confirm schedule ended on "The schedule is saved." with no console errors. No audio was heard (headless).

## Task Commits

1. **Task 1 (tracer):** `edcba90` feat: tracer summary with IST dose times per meal slot, dates and the hand-written label on every card
2. **Task 2:** `6603501` feat: SOS explained once, unsupported medicines never made daily, one duplicate-ingredient caution
3. **Task 3:** `b041e04` feat: typed corrections, add a missed medicine and remove a wrong one, every change read back

Tracer feedback gate: no `gate="blocking-human"`; the automated verify (summary and flow tests, JS syntax check, full suite) was re-run end to end after Task 1 and passed before Tasks 2 and 3 expanded.

## Verification (real counts)

- `bash scripts/test.sh` full run in the image: **947 passed, 4 skipped** (904 passed, 4 skipped before this plan; +43 new: 20 in test_summary_rules, 23 in test_rx_edit). The 4 skips are unchanged.
- `bash scripts/smoke.sh`: SMOKE OK.
- `node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js`: exit 0. `cat app/web/js/*.js | grep -c innerHTML`: 0. phone.js untouched.
- Acceptance greps: `provenance_label` in machine.py 2 and confirm.js 1, `shared_ingredients` 2, `sos_explained` 2, `Added by caregiver` 1, `pantoprazole` in test_summary_rules.py present, `app/api/rx_edit.py` exists.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 2 - Missing critical functionality] A typed form that is not a tablet or capsule was not unsupported**
- **Found during:** Task 3
- **Issue:** the 02-01 `unsupported_reason` only flags forms listed in shorthand.json (syrup, drops, injection, cream, ...); a typed "foo" or "other" would have been scheduled as a tablet
- **Fix:** `_refresh` in machine.py adds reason "form" when a caregiver-typed form is not tablet or capsule (plural and abbreviation words are normalised first)
- **Files modified:** app/rx/machine.py
- **Commit:** b041e04

**2. [Rule 2] A mistyped clinical pattern could not be taken back**
- **Found during:** Task 3
- **Issue:** typing "weekly" leads to the unsupported turn, where only Keep and Remove existed
- **Fix:** Undo change is offered at the unsupported turn when a pending edit exists
- **Commit:** 6603501 and b041e04

### Plan interpretation

**3. Awaiting kind for unsupported.** Kept as kind `confirm` with reason `unsupported` (built in 02-04, relied on by `rx_walk` and 02-04 tests) instead of a new kind named `unsupported`. A new kind `edit` was added for a blank added card.

**4. Removed cards are hidden on the screen** (the plan says they leave the list); the view still contains them with status removed, which is what the tests pin.

**5. No CSS changes.** app.css is outside this plan's files; the new screen parts reuse existing classes (card, chip, notice, hint, field, field-error, row, stack). The "Hand-written fixture" label is a chip on every summary card.

**6. Summary text is English.** Like the existing card labels and buttons, the summary lines are English; only Nadi's spoken lines are localised (Hindi sos_explain and dup_caution authored in 02-04, not native-reviewed).

## Known limitations

- `dup_cautioned` is one flag per prescription, as specified: if an edit later creates a different shared ingredient after the caution was already spoken, the summary shows the new caution but Nadi does not say it aloud again.
- The summary preview uses the app clock at the moment the summary is built; if the caregiver waits past a ring time before pressing Confirm, the saved start date can be later than the preview.
- Pressing Save with no changed field in the edit form shows "Change at least one field".
- A caregiver-added blank card shows "check" on its empty brand until it is filled in.

## Requirements

Marked complete: **CONF-03** (every correction, tapped or typed, is read back and needs an explicit Correct) and **SCHED-05** (unsupported medicines are flagged, never defaulted to daily, only kept without reminders or removed; an unreadable pattern is correctable).

Left **Pending**, and why:
- CONF-06: tap and the typed edit form work, but a typed or spoken answer to Nadi's question (utterance parsing) is plan 02-08, and `apply_input` still refuses type "text".
- CONF-07: the caution is built, spoken once and shown on the summary, but no committed audio exists for the phrase yet (02-13) and a device may have no Hindi voice, as with CONF-01.
- SCHED-02: the summary groups doses per meal slot with the correct ring times, but the shared before-food and after-food calls themselves are Phase 3.
- SCHED-03: SOS medicines save empty slots and Nadi explains it once, but "no reminder" is only exercised by the schedule consumers in 02-07 and Phase 3, and the line has the same audio dependency as CONF-07.

## Threat Flags

None. The new routes take only typed field strings (bounded length, validated, never evaluated) behind id-pattern and version checks; no new network, auth or file surface.

## Self-Check: PASSED

- Files present: app/api/rx_edit.py, tests/test_summary_rules.py, tests/test_rx_edit.py, app/rx/machine.py, app/rx/readback.py, app/rx/model.py, app/web/js/confirm.js.
- Commits present on main: edcba90, 6603501, b041e04.
