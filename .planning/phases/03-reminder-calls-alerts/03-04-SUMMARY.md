---
phase: 03-reminder-calls-alerts
plan: 04
subsystem: setup-call
tags: [setup-call, not-now, stop-calls, d-p6, chat, honesty]
status: complete

requires:
  - phase: 03-reminder-calls-alerts
    provides: "plan 03-01: chat_calls_stopped_asked and alert_stop_calls phrases; plan 03-02: the stop_calls alert and patient_stop flag written from dose calls"
provides:
  - "A No on the setup call (tap, typed or spoken plain refusal) ends it exactly like Not now: outcome not_now, line setup_not_now, nothing saved, prescription still confirming with its photo, Call again offered"
  - "app/calls/setup.py _says_stop(spoken, ctx): an exact stop_calls phrase at any setup question (agreement, a meal, the plan) ends the call as not_now, with no stop flag"
  - "chat.py without the refusal branch, the refused stage, chat_refused, or any call to stop_calls / add_alert"
  - "setup_status shows the newest stop_calls alert while calls are stopped (ungated Setup call card); no 'said no' status"
  - "CALLS_STOPPED_HINT = 'Calls are stopped: the patient asked Nadi to stop calling.'"
  - "alert_setup_refused, chat_refused, chat_calls_stopped removed from data/phrases_{en,hi}.json"
affects: [03-05, 03-06, 03-08, 04]

requirements-completed: [CALL-11, DASH-03]

actuals:
  tokens: 11700
  tasks: 2
  commits: 3
plan_head_before: 05f8ae0937c657a4d948120d0df6699ae67b0395
plan_head_after: 09322027bafa96c63ada3539d058d0ee46f37f9e

key-decisions:
  - "D-P6: nothing tapped or said on the setup call can stop calls, raise an alert, abandon the prescription or delete the photo; the worst outcome is 'I'll call you another time'"
  - "Outcome Literal keeps 'refused' only so a SetupState stored before D-P6 still validates; nothing writes it"
  - "setup_refused phrase kept in both phrase files: dose calls (plan 03-02) use it as the stop goodbye"

duration: one session
completed: 2026-11-30
---

# Phase 3 Plan 04: Setup refusal removed (D-P6) Summary

**A No on the setup call, tapped or spoken, and "stop calling me" said at any setup question are all Not now: the call ends politely, nothing is saved, stopped or alerted, and the chat offers Call again.**

## Performance

- **Tasks:** 2 of 2 (one tracer, one TDD)
- **Commits:** 3 measured (`git rev-list --count 05f8ae0..HEAD`)
- **Tests:** full suite `bash scripts/test.sh`: 2151 passed, 4 skipped, exit 0. `check_js.mjs` exit 0. `scripts/smoke.sh` prints SMOKE OK.

## Accomplishments

- **Task 1 (tracer, 5d2a22a):** `_OUTCOME_LINES["no"]` is now `("not_now", "setup_not_now")`. The refusal branch of `_apply_setup_step` (stop flag, `setup_refused` alert, abandoned prescription, photo deletion, alert event) is deleted. `_newest_chat_row` shows only confirming and confirmed prescriptions. `chat_view` has no `refused` stage; the `stopped` stage stays and says `chat_calls_stopped_asked`. `_meaning_label` and `setup_status` lose their refusal branches; `setup_status`'s alert is the newest `stop_calls` alert while stopped. The unused `stop_calls`, `add_alert` and `fill` imports are gone. `CALLS_STOPPED_HINT` now reads "the patient asked Nadi to stop calling". The 02.1 refusal tests in `test_setup_paths.py`, `test_setup_flow.py` and `test_chat_setup.py` were rewritten to Not now.
- **Task 2 RED (50147f7), GREEN (0932202):** `_says_stop` does a token-run match against both languages' `stop_calls` intents read from `ctx.ref.intents` (exact phrases only), and `apply_text` ends the call as not_now on a match at any step. The three refusal phrases are removed from both phrase files. `test_setup_replies.py` and `test_setup_voice.py` pin the Not-now behaviour, the stop phrases at consent, meal and plan (English and Hindi), the lone-word rows (`band`, `stop`, `call`, `call me later` at a meal step) staying unclear, and the removed and kept phrase ids.
- `_plain_refusal`, `_REFUSAL_WORDS`, `_REFUSAL_COURTESY` and `_plain_yes` are untouched (CR-01, WR-01). The test helpers other plans import are unchanged: `open_chat_client`, `tap`, `reply`, `to_summary`, `calls_rows`, `ScriptedSTT`, `use_stt`, `ring_and_answer`, `speak`, `AUDIO`, `DEMO_LINE`, `FAILED_LINE`.

## Task Commits

1. Task 1 (tracer): `5d2a22a`
2. Task 2 RED: `50147f7`, GREEN: `0932202`

## Deviations from Plan

**1. [Process] Task 1's commit leaves two 02.1 test files red until Task 2**
- `tests/test_setup_voice.py` and `tests/test_setup_replies.py` pinned the old refusal (`setup_refused`, `calls_stopped` true, `== "refused"`). Task 1's mapping change made them fail; the plan scopes them to Task 2, whose RED commit rewrites them. Between `5d2a22a` and `50147f7` those two files fail. Task 1's own verify command (paths, flow, chat_setup, tick, pages) passed.

**2. [Scope note] Left alone on purpose**
- `app/web/js/chat.js` (line 349, `stage === "refused"`), `app/web/js/phone.js` (outcome list includes `"refused"`) and `app/web/js/dashboard.js` (`case "refused"`, "Said no on the setup call") still mention the old outcome. They are outside this plan's files, are harmless dead branches or labels for old rows on a developer's volume, and `tests/test_pages.py` pins the dashboard label.
- `.planning/ROADMAP.md` had uncommitted edits from the orchestrator (the Phase 03.1 entry) when this plan started; they are committed together with this plan's roadmap progress update.

Otherwise: plan executed as written.

## Known Stubs

None.

## Threat Flags

None. T-03-23 (a No or "band karo" switching off every call) is mitigated and tested in `test_setup_paths.py`, `test_setup_replies.py` and `test_setup_voice.py`; T-03-24 (the "said no" wording) is mitigated by the removed phrases and the honesty tests.

## Notes for plans 03-05, 03-06, 03-08 and Phase 4

- **Claims table (Phase 4):** a setup "No" is Not now (D-P6). Calls can only be stopped by "stop calling me" on a dose call (03-02) or the test call (03-06). Only demo reset clears the stop (D-P3). ROADMAP SC1's "on any call" reads with the setup-call exception.
- The only stop reason now written is `patient_stop`; the only stop alert kind is `stop_calls`. `setup_refused` as an alert kind survives only as an old-row label (`caregiver.py`, `test_alerts_api.py`).
- The phrase id `setup_refused` still exists in both phrase files and in `data/audio/manifest.json` (it is the dose-call stop goodbye). Do not delete it or its mp3s in the 03-08 pregen work.
- `apply_choice` / `apply_text` never return outcome `refused` now; anything that switches on `SetupState.outcome` can treat `refused` as legacy only.
- 03-06 (test call) must write its own stop reading; `_says_stop` in `setup.py` is private to the setup call and deliberately does not import `app.calls.dose`.
- The chat's `stopped` stage and the Setup call card's alert depend on the `stop_calls` alert kind and `chat_calls_stopped_asked` text from 03-01/03-02.
- Test-run note: the repo's pytest config already sets `-q`, so `bash scripts/test.sh -q` prints no summary line. Run without `-q` to see the counts.

## Self-Check: PASSED

- FOUND: `app/calls/setup.py` (`def _says_stop`), `app/api/chat.py`, `app/api/demo.py`, `data/phrases_en.json`, `data/phrases_hi.json`, the five test files
- FOUND commits: 5d2a22a, 50147f7, 0932202
- Acceptance greps: `"setup_refused"` in chat.py code 0, `stop_calls(conn` in chat.py 0, mapping line 1, demo hint 1, `alert_setup_refused` 0 in both phrase files, `"setup_refused"` kept 1, `_says_stop` 1, `== "refused"` in test_setup_replies.py 0
