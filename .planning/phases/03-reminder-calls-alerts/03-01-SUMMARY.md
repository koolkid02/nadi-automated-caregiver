---
phase: 03-reminder-calls-alerts
plan: 01
subsystem: dose-calls
tags: [dose-calls, reminders, tick, dose_slots, re-call, sqlite, fastapi, phone-js]
status: complete

requires:
  - phase: 02.1-chat-setup
    provides: "the setup call, its turn contract (Say, OptionOut, TurnOut), the saved schedule (medicines rows, ring engine) and the stateless 5 s tick"
  - phase: 02-setup-flow
    provides: "app/schedule/engine.py (rings_between, group_rings), app/rx/store.py (active_medicines, med_specs), readback.fill and when_label"
provides:
  - "dose_slots table and the partial unique index ux_calls_dose: one ring per (ring group, attempt)"
  - "app/calls/dose.py: pure dose-call script (DoseItem, items_for_group, options, slot_label, opening, closing, DOSE_LABELS)"
  - "app/calls/dose_store.py: due, place, settle, _finish, current_turn, patient_turns, next_event, clear, group_key, schedule_start"
  - "the tick's dose path (settle first, ring the earliest due group or re-call); the Phase 1 test call is retired once a schedule exists"
  - "POST /api/calls/{call_id}/dose-reply and the dose call card on the simulated phone (Taken / Not yet by tap)"
  - "the dose and alert phrase table in en and hi (13 ids), the dose call outcome vocabulary, WR-03 fixed for every call kind"
  - "tests/test_dose_flow.py (agree_setup, reach_meds helpers) and tests/test_dose_tick.py"
affects: [03-02, 03-03, 03-04, 03-05, 03-06, 03-07, 03-08]

actuals:
  tokens: 16800
  tasks: 2
  commits: 3
plan_head_before: fbaa4790e4545ad4a13792dfd55ab5e28a5f5296
plan_head_after: bfaf463cfb0402a553708913793205bb88944a98

tech-stack:
  added: []
  patterns:
    - "A dose ring is owned by INSERT OR IGNORE on dose_slots.group_key plus the partial unique index (group_id, attempt_no) WHERE kind = 'dose'; re-calls by a guarded UPDATE ... WHERE status = 'waiting'. Repeated ticks, time travel and a restart cannot ring twice"
    - "settle() is the only code that moves a slot after placement and _finish() the only place a slot reaches a final status; both return events that the caller publishes after its commit"
    - "Dose calls store slot_at NULL so two groups at the same instant never collide on ux_calls_slot"
    - "Medicine names are slot values only, filled one-pass by readback.fill; never template text"

key-files:
  created:
    - app/calls/dose.py
    - app/calls/dose_store.py
    - app/api/dose.py
    - tests/test_dose_flow.py
    - tests/test_dose_tick.py
  modified:
    - app/db/schema.sql
    - app/calls/orchestrator.py
    - app/calls/slots.py
    - app/api/calls.py
    - app/api/demo.py
    - app/web/js/phone.js
    - data/phrases_en.json
    - data/phrases_hi.json

key-decisions:
  - "RING_TIMEOUT, SLOT_GRACE and ACTIVE_TIMEOUT now live in app/calls/slots.py and are re-exported by orchestrator (values unchanged, test_tick pins still hold), because dose_store needs them and orchestrator imports dose_store"
  - "A declined dose call settles in its own transaction (decline route) and next_event also derives the re-call of a slot whose first call has ended but is not yet settled, so Next slot never skips a re-call"
  - "Miss kind: no_response when no call of the slot has a patient call_turns row, else missed (a Not yet tap is a patient turn)"
  - "Next slot lands on a dose call's ring timeout (+31 s) or last-turn timeout, then on the re-call (recall_at + 1 s), never on the next meal"

patterns-established:
  - "Every dose test reaches the medicine question through tests/test_dose_flow.py reach_meds(client, call_id) and quotes that turn's version; plan 03-05's meal question changes only that helper"
  - "Dose tests drive the tick with an explicit clock via asyncio.run(tick(...)) and a restart with a second TestClient(create_app(rx_env)) on the same settings"

requirements-completed: [CALL-07, CALL-08, ESC-01, INFRA-04]

duration: 11 min
completed: 2026-11-29
---

# Phase 3 Plan 01: Dose calls, re-call and missed slots Summary

**After the setup call's Yes, the simulated phone rings a dose call at each saved ring group that names every medicine due, how many and the food relation; Taken by tap is recorded in the same transaction as the end of the call, Not yet, a decline or no answer gets exactly one re-call 15 minutes later, two calls without Taken make the slot Missed or No response, and nothing rings twice across ticks, time travel or a restart.**

## Performance

- **Duration:** 11 min
- **Started:** 2026-11-29T14:30:45Z
- **Completed:** 2026-11-29T14:42Z
- **Tasks:** 2 (1 tracer, 1 TDD)
- **Files:** 8 modified, 5 created

## Accomplishments

- **Tracer (Task 1).** Schema (`dose_slots`, `ux_calls_dose`), pure script `dose.py`, `dose_store.py` (due, place, settle, current_turn, next_event, clear), the tick's dose path, `answer_call` and `phone_state` building a kind `dose` turn, the `dose-reply` route and the dose call card in `phone.js`. With no key a judge finishes the setup call, presses Next slot, the phone rings, Nadi says "Hello, this is Nadi. It's time for your medicines: Dolo 650, one tablet, after dinner. Have you taken them?", Taken gets "Thank you." and the slot is recorded taken.
- **Time rules (Task 2).** `settle()` now completes the state machine (waiting plus one re-call, missed, no_response, stopped), `due`/`place` handle re-calls, `next_event` lands on re-calls and on dose-call timeouts, WR-03 is fixed for every call kind, demo reset clears dose slots.
- 13 dose and alert phrases added to `data/phrases_{en,hi}.json` in one go, so plans 03-02 and 03-03 never edit those files.

## Dose line for plan 03-08 pregen

`dose_open` for the printed sample at 21:00 (Dolo 650, one tablet, after dinner). Plan 03-08 must build it with the same function (`dose.opening`), not by hand:

- **en:** `Hello, this is Nadi. It's time for your medicines: Dolo 650, one tablet, after dinner. Have you taken them?`
- **hi (not native-reviewed):** `नमस्ते, मैं Nadi बोल रही हूँ। आपकी दवाइयों का समय हो गया है: Dolo 650, एक गोली, रात के खाने के बाद। क्या आपने ले ली हैं?`
- Re-call (`dose_recall_open`, en): `This is Nadi again. Have you taken your medicines now: Dolo 650, one tablet, after dinner?`
- Closings: `dose_taken` "Thank you." / "धन्यवाद।", `dose_not_yet` "Okay, I'll call you again in 15 minutes.", `dose_not_yet_final` "Okay. Please take them when you can. Goodbye.". The medicine line contains the name, so it has no committed mp3 until 03-08 adds it to the pregen set (demo mode falls back to the browser voice and the caption).

## Outcome vocabulary (calls.outcome, kind dose)

`taken`, `not_yet`, `not_eaten` (plan 03-05), `warning`, `stopped` (plans 03-02/03-05), plus the existing `no_answer`, `declined`, `abandoned`. `phone.js` `onCallEnded` already ignores `taken`, `not_yet`, `not_eaten`, `warning`, `stopped` while the card is active, so no later plan edits it for outcomes. `dose_slots.status`: `calling`, `waiting`, `taken`, `missed`, `no_response`, `stopped`.

## reach_meds rule

Every dose test in this phase reaches the medicine question through `tests/test_dose_flow.py` `reach_meds(client, call_id)` (answers the ringing call and returns the turn whose option ids are `["taken", "not_yet"]`) and quotes that turn's `version` as `expected_version`, never a literal 0. Plan 03-05's meal question therefore changes only that helper. `agree_setup(client)` (after `open_chat_client`) leaves the printed sample saved with caregiver-view consent on.

## WR-03

`expire_ringing` measures an answered call from its last activity (`COALESCE(MAX(call_turns.created_at), answered_at)`), for every call kind, so an active call is abandoned 5 minutes after its last turn, not 5 minutes after it was answered. `ACTIVE_TIMEOUT` is still 5 minutes (tested at the exact boundary).

## Task Commits

1. **Task 1 (tracer): Next slot rings a dose call and Taken by tap is recorded** - `62b5970` (feat)
2. **Task 2 RED: dose tick tests** - `9ffefd4` (test)
3. **Task 2 GREEN: re-call, missed, Next slot landing, WR-03, reset** - `bfaf463` (feat)

Plan metadata commit follows this summary.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 3 - Blocking] Timing constants moved to `app/calls/slots.py`**
- **Found during:** Task 1
- **Issue:** `dose_store` needs SLOT_GRACE, RING_TIMEOUT and ACTIVE_TIMEOUT, which were defined in `orchestrator`, and `orchestrator` imports `dose_store` (circular import).
- **Fix:** Defined the three constants in `app/calls/slots.py` and re-exported them from `orchestrator` (`from app.calls.slots import ...`). Values unchanged; `tests/test_tick.py` imports from `orchestrator` and still passes, including `test_grace_edge_is_ten_minutes`.
- **Files modified:** `app/calls/slots.py`, `app/calls/orchestrator.py`
- **Commit:** `62b5970`

**2. [Rule 1 - Bug] A declined dose call left its slot `calling` until the next tick, so Next slot skipped the re-call**
- **Found during:** Task 2 (RED run: "Next slot" landed on "Before breakfast" instead of the re-call)
- **Issue:** `decline_call` ends the call but only `tick` and `dose-reply` ran `settle`; between a decline and the next 5 s tick the slot was not `waiting`, so `next_event` found no re-call and the demo jumped hours ahead, losing the re-call (Pitfall 2).
- **Fix:** The decline route calls `dose_store.settle` in the same transaction and publishes its events after the commit (`app/api/calls.py`, a file not listed for Task 2); `next_event` also derives the re-call of a slot whose first call has ended but is not yet settled, as a read-only fallback (a ring timeout ended lazily by another route).
- **Files modified:** `app/api/calls.py`, `app/calls/dose_store.py`
- **Commit:** `bfaf463`

**3. [Process] RED commit was made with the GREEN code already in the working tree**
- The RED failures (10 of 15 tests) were observed against the Task 1 code before the implementation, then `tests/test_dose_tick.py` was committed alone (`9ffefd4`) ahead of the implementation commit (`bfaf463`), so the history order is RED then GREEN. A test fixture bug (`PUT /api/patient` takes `meal_times`, not a flat `bedtime`) was fixed in the test before that commit.

**Total deviations:** 3 (1 blocking, 1 bug, 1 process). **Impact:** none on scope; the plan's named symbols, files and helpers are as specified (the `next_event(conn, now)` signature is as planned).

## Test Results

- `bash scripts/test.sh -q`: exit 0 (full suite, demo mode, in Docker), including 9 tests in `tests/test_dose_flow.py` and 15 in `tests/test_dose_tick.py` and the unchanged `tests/test_tick.py` and `tests/test_pages.py`.
- `node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js`: exit 0.
- `bash scripts/smoke.sh`: SMOKE OK.
- Acceptance greps: `ux_calls_dose` 1, `"dose_open"` 1 in each phrase file, `/dose-reply` in `phone.js` 1, `def reach_meds` 1, `RECALL_AFTER = timedelta(minutes=15)` 1, `dose_store.clear` in `demo.py` 1.

## Known Stubs

None. No placeholder data reaches the UI. The Hindi dose and tap wording is authored by Claude and labelled not native-reviewed in the phrase file's `_meta`.

## Notes for later plans

- `settle(conn, now, ref)` takes `ref` and `_finish(conn, slot, status, now, ref)` is the single place a slot reaches a final status: plan 03-03 adds escalation inside `_finish`; `dose.changed` is published for every slot change (03-03 documents it in `bus.py`).
- `dose_store.place`/`due` already support attempt 2. `DueItem(attempt, at, group, items, slot_id)` is the unit.
- `dose-reply` currently offers `DOSE_OPTIONS` only; plan 03-05 makes the options depend on the conversation step (the 422 check uses `dose.options(lang)`).
- Next slot (known demo quirk): two groups at one instant ring one after the other through the tick; pressing Next slot after the first ends skips to the next later event, because the second group's time is not strictly after now. Plans 03-07/03-08 demos should let the tick ring it (it does within 5 s with the scheduler on).
- `/api/calls/{id}/reply` and `/reply-voice` still do not check the call kind (Pitfall 5, plan 03-02 owns it).
- `ref` in `tick` falls back to `get_reference_data(Settings().nadi_data_dir)` when the caller passes none.

## Threat Flags

None beyond the plan's threat model (T-03-01, T-03-02, T-03-03, T-03-06 are mitigated and tested).

## Self-Check: PASSED

- Created files exist: `app/calls/dose.py`, `app/calls/dose_store.py`, `app/api/dose.py`, `tests/test_dose_flow.py`, `tests/test_dose_tick.py`.
- Commits `62b5970`, `9ffefd4` and `bfaf463` are on `main`.
