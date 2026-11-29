---
phase: 03-reminder-calls-alerts
plan: 08
subsystem: demo-assets-and-smokes
tags: [smoke, fresh-clone, pregen, bulbul, dose-call, restart, plan-line-truth, wr-08, wr-09]
status: complete

requires:
  - phase: 03-reminder-calls-alerts
    provides: "plans 03-01..03-06: dose calls, meal conversation, safety replies, escalation, Alerts and Today's doses cards"
provides:
  - "scripts/smoke.sh walks chat, setup call, Yes, Next slot, dose call, Answer, meal question, Eaten, Skip, medicine line, Taken; Today's doses says 'Confirmed by patient on call'; then restarts the container: unchanged, nothing ringing, a tick adds no call, the next Next slot rings a different call (INFRA-04)"
  - "tests/test_plan_line_truth.py: the setup call's plan line equals the first three dose rings and the saved meal times (WR-08); the two-transaction Yes save is pinned as a known limit (WR-09)"
  - "Every line a dose call can say for the 3 samples (en, hi) is in the pregen set, built by the functions the app speaks, and equal to the runtime (CALL-07, CALL-04)"
  - "95 new Bulbul mp3s committed (tracked mp3 count 206 -> 301); the dose-call asset check now runs and passes"
  - "scripts/fresh_clone_smoke.sh ends FRESH CLONE OK with the committed dose-call audio served as audio/mpeg"
affects: [03-07, 04]

requirements-completed: [CALL-07, CALL-04, INFRA-04]

actuals:
  tokens: 30000
  tasks: 3
  commits: 4
plan_head_before: 7edd46b8c50038db48dc264032db3a2c2a75c706
plan_head_after: 7988480477a9787aaa72af654791eba8b6ef8631

key-files:
  created:
    - tests/test_plan_line_truth.py
    - scripts/fresh_clone_smoke.sh (dose-call stage added)
  modified:
    - scripts/smoke.sh
    - app/rx/demo_walk.py
    - scripts/pregen_audio.py
    - tests/test_demo_walk.py
    - tests/test_demo_assets.py
    - tests/test_tts_probe.py
    - data/audio/manifest.json
    - .planning/phases/02.1-chat-setup/02.1-REVIEW-DISPOSITION.md
    - .planning/phases/01-skeleton-demo-mode/01-PROBES.md

key-decisions:
  - "Planned path taken: the developer ran the live Bulbul pregen themselves ('audio done'); the executor made no Sarvam call and never read .env"
  - "The greeting 'Namaste {name}.' stays unpre-generated (it holds the patient's name): browser voice when the device has one for the language, caption always"

duration: n/a
completed: 2026-11-30
---

# Phase 3 Plan 08: Smokes, plan-line truth and dose-call audio Summary

**The no-key smoke now rings a dose call, takes "Taken" and proves it survives a container restart; the setup call's plan line is proven to equal what really rings; and the Bulbul audio for the dose calls is committed so a keyless judge hears the real voice.**

## Accomplishments

- Task 1 (3822df8, tracer): `scripts/smoke.sh` and `scripts/fresh_clone_smoke.sh` extended to the full Phase 3 dose-call walk across a restart. `tests/test_plan_line_truth.py` proves WR-08 (told times, medicines and food relations are what the first three dose rings do, and saved meal times equal the told ones) and pins WR-09 as an accepted known limit (D-P4).
- Task 2 (9d34e87 RED, 61f9a86 GREEN): the dose-call and conversation lines join the pregen set, built by `dose.start`, `dose.advance` and `about_lines`; a runtime-equality test fails if any line is ever missing or different.
- Task 3 (7988480): the developer ran the live pregen; 95 new mp3s, `manifest.json` and the Phase 1 probe run record committed together.

## Verification (on the clean tracked tree)

| Check | Result |
|-------|--------|
| `bash scripts/test.sh` (full) | 2314 passed, 3 skipped, exit 0 |
| The 3 skips | `tests/test_demo_assets.py:200`, "no photo for printed/neat/messy: make the sample photos". Unrelated to dose audio. The dose-call audio check (line 122) ran and passed |
| `bash scripts/fresh_clone_smoke.sh` | ends `FRESH CLONE OK`; no "dose audio not committed yet"; dose meal question is committed Bulbul audio (audio/mpeg) |
| `git grep -nE 'SARVAM_API_KEY=[A-Za-z0-9]'` | prints nothing (exit 1) |
| Tracked mp3s (`git ls-files data/audio`, then counted) | 301 (was 206) |

## Phase 4 claims-table notes

- Stop is cleared only by demo reset. There is no in-product resume.
- A setup call answered "No", or a stop phrase on the setup call, is "Not now" per D-P6: nothing saved, "Call again" offered, no stop flag, no refusal alert.
- Uncalled doses read "Not called" and do not escalate.
- Hindi is not native-reviewed. Do not claim Hindi dose-call quality.
- Real-mic voice is untested (the live-voice and hands-free checks are in plan 03-07).
- The phone is simulated in the browser. No claim of real phone calls.
- The greeting "Namaste {name}." is browser-voiced or caption-only, not Bulbul.

## End-of-phase human checks: PENDING (not passed)

1. Dose call walkthrough with no key (`SARVAM_API_KEY= docker compose up --build`, /setup at laptop width and 375 px): ring, Answer, meal question, Eaten, Skip, medicine line, Taken, "Confirmed by patient on call"; before-food call, Not yet, re-call, call-back; two missed groups give Missed / No response, one toast, Alerts card with Acknowledge. PENDING.
2. Restart on the developer's own volume: Today's doses unchanged, re-call rings exactly once. PENDING.
3. Developer judgment on whether the Hindi dose lines sound right and the brand names are pronounced acceptably (the plan's backstop truth). PENDING.

## Deviations from Plan

None. The planned "audio done" path was taken; the fallback path was not needed.

## Known Stubs

None added by this plan.

## Threat Flags

None. T-03-19 held (git grep clean, credential scans green); T-03-20 held (executor made no live call and read no .env).

## Self-Check: PASSED

Commits 3822df8, 9d34e87, 61f9a86, 7988480 are ancestors of HEAD; `tests/test_plan_line_truth.py` and the 95 mp3s are tracked.
