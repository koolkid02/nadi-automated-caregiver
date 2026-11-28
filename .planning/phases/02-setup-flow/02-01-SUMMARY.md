---
phase: 02-setup-flow
plan: 01
subsystem: schedule
tags: [schedule-engine, ist, shorthand, tdd, pure-functions]
status: complete

requires:
  - phase: 01-foundation
    provides: app/calls/slots.py meal slots and IST math, app/clock.py IST, data/shorthand.json stub
provides:
  - app/schedule/patterns.py: parse_pattern, resolve_slots, parse_food, parse_duration, parse_dose_count, normalise_form, unsupported_reason, ParsedPattern and the reason constants
  - app/schedule/engine.py: Ring, RingGroup, MedSpec, ring_at, rings_for, first_dose_day, course_dates, rings_between, group_rings, upcoming
  - public parse_hhmm in app/calls/slots.py (private alias kept)
  - shorthand vocabulary in data/shorthand.json (SOS, AC, PC, ongoing, unsupported, forms_unsupported)
affects: [02-04 finalise, 02-06 summary, 02-07 upcoming doses, 02-08 utterance parser, 03 dose calls]

actuals:
  tokens: 10340
  tasks: 3
  commits: 3
plan_head_before: a5bdb171a58faabca8f13b121ef28279ab25d060
plan_head_after: 0da19820ccee65beee983ae6d93b40214c37e7e8

tech-stack:
  added: []
  patterns:
    - "Pure engine: `now` is always an argument, no wall-clock read in app/schedule"
    - "Ring instants built with datetime.combine(day, hhmm, tzinfo=IST), never naive or local-zone arithmetic"
    - "Ring identity is (day, meal, phase); a ring that spills past midnight keeps the meal's day"
    - "Vocabulary is data (shorthand.json), slot mapping is code (patterns.py)"

key-files:
  created:
    - app/schedule/__init__.py
    - app/schedule/patterns.py
    - app/schedule/engine.py
    - tests/test_patterns.py
    - tests/test_schedule_engine.py
  modified:
    - app/calls/slots.py
    - data/shorthand.json

key-decisions:
  - "Clinical keywords (weekly, alternate days, taper, stat, hourly) are checked before positional and letter parsing, so '1-0-1 x 3d then 0-0-1' is a taper and never 1-0-1"
  - "resolve_slots raises ValueError for a letter pattern with no dose_count and for missing or unsupported patterns; the caller must ask the caregiver, never default"
  - "first_dose_day takes the earliest ring after now across yesterday, today and tomorrow (IST), so a dinner ring that spills past midnight can be day 1"
  - "Only pattern_unreadable is correctable; clinical reasons allow Keep-without-reminders or Remove, never a daily edit (A8)"
  - "A month is 30 days (A6); duration range 1..365 else None"

requirements-completed: [SCHED-01, SCHED-04, SCHED-06]

duration: 30min
completed: 2026-11-28
---

# Phase 2 Plan 01: Schedule Engine Summary

**Pure IST schedule engine: prescription shorthand to dose times, per-medicine start and end dates, and ring grouping by (day, meal, phase), proven by a hand-written table that passes identically under four system timezones.**

## Accomplishments

- Tracer (Task 1): "1-0-1", after food, 5 days, confirmed Sat 28 Nov 15:00 IST gives first dose 21:00 tonight, end 2 Dec, and the next three groups in order. Re-verified end to end before expansion.
- Full expectation table (Task 2): rows 1-25 written from D-05 to D-08 and D-17 before the code, driven through `parse_pattern` and `resolve_slots` so the D-06 mapping is pinned too. Every test in the module runs under UTC, Asia/Kolkata, Pacific/Kiritimati and America/Los_Angeles. A guard test proves the fixture really switches the system zone.
- Grouping invariant: every ring of every medicine lands in exactly one RingGroup and the (day, meal, phase) keys are unique.
- SOS and unsupported (Task 3): SOS gives no rings; weekly, alternate-day, taper, stat, hourly, syrup, drops, injection, insulin and other forms are named and never become a daily schedule; a missing pattern stays a question; `1-0-l` is `pattern_unreadable` (correctable). Rows 26-30 and the parse tables are in the tests.

Test counts: Phase 2 start 330 passed, 6 skipped. After this plan, full suite via `bash scripts/test.sh`: **638 passed, 6 skipped**. New tests: 308 (schedule engine table x 4 zones and pattern tables).

Mutation check (not committed): replacing the IST `tzinfo` construction with local-zone conversion made 98 engine tests fail, so the four-zone run has teeth. Replacing `now.astimezone(IST).date()` with `now.date()` in `today_ist` did NOT fail any test, because `first_dose_day` and `rings_between` search a one-day margin either side, which masks a wrong "today". The engine is correct, the margin makes it insensitive to that specific mistake; row 25 still pins the observable result (start 29 Nov).

## Deviations from Plan

None - plan executed as written. The Task 1 tracer and Task 2 table passed on first run because the engine was built from the same hand-written rules; no expected values were changed.

## Requirements

Marked complete (the engine proves them end to end at the level the requirement states):
- SCHED-01 (patterns map to IST dose times from the patient's meal times)
- SCHED-04 (each medicine stops on its end date; ongoing has no end date)
- SCHED-06 (hand-written table including a UTC container clock)

Left pending, with the reason:
- SCHED-02: grouping per (day, meal, phase) is built and tested, but the requirement says doses "share one call"; the calls are Phase 3.
- SCHED-03: SOS gives no rings (proven), but "Nadi explains this once" needs the spoken line and `sos_explained` flag from the setup flow plans.
- SCHED-05: classification and the never-daily rule are proven, but the user-facing "I can't schedule this, please ask your doctor or pharmacist" message and the Keep/Remove choices come with the setup UI plans.

## Known Stubs

None.

## Threat Flags

None. No new endpoints, auth paths or file access; the engine is pure functions over strings. T-02-01 and T-02-02 mitigations are in place and pinned by tests; the wall-clock guard grep returns 0 outside app/clock.py. No packages added (T-02-SC).

## Commits

- 7b8ca18 feat(02-01): schedule engine tracer
- 0126873 test(02-01): hand-written expectation table rows 1-25 under four system timezones
- 0da1982 feat(02-01): SOS gets no reminder, unsupported patterns named and never daily

## Self-Check: PASSED
