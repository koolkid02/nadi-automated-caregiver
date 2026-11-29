---
phase: 03-reminder-calls-alerts
plan: 06
subsystem: call-safety
tags: [safety, warning-words, stop-calls, setup-call, test-call, wr-04, no-speech, keyterms, server-timing, d-p6, d-p7]
status: complete

requires:
  - phase: 03-reminder-calls-alerts
    provides: "plan 03-02: find_warning, wants_stop, safety.stop_all / raise_warning; plan 03-04: setup stop phrase is Not now, apply_text unclear path"
provides:
  - "setup-voice: warning checked first on every spoken reply (re-ask with state unchanged, or 108 line then Not now), brand-name keyterms, Server-Timing stt/total"
  - "setup-reply option no_speech: the empty reply (unclear path), never a yes, a time or a Not now"
  - "/reply and /reply-voice answer 409 'This call is answered on its own screen' for any non-test call (WR-04 fixed)"
  - "reply-voice on the test call: stop (stopped), warning (108 line before the goodbye), or both (one stopped outcome, two alerts)"
affects: [03-07, 03-08, 04]

requirements-completed: [SAFE-01, CALL-11]

actuals:
  tokens: 30000
  tasks: 2
  commits: 3
plan_head_before: 5c68a83e801b0f478d903c5ab8d3ea2ce4b9676a
plan_head_after: 492267486288e6b5090314da8325c47416214505

key-files:
  created:
    - tests/test_call_safety.py
  modified:
    - app/api/chat.py
    - app/api/calls.py
    - tests/test_setup_voice.py

key-decisions:
  - "Setup-call warning rule: a warning word with no stop phrase says [call_warning, <same question>], writes one 'warning' alert and one call_turns pair (intent 'warning', text NULL), and changes nothing in setup_calls (version, state, outcome). With a stop phrase the reply goes on to apply_text (Not now) with call_warning in front and the alert written in the same transaction"
  - "The stop reading on the setup call is setup.py's _says_stop (imported), so the warning branch and apply_text agree exactly on what counts as a stop; the test call uses dose.wants_stop"
  - "The WR-04 kind check reads the call's kind with its own query rather than from the row _call_row returns, so the existing race tests (which stub _call_row with a three-key dict) pass unchanged"

duration: one session
completed: 2026-11-30
---

# Phase 3 Plan 06: Safety on the setup and test calls Summary

**A warning sign mentioned on the setup call or the test call now gets the 108 line and a caregiver alert; "stop calling me" on the test call stops every call and tells the caregiver; the test-call routes can no longer end a setup or dose call (WR-04); and a silent setup turn is only ever asked again.**

## Accomplishments

- **Tracer (Task 1).** In `setup_voice`, `find_warning` runs on the transcript before `apply_text`. A warning alone returns `[call_warning, same question]` at the same version, writes one `warning` alert from the filled template and a call_turns pair with NULL text, and saves nothing. A warning with a stop phrase ends the call as Not now with `call_warning` in front (`[call_warning, setup_not_now]`), one warning alert, no stop flag (D-04 first, then D-P6).
- **Keyterms and timing (D-P7).** setup-voice passes the prescription's brand names (via `keyterms_for`, at most 50 terms of 64 characters) to Saaras and sets `Server-Timing: stt;dur=<ms>, total;dur=<ms>` on every 200, mirroring dose-voice. Durations only.
- **Test call (Task 2).** `reply_voice` decides one outcome before writing: a stop is `stop_all` + call ends `stopped` + say `[setup_refused]`; a warning is `raise_warning` + say `[call_warning, test_call_end]` (call ends `replied`); both is one `stopped` outcome, say `[call_warning, setup_refused]`, one warning and one stop_calls alert. One transaction, one commit, events published afterwards. The transcript is never stored.
- **WR-04 fixed.** `/reply` and `/reply-voice` return 409 "This call is answered on its own screen" for any call whose kind is not `test`, before any write and, for `/reply-voice`, before the body is read. Before this, `/reply` on a setup call raised an IntegrityError (duplicate call_turns seq) after ending the call.
- **no_speech contract.** `POST /api/calls/{id}/setup-reply` with `option_id: "no_speech"` is applied as `apply_text(old, "", ...)`: the question is asked again, `unclear` goes up (taps pointed out from the second), the version goes up by one, and the patient row is `intent=no_speech, intent_source=silence, text=NULL`. Plan 03-07's no-speech timeout sends it. Any other unknown option still gets 422.
- **D-P7 on the setup call.** No new LLM path. A test with a fake live model proves an unclear spoken reply ("hmm") at the agreement and plan questions makes no model call; the existing meal-time fallback is untouched.

## Task Commits

1. **Task 1 (tracer): setup-call warning, keyterms, Server-Timing** - `dc43e2b` (feat)
2. **Task 2 RED: test-call safety, WR-04, no_speech, no-model tests** - `6d23c23` (test)
3. **Task 2 GREEN: test-call warning and stop, kind guards, no_speech** - `4922674` (feat)

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 3 - Blocking] tests/test_setup_voice.py asserted keyterms were None on the setup call**
- **Found during:** Task 1
- **Issue:** The 02.1-06 tracer test asserted `keyterms is None`, which the plan itself changes.
- **Fix:** Now asserts `"Dolo 650"` is in the keyterms of every STT call.
- **Files modified:** tests/test_setup_voice.py
- **Commit:** dc43e2b

**2. [Rule 3 - Blocking] WR-04 guard reads kind with its own query**
- **Found during:** Task 2
- **Issue:** tests/test_calls_api.py's `_stale_active` stubs `_call_row` with a dict lacking `kind`; the plan requires those tests to pass unchanged.
- **Fix:** `_require_test_call(conn, call_id)` queries the kind itself.
- **Files modified:** app/api/calls.py
- **Commit:** 4922674

The Task 2 RED commit holds the tests only (they failed 9 of 15 before the app changes were staged); GREEN followed in the next commit. Task 1 is a tracer, so its tests and code are one commit.

## Test Results

- `bash scripts/test.sh`: 2302 passed, 4 skipped (full suite, Docker, demo mode). `tests/test_call_safety.py` has 15 tests (3 tracer, 12 Task 2).
- `node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js`: exit 0.
- `bash scripts/smoke.sh`: SMOKE OK.
- Acceptance greps: `find_warning(` in chat.py >= 1, `Server-Timing` in chat.py >= 1, `TEST_KIND` in calls.py >= 2, `"no_speech"` in chat.py (as `NO_SPEECH_OPTION`).
- Live voice on the setup call is an end-of-phase human check (plan 03-07).

## Notes for later plans

- **03-07** sends `no_speech` to setup-reply after its no-speech timeout; the response is an ordinary turn (version + 1).
- **03-08** (docs / deck): a warning on any call (dose, setup, test) gets the 108 line plus a caregiver alert; "stop calling me" stops all calls on a dose or test call and is only "Not now" on the setup call; only demo reset clears a stop. The Ask Nadi clause of SAFE-01 is still deferred to v2.
- The setup call imports `_says_stop` from `app/calls/setup.py` (private name) to keep one stop reading; if setup.py ever exposes it publicly, switch the import.

## Known Stubs

None.

## Threat Flags

None. T-03-11, T-03-30, T-03-31 and T-03-32 are mitigated and covered in tests/test_call_safety.py.

## Self-Check: PASSED

- FOUND: tests/test_call_safety.py, app/api/chat.py, app/api/calls.py
- FOUND commits: dc43e2b, 6d23c23, 4922674
