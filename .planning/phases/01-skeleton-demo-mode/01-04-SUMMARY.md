---
phase: 01-skeleton-demo-mode
plan: 04
subsystem: calls
tags: [apscheduler, sse, fastapi, sqlite, time-travel, simulated-phone, consent]

requires:
  - phase: 01-01
    provides: "FastAPI app factory, Settings, Clock, patient profile and consents, scripts/test.sh"
  - phase: 01-02
    provides: "Header with #clock-bar slot, phone pane, dashboard shell, CSS classes for call card, toast and offset tag"
  - phase: 01-03
    provides: "Validated reference data loader and phrases_{en,hi}.json (test_call, test_call_end)"
provides:
  - "Persisted app clock (jump_to, reset, offset survives restart) and IST formatting helpers"
  - "Pure IST meal-slot math (next_meal_slot, latest_due_slot) that is identical under a UTC container clock"
  - "DB-driven tick() shared by the single 5 s scheduler job and the time-travel button"
  - "In-process EventBus + GET /api/events SSE doorbell with keepalive and bounded queues"
  - "calls and call_turns tables; answer / reply / decline / phone-state / recent-calls APIs"
  - "Call card UI (ring, Answer unlocks audio, captions, speechSynthesis by lang, tap OK) and header clock bar with Next slot and Reset"
  - "Caregiver Recent calls card gated by the caregiver-view consent"
affects: [01-05, 01-06, 01-07, phase-02, phase-03]

actuals:
  tokens: 17500
  tasks: 3
  commits: 3
plan_head_before: 188d1059e9e7f58ab940f8dd5a986a062ac794c5
plan_head_after: 137aed7402f82011a5c92f8cc198061a1a5a79f7

tech-stack:
  added: []
  patterns:
    - "One tick(): the scheduler heartbeat and time travel call the same function; all decisions come from the DB and the app clock, nothing is remembered in memory"
    - "UNIQUE(patient_id, kind, slot_at) + INSERT OR IGNORE is the one-call-per-slot guard"
    - "Events are published only after the DB commit; the browser treats SSE as a doorbell and re-reads state over fetch on reconnect"
    - "Handlers open their own sqlite connection inside the handler (same thread), not via a generator dependency"
    - "Server-driven turn contract (Say / TurnOut); the browser only captions and speaks what the server sends"

key-files:
  created:
    - app/calls/__init__.py
    - app/calls/slots.py
    - app/calls/bus.py
    - app/calls/turns.py
    - app/calls/orchestrator.py
    - app/api/demo.py
    - app/api/calls.py
    - app/web/js/sse.js
    - tests/test_clock.py
    - tests/test_slots.py
    - tests/test_tick.py
    - tests/test_calls_api.py
  modified:
    - app/clock.py
    - app/main.py
    - app/db/schema.sql
    - app/web/js/phone.js
    - app/web/js/header.js
    - app/web/js/dashboard.js
    - app/web/css/app.css
    - scripts/smoke.sh

key-decisions:
  - "ACTIVE_TIMEOUT (5 min of app time): an answered call that is never replied to is ended as 'abandoned', so it cannot block every later slot (time travel always clears it)"
  - "expire_ringing also runs inside answer, decline, reply and phone-state, so a stale ring is never answerable or shown even between 5 s ticks"
  - "Decline ends a ringing call with outcome 'declined' (Claude's discretion in CONTEXT); reply also publishes call.ended so the dashboard refreshes"
  - "App state bus and a no-db Clock are set eagerly in create_app; ref, the persisted Clock and the scheduler are set in lifespan"

patterns-established:
  - "Time-sensitive tests pass a fixed aware `now` into tick() and drive it with asyncio.run; API tests move time with client.app.state.clock.offset_seconds"
  - "Test modules must not import turns.test_call_opening/closing by name (pytest would collect them as tests)"

requirements-completed: [INFRA-05]

coverage:
  - id: D1
    description: "Next slot jumps the persisted app clock to one second past the next meal slot and runs tick() immediately; the response says whether the phone rang"
    requirement: INFRA-05
    verification:
      - kind: integration
        ref: "tests/test_calls_api.py#test_time_travel_with_consent_rings_the_phone"
        status: pass
      - kind: e2e
        ref: "bash scripts/smoke.sh"
        status: pass
    human_judgment: false
  - id: D2
    description: "The single scheduler job (id tick, max_instances 1, coalesce, 5 s) runs the same tick()"
    requirement: INFRA-05
    verification:
      - kind: integration
        ref: "tests/test_calls_api.py#test_scheduler_has_exactly_one_five_second_tick_job"
        status: pass
      - kind: e2e
        ref: "bash scripts/smoke.sh (scheduler started pid=1 in container logs)"
        status: pass
    human_judgment: false
  - id: D3
    description: "Ringing rules: consent gate, one call per slot, 10 min grace, 30 s ring timeout, Decline, Reset keeps the profile, IST identical under UTC"
    requirement: CALL-01
    verification:
      - kind: unit
        ref: "tests/test_tick.py, tests/test_slots.py, tests/test_clock.py, tests/test_calls_api.py"
        status: pass
    human_judgment: false
  - id: D4
    description: "In a real browser the phone card rings, Answer unlocks audio and speaks the test line (English and Hindi), OK shows 'Reply received: OK', header shows the shifted IST time with offset tag and Reset"
    requirement: CALL-01
    verification: []
    human_judgment: true
    rationale: "Ringing, speech playback and the autoplay unlock happen in a real browser and must be seen and heard; JS is only syntax-checked here"
  - id: D5
    description: "Recent calls card shows Replied / No answer / Declined only with the caregiver-view consent; otherwise 403 and an explanatory notice"
    requirement: PROF-03
    verification:
      - kind: integration
        ref: "tests/test_calls_api.py#test_recent_calls_is_403_when_caregiver_view_consent_is_off"
        status: pass
    human_judgment: false

duration: 8min
completed: 2026-11-28
status: complete
---

# Phase 1 Plan 04: Time travel rings the phone Summary

**A persisted app clock, a DB-driven tick shared by a single 5 s APScheduler job and the "Next slot" button, an SSE doorbell, and a call card that rings, speaks Nadi's test line and records the tapped OK, with consent gates on both calling and the caregiver call log.**

## Performance

- **Duration:** about 8 min of wall time (measured start 2026-11-27T20:29:36Z)
- **Tasks:** 3 (1 tracer, 1 TDD, 1 auto)
- **Files:** 20 changed (12 created, 8 modified), +1951 / -31 lines

## Accomplishments

- **Tracer proven in a real container:** `bash scripts/smoke.sh` passes the whole path (PUT profile with consent, time travel, `"rang":true`, phone state `ringing`, Answer returns the "test call" line, reply OK returns `"ended":true`), plus an `/api/events` content-type check and a "scheduler started" log check.
- **Live SSE frame check** (manual, container, key empty): time travel emitted `call.incoming` then `clock.changed` frames to a connected `curl -N` subscriber.
- **Ringing rules pinned by 54 new tests** (136 in the suite): consent gate (`no_profile`, `no_consent`), one row per slot, restart never rings a slot older than 10 min, 30 s ring timeout, answer on an expired call returns 409, Decline, Reset keeps the profile, persisted offset across an app restart, one scheduler job.
- **Mutation evidence:** four temporary mutations of the orchestrator (grace 10 to 30 min, consent gate removed, ring timeout 30 to 90 s, `INSERT OR IGNORE` to `INSERT`) each made tests fail; the source was restored from git afterwards.
- **Caregiver call log:** `GET /api/calls/recent` returns 404 with no profile, 403 with the consent off, newest 10 otherwise; the dashboard card reads "Replied: OK", "No answer" or "Declined".

## Task Commits

1. **Task 1 (tracer): Next slot to ringing phone to Answer to reply** - `1791a6a` (feat)
2. **Task 2 (TDD): ringing rules pinned by tests** - `7ae3423` (test)
3. **Task 3: caregiver call log gated by consent** - `137aed7` (feat)

**Plan metadata:** docs commit with this SUMMARY, STATE and ROADMAP (follows this file).

## Deviations from Plan

### Auto-fixed / auto-added

**1. [Rule 2 - Missing critical functionality] ACTIVE_TIMEOUT for answered-but-abandoned calls**
- **Found during:** Task 1 (orchestrator design)
- **Issue:** The plan skips a tick as "busy" while any call is ringing or active. A call that is answered and never replied to would stay "active" forever and silently block every later slot, so the demo would stop ringing after one abandoned call.
- **Fix:** `ACTIVE_TIMEOUT = 5 min` of app time; `expire_ringing` ends such a call with outcome `abandoned` and publishes `call.ended`. Time travel always clears it because the jump is hours long. The dashboard words it "Ended without a reply" (outside the plan's three-word list, but it makes no claim that anything was checked). Tested in `test_an_answered_but_abandoned_call_does_not_block_the_next_slot`.
- **Files modified:** app/calls/orchestrator.py, app/web/js/dashboard.js, tests/test_tick.py
- **Commit:** 1791a6a, 7ae3423, 137aed7

**2. [Rule 2 - Missing critical functionality] Expire stale rings on read paths too**
- **Issue:** With only the 5 s tick expiring rings, the phone could show or accept a ring up to about 35 s old, and tests would depend on the scheduler.
- **Fix:** `expire_ringing` also runs at the start of answer, decline, reply and `GET /api/phone/state`.
- **Files modified:** app/api/calls.py
- **Commit:** 1791a6a

**3. [Process] TDD order in Task 2 is characterization-style, not true RED then GREEN**
- The plan's Task 1 text already specified every orchestrator rule, so the Task 2 tests were green on their first run (no `test(...)` RED commit with failing evidence exists). To compensate, four mutations were applied and each failed the suite (see Accomplishments). The plan is `type: execute`, not `type: tdd`, so the plan-level gate does not apply.

**4. [Minor] Extra files touched**
- `app/web/css/app.css` gained a few rules (clock bar row, Reset link, call log list); not in the plan's file list but required by the UI.
- `reply` also writes a closing Nadi turn (seq 3) and publishes `call.ended`; the plan only listed the patient turn.

---

**Total deviations:** 2 Rule 2 additions, 1 process note, 1 minor. **Impact:** no scope creep beyond making the demo reliable.

## Requirements

- **INFRA-05: complete** (marked in REQUIREMENTS.md). Next slot moves the clock to the next meal slot and the real tick runs it, verified at API and container level. Phase 3 repoints `next_event_after()` at dose rows without changing the button. The header button itself has not been clicked in a browser (see Human check).
- **CALL-01: left pending on purpose.** Ring, Answer, Nadi speaks and tap reply work, but the requirement also says "by voice": the hold-to-talk mic reply and the committed Bulbul audio land in plan 01-07, and the browser audio path needs the human check below.
- **PROF-03:** already complete from 01-01; this plan adds the two enforcement gates (no call without call consent, no call log without caregiver-view consent), both tested.

## Human check still owed (Task 3 `human-check`)

Not performed by the executor (needs a real browser and ears). Steps are in the plan: `docker compose up --build`, save a profile with both consents, Next slot, Answer, listen, tap OK, open /dashboard, turn call consent off and press Next slot, then Reset; repeat once with a Hindi profile. Expected results are listed in 01-04-PLAN.md Task 3.

## Known Stubs

None. `audio_url` is intentionally always `None` here; plan 01-07 fills it with committed Bulbul mp3s and adds the mic reply (browser speechSynthesis plus captions are the working fallback today).

## Issues / notes for later plans

- **Pre-existing risk (not fixed, out of scope):** `app/api/patient.py` opens its sqlite connection in a sync generator dependency (`get_conn`), which FastAPI runs in a worker thread, while the sync endpoint may run in a different worker thread; `sqlite3` defaults to `check_same_thread=True`, so this can raise intermittently under concurrent load. The new call endpoints avoid it by opening the connection inside the handler.
- Test authors: do not import `test_call_opening` / `test_call_closing` by name into a test module (pytest collects functions starting with `test_`).
- `scripts/smoke.sh` captures command output into variables before `grep -q`, because `set -o pipefail` plus an early-exiting `grep -q` fails the pipeline with SIGPIPE.

## Threat Flags

None beyond the plan's threat model (T-01-13 to T-01-17 mitigations are implemented: reply value allow-list and state checks, bounded queues with keepalive and unsubscribe, 403 gate on the call log, unique index with a single scheduler job).

## Self-Check: PASSED

- Files exist: app/clock.py, app/calls/{__init__,slots,bus,turns,orchestrator}.py, app/api/{demo,calls}.py, app/web/js/sse.js, tests/test_{clock,slots,tick,calls_api}.py
- Commits exist: 1791a6a, 7ae3423, 137aed7
- Verification: `bash scripts/smoke.sh` printed SMOKE OK; `bash scripts/test.sh` 136 passed; `check_js.mjs` exit 0; acceptance greps (IntervalTrigger 1, max_instances 1, unique index 1, event-stream, hint text 1, phone/state, no wall-clock reads outside clock.py = 0, innerHTML = 0, "verified" in dashboard.js = 0) all met
