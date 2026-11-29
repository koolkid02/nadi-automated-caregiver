---
phase: 03-reminder-calls-alerts
plan: 03
subsystem: caregiver-dashboard
tags: [escalation, alerts, dashboard, consent, dose-calls, fastapi]
status: complete

requires:
  - phase: 03-reminder-calls-alerts
    provides: "plan 03-01: dose_slots, dose_store.settle, status values; plan 03-02: warning and stop_calls alerts (repo.add_alert), safety.py"
provides:
  - "dose_store._escalate and MISSED_INCIDENT_KEY: two consecutive called-and-missed groups raise ONE missed_doses alert per incident; only a Taken closes it"
  - "app/api/caregiver.py: GET /api/alerts, POST /api/alerts/{id}/acknowledge, GET /api/doses/today (consent gated like /api/calls/recent)"
  - "dose_store.today_view: Today's doses statuses (Confirmed by patient on call, Pending, Missed, No response, Calls stopped, Not called)"
  - "dashboard.js Alerts card (box id alerts) and Today's doses card (box id today-doses); call log names dose outcomes in plain words"
  - "bus events alert.created, alert.acknowledged, dose.changed documented in app/calls/bus.py"
affects: [03-04, 03-05, 03-06, 03-07, 03-08]

actuals:
  tokens: 21000
  tasks: 3
  commits: 4
plan_head_before: 7f10a3a2cb06b4e3b8f657e94709f8e414ae18c7
plan_head_after: 437f0b6efd1d4d45d8bf8aaa15880ddd2aadd65f

tech-stack:
  added: []
  patterns:
    - "Incident flag in app_state claimed with INSERT OR IGNORE inside the guarded slot transition: a re-run, a third miss or a restart adds nothing, acknowledging never touches it, only Taken (and demo reset) deletes it"
    - "Alert visibility by kind: ALWAYS_VISIBLE = (warning, stop_calls) regardless of consent_caregiver_view; every other kind needs the consent, for listing and for acknowledging"
    - "A ring group that was never called has no dose_slots row, so it never enters the missed streak (reads 'Not called' on Today's doses)"

key-files:
  created:
    - app/api/caregiver.py
    - tests/test_dose_escalation.py
    - tests/test_dose_today.py
    - tests/test_alerts_api.py
  modified:
    - app/calls/dose_store.py
    - app/calls/bus.py
    - app/web/js/dashboard.js
    - app/web/css/app.css

key-decisions:
  - "Warnings and stop requests are always visible and acknowledgeable without the caregiver-view consent (D-P1, extended by D-P6); missed-dose alerts, their toast text and old setup_refused rows need the consent"
  - "Uncalled ring groups never count toward the streak: miss, Not called, miss raises one alert; miss then Not called raises none"

patterns-established:
  - "Assert alerts by kind, never by a total count across kinds (tests insert warning, stop_calls and setup_refused rows directly with repo.add_alert)"
  - "Misses are built at SQL level (dose_slots 'calling' row plus an ended attempt-2 dose call) then dose_store.settle; test_dose_escalation.py proves the same path through the API"

requirements-completed: [ESC-02, DASH-01, DASH-03]

duration: interrupted run, about 3 sessions
completed: 2026-11-30
---

# Phase 3 Plan 03: Missed-dose alerts and the caregiver dashboard Summary

**Two consecutive missed doses raise exactly one caregiver alert per incident (surviving settle re-runs and restarts), warnings and stop requests are always visible, and the dashboard shows Alerts with a repeat-safe Acknowledge and Today's doses with honest status words.**

## Performance

- **Tasks:** 3 of 3 (tracer, two TDD tasks)
- **Commits:** 4 measured (`git rev-list --count 7f10a3a..HEAD`)
- **Tests:** full suite passes (`bash scripts/test.sh -q`, exit 0, about 2060 tests), `check_js.mjs` exits 0, `scripts/smoke.sh` prints SMOKE OK

## Accomplishments

- Task 1 (tracer, 62994be): `_escalate` inside `_finish`'s guarded UPDATE, `MISSED_INCIDENT_KEY`, GET /api/alerts, acknowledge, the Alerts card, and an API-driven test of two real misses.
- Task 2 (9f52377 RED, c30fe30 GREEN): `GET /api/doses/today`, `today_view`, the Today's doses card, plain-word call-log outcomes, bus docstring.
- Task 3 (437f0b6): `tests/test_alerts_api.py`, 14 tests covering every behavior bullet: third miss, Taken closing the incident, restart, repeat settle, stopped slot ignored, ring-time ordering, acknowledge not closing the incident, consent per alert kind (D-P1, D-P6), acknowledge 404/422/idempotent, demo reset, and the "Not called" groups case including miss, Not called, miss.

## Task Commits

1. Task 1 (tracer): `62994be`
2. Task 2 RED: `9f52377`, GREEN: `c30fe30`
3. Task 3 tests: `437f0b6` (no GREEN commit, see Deviations)

## Deviations from Plan

### Interruption and recovery

**1. [Process] Previous executor was cut off by an API usage limit during Task 3**
- **Found during:** Task 3 (the RED test file `tests/test_alerts_api.py` was left untracked, and its last run used `-p no:logging`, which removes `caplog` and produced fixture errors, not real failures)
- **Fix:** a continuation executor re-read the file against the behavior list, re-ran it normally in Docker, and committed it.
- **Files modified:** none beyond the test file.
- **Commit:** 437f0b6

### TDD

**2. [TDD note] Task 3 had no RED-before-GREEN split: all 14 tests passed on first run**
- Tasks 1 and 2 had already implemented every Task 3 behavior (incident key via INSERT OR IGNORE, the consent filter and ALWAYS_VISIBLE, the idempotent acknowledge, `_escalate` reading only dose_slots rows, `clear()` deleting the incident key). No production code was needed, so there is only a test commit.
- To show the tests are not vacuous, a throwaway mutation (the incident claim made to always succeed) was applied to `dose_store.py`: three tests failed (`test_miss_miss_is_one_alert...`, `test_a_restart_between_...`, `test_acknowledging_does_not_close_the_incident`). The mutation was reverted with `git checkout -- app/calls/dose_store.py` and never committed.

Otherwise: plan executed as written.

## Known Stubs

None.

## Threat Flags

None. All new surface (GET /api/alerts, acknowledge, GET /api/doses/today) is in the plan's threat model (T-03-04, T-03-14 to T-03-18) and covered by tests.

## Notes for plans 03-04 to 03-08

- A stop (stop_calls) can only be cleared by demo reset (D-P3); the README and deck must say so (Phase 4). Known README limit: a ring group that was never called (app down, or another call active past SLOT_GRACE) reads "Not called" and does not count toward escalation.
- `dose_store.clear(conn)` also deletes the incident key; any new reset path must go through it.
- `test_alerts_api.py` imports helpers from `tests/test_dose_escalation.py`, `tests/test_dose_flow.py`, `tests/test_dose_tick.py` and `tests/test_setup_flow.py` (`open_chat_client`). Plan 03-04 owns `tests/test_setup_*.py`; if it renames `open_chat_client` or moves it, `tests/test_alerts_api.py` must follow.
- Assert alerts by kind, never total count.

## Self-Check: PASSED

- FOUND: app/api/caregiver.py, tests/test_dose_escalation.py, tests/test_dose_today.py, tests/test_alerts_api.py
- FOUND commits: 62994be, 9f52377, c30fe30, 437f0b6
