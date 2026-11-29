---
phase: 03-reminder-calls-alerts
verified: 2026-11-30T00:00:00Z
status: human_needed
score: 5/5 must-haves verified
covered_files:
  - ".planning/phases/03-reminder-calls-alerts/03-01-PLAN.md"
  - ".planning/phases/03-reminder-calls-alerts/03-01-SUMMARY.md"
  - ".planning/phases/03-reminder-calls-alerts/03-02-PLAN.md"
  - ".planning/phases/03-reminder-calls-alerts/03-02-SUMMARY.md"
  - ".planning/phases/03-reminder-calls-alerts/03-03-PLAN.md"
  - ".planning/phases/03-reminder-calls-alerts/03-03-SUMMARY.md"
  - ".planning/phases/03-reminder-calls-alerts/03-04-PLAN.md"
  - ".planning/phases/03-reminder-calls-alerts/03-04-SUMMARY.md"
  - ".planning/phases/03-reminder-calls-alerts/03-05-PLAN.md"
  - ".planning/phases/03-reminder-calls-alerts/03-05-SUMMARY.md"
  - ".planning/phases/03-reminder-calls-alerts/03-06-PLAN.md"
  - ".planning/phases/03-reminder-calls-alerts/03-06-SUMMARY.md"
  - ".planning/phases/03-reminder-calls-alerts/03-08-PLAN.md"
  - ".planning/phases/03-reminder-calls-alerts/03-08-SUMMARY.md"
  - "app/api/caregiver.py"
  - "app/api/demo.py"
  - "app/api/dose.py"
  - "app/calls/dose.py"
  - "app/calls/dose_store.py"
  - "app/calls/orchestrator.py"
  - "app/calls/safety.py"
  - "app/db/schema.sql"
  - "app/web/js/dashboard.js"
  - "app/web/js/phone.js"
  - "data/warning_words.json"
covered_digest: "v4:sha256:c80e9648d4e2f7dfa7c387b463f5329503c8f2eddef9f724bfda81383dfc874f"
behavior_unverified: 0
overrides_applied: 0
human_verification:
  - test: "Dose call walkthrough with no key (SARVAM_API_KEY= docker compose up --build; /setup at laptop width and 375 px): ring, Answer, meal question, Eaten, Skip, medicine line, Taken"
    expected: "Today's doses shows 'Confirmed by patient on call'. A before-food call, Not yet, the 15-min re-call and the 30-min call-back behave. Two missed groups give Missed / No response, one toast, and an Alerts card with Acknowledge."
    why_human: "Visual layout, 375 px phone width and the end-to-end feel cannot be checked with grep or the test client (03-08 end-of-phase check 1)"
  - test: "Restart on the developer's own volume"
    expected: "Today's doses is unchanged and the pending re-call rings exactly once"
    why_human: "Needs the real Docker volume; the smoke covers a scripted restart only (03-08 end-of-phase check 2)"
  - test: "Hindi dose lines and brand-name pronunciation listen"
    expected: "The pinned Bulbul Hindi lines sound right and brand names are acceptable (Hindi is labelled not native-reviewed)"
    why_human: "Non-inferable audible quality (backstop truth in 03-08)"
  - test: "Real-microphone voice (hold-to-talk and hands-free) on a dose call"
    expected: "Spoken taken / not yet / stop / warning are heard and handled; no transcript is stored"
    why_human: "Needs a real mic and a live Saaras key; tests use scripted STT"
---

# Phase 3: Reminder Calls & Alerts Verification Report

**Phase Goal:** After setup the patient never misses a dose without someone knowing: Nadi calls at each dose time, records "taken", calls back once on "not yet", and alerts the caregiver when doses are missed or a warning symptom is mentioned
**Verified:** 2026-11-30
**Status:** human_needed
**Re-verification:** No, initial verification

## Goal Achievement

### Observable Truths (ROADMAP success criteria)

| # | Truth | Status | Evidence |
|---|-------|--------|----------|
| 1 | "Stop calling me" / "band karo" stops all calls and notifies the caregiver (D-P6: setup call = Not now) | VERIFIED | `app/calls/safety.py` `stop_all` sets the stop flag and writes a `stop_calls` alert. `app/api/dose.py` calls it from `write_safety`. The tick returns `calls_stopped` before ringing. `settle` finishes waiting slots as `stopped`. `tests/test_dose_safety.py` and `tests/test_call_safety.py` pass. |
| 2 | Dose calls ring at the saved ring times and name medicine, count and food relation; "taken" gets "Thank you" and is recorded | VERIFIED | `dose_store.due/place` build ring groups from `engine.group_rings`. `dose.py` builds the fixed-template lines. `tests/test_dose_tick.py` and `tests/test_plan_line_truth.py` (the plan line equals the real rings) pass. |
| 3 | "Not yet" gets one re-call after 15 min; unclear is never taken (taps after 2 unclear); both calls without taken is a missed slot; two in a row raise exactly one alert | VERIFIED | `settle` / `_finish` / `_escalate` in `dose_store.py`. `RECALL_AFTER` is 15 min, `CALLBACK_AFTER` is 30 min, `MISSED_STREAK` is 2. The incident is claimed with `INSERT OR IGNORE` on `app_state` and reset by a Taken. `dose_meaning` is a whitelist. `tests/test_dose_escalation.py` passes. |
| 4 | Any warning word on any call gets the 108 line plus a caregiver alert and a dashboard flag | VERIFIED | `find_warning` is checked first in `api/dose.py`, `api/calls.py` (test call) and `api/chat.py` (setup call). `safety.raise_warning` writes the alert. `warning` is in `ALWAYS_VISIBLE` (D-P1). `tests/test_dose_safety.py` and `tests/test_call_safety.py` pass. The Ask Nadi clause is deferred to v2. |
| 5 | Dashboard shows today's doses (confirmed by patient on call / pending / missed / no response) and acknowledgeable alerts; restart loses nothing and no call rings twice | VERIFIED (automated; real-volume restart is a human item) | `GET /api/doses/today` and `today_view` use the label "Confirmed by patient on call" and never "verified". `POST /api/alerts/{id}/acknowledge` is idempotent. `dashboard.js` wires both cards over SSE. Schema has `dose_slots` UNIQUE(group_key) and the partial unique index `ux_calls_dose`. The tick is stateless from the DB and holds no APScheduler job store. `tests/test_dose_today.py` and `tests/test_alerts_api.py` pass. The smoke restart step is in `scripts/smoke.sh`. |

**Score:** 5/5 roadmap truths verified (0 present, behavior-unverified). The orchestrator's full run was 2314 passed, 3 skipped, and fresh_clone_smoke printed FRESH CLONE OK; those numbers were not re-run. I spot-ran 7 test files in Docker (`bash scripts/test.sh`): all passed.

### Requirements Coverage

| Requirement | Status | Evidence |
|-------------|--------|----------|
| CALL-04 meal check-in conversation | SATISFIED | `dose.advance` meal, food and meds steps; `tests/test_dose_conversation.py` |
| CALL-05 not eaten, 30-min call-back | SATISFIED | `CALLBACK_AFTER`, outcome `not_eaten`, `_recall_delay` |
| CALL-06 eaten leads to medicines and taken | SATISFIED | `dose.advance` |
| CALL-07 dose call lines and taken recorded | SATISFIED | `dose.py`, `dose_store.settle` |
| CALL-08 one re-call after 15 min | SATISFIED | `RECALL_AFTER`, guarded UPDATE in `place` |
| CALL-09 repeat and which one | SATISFIED | `wants_repeat`, `which_one` in `_heard_intent` |
| CALL-10 unclear never taken; taps after 2 | SATISFIED | `dose_meaning` whitelist; `NO_SPEECH` never Taken |
| CALL-11 stop calling me | SATISFIED | `wants_stop`, `stop_all` (setup = Not now per D-P6) |
| ESC-01 missed slot rule | SATISFIED | `settle` / `_miss_kind` |
| ESC-02 one alert per two-miss incident | SATISFIED | `_escalate` |
| SAFE-01 warning first on every reply | SATISFIED for dose, setup and test calls; Ask Nadi deferred to v2 as recorded in REQUIREMENTS |
| DASH-01 today's doses | SATISFIED | `today_view`, `/api/doses/today` (consent-gated) |
| DASH-03 alerts and acknowledge | SATISFIED | `/api/alerts`, `/acknowledge`, `dashboard.js` |
| INFRA-04 survives restart, no double ring | SATISFIED (automated); human restart check pending |

No orphaned requirements.

### Anti-Patterns Found

None blocking. There are no TBD, FIXME or XXX markers in `app/`, `scripts/` or the dose tests.

## Warnings and notes

- The working tree has uncommitted edits to `data/phrases_en.json` and `data/phrases_hi.json`, plus an untracked `app/api/patient_app.py`. These look like Phase 03.1 work in progress. `tests/test_plan_line_truth.py` still passes against them. If those phrase edits touch dose lines, the committed pregen mp3 set could drift. Commit or stash them deliberately before the freeze.
- Hindi lines are labelled "not native-reviewed" (known).
- `.planning/state.json` and `nadi_gsd_brief.md` are untracked (harmless).

## Gaps Summary

No gaps. The phase goal is achieved in code and tests. Status is `human_needed` only because of the four pending human checks above (real mic, Hindi listen, the 03-08 walkthroughs, own-volume restart).

---

_Verified: 2026-11-30_
_Verifier: Claude (gsd-verifier)_
