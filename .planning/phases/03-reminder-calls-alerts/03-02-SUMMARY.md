---
phase: 03-reminder-calls-alerts
plan: 02
subsystem: dose-calls
tags: [dose-calls, voice, safety, warning-words, stop-calls, stt, fastapi, phone-js]
status: complete

requires:
  - phase: 03-reminder-calls-alerts
    provides: "plan 03-01: dose_slots, dose_store.settle/current_turn/patient_turns, dose-reply, the dose call card, the 13 dose and alert phrases"
  - phase: 02.1-chat-setup
    provides: "setup-voice's guard order, ScriptedSTT/use_stt test helpers, repo.stop_calls/add_alert"
provides:
  - "app/calls/dose.py: dose_meaning (whitelist reading), find_warning, wants_stop, ask_again, safety_lines (plus private _tokens, _runs, _has)"
  - "app/calls/safety.py: PATIENT_STOP_REASON, stop_all, raise_warning (reused by plan 03-06 for setup and test calls)"
  - "POST /api/calls/{call_id}/dose-voice and the hold-to-talk mic on the dose call card (doseVoice(turn))"
  - "dose-reply and dose-voice share one claim / turn rows / settle transaction helper (_conclude)"
  - "data: intents taken / not_yet / stop_calls lists (en, hi) and warning_words variants (en, Hinglish, Devanagari)"
affects: [03-03, 03-04, 03-05, 03-06, 03-07, 03-08]

actuals:
  tokens: 15200
  tasks: 2
  commits: 3
plan_head_before: 620c5b8453cc7da6b678ae07828a01a94e8a0c64
plan_head_after: 75da1a91e3a4dc14146cc440776b90d4117172c6

tech-stack:
  added: []
  patterns:
    - "Dose replies are read by token-run matching over normalise() and the intents / lexicon lists, never utterance.parse; taken is whitelist-only (every word inside a taken phrase or a courtesy word)"
    - "dose-voice decides ONE outcome before any write: stop wins for the call outcome, the warning is never dropped (its 108 line is said first and its alert is written in the same transaction)"
    - "Safety writes (flag, alerts) run inside _conclude before settle, which reads the stop flag; events are published only after the single commit"

key-files:
  created:
    - app/calls/safety.py
    - tests/test_dose_voice.py
    - tests/test_dose_safety.py
  modified:
    - app/calls/dose.py
    - app/api/dose.py
    - app/web/js/phone.js
    - data/intents_en.json
    - data/intents_hi.json
    - data/warning_words.json

key-decisions:
  - "A reply holding both a warning word and a stop phrase has exactly one call outcome, 'stopped': say [call_warning, setup_refused], one 'warning' and one 'stop_calls' alert in the same transaction, patient turn intent 'stop'"
  - "A stop can only be cleared by demo reset in this phase (D-P3): no resume path exists anywhere; the README and deck must say so (Phase 4)"
  - "dose_meaning reads both languages' lists whatever the call language; any negation token or later phrase is not_yet (a plain no is a re-call, the safe recoverable result)"

patterns-established:
  - "_conclude(conn, call_id, outcome, patient_row, says, now, ref, before_settle=None) in app/api/dose.py is the one place a dose reply ends a call; plan 03-05 should extend it, not copy it"
  - "Unclear count = trailing run of patient call_turns rows with intent 'unclear' (+1 for the row being written); plan 03-05 replaces it with its per-step Conv.unclear"

requirements-completed: [CALL-10, CALL-11, SAFE-01]

duration: 22 min
completed: 2026-11-29
---

# Phase 3 Plan 02: Voice and safety on the dose call Summary

**On a dose call the patient can hold the mic and say "haan, le li" (Taken) or "abhi nahi" (Not yet, one re-call); hedges and silence are asked again with taps pointed out from the second; a warning word gets the 108 line and a caregiver alert; "band karo" / "stop calling me" stops all calls for good and tells the caregiver. No model is involved anywhere in this path.**

## Accomplishments

- **Tracer (Task 1).** `dose_meaning` is a whitelist: Taken only when every spoken word sits inside a taken phrase or is a courtesy word; any not_yet phrase, lexicon "later" phrase or negation token is Not yet; everything else ("ok", "theek hai", "haan lekin", "okay wait", "yes maybe", noise, empty) is unclear and is asked again. `dose-voice` copies setup-voice's guard order (411/400/413, call checked before the body, 422, 415, 2 MB cap, stale version 409 before STT), sends the slot's medicine names to Saaras as keyterms, deletes the audio in a `finally`, returns `heard` once and never stores it (`call_turns.text` NULL).
- **Safety (Task 2, TDD).** Order on every voice reply: warning, stop, meaning. Warning words (five categories, en, Hinglish, Devanagari, no negation filter: "no chest pain" still warns) end the call as `warning`, say the 108 line, and write one `warning` alert from the filled template (patient's name only). Stop phrases (exact, a later phrase cancels it) end the call as `stopped`, set the stop flag (reason `patient_stop`), write one `stop_calls` alert and say the existing goodbye.
- **Shared transaction helper.** Taps and voice both end a call through `_conclude`: the active-to-ended claim, turn rows, optional safety writes and `settle` in one transaction, one commit, events published afterwards.

## Final lists

- **taken (en):** taken, i took it, i took them, i have taken it, i have taken them, done, yes, yeah, yep
- **taken (hi):** haan, haan ji, ji haan, le li, le liya, le li hai, kha li, kha liya, maine le li, हाँ, हां, जी हाँ, ले ली, ले लिया, खा ली, खा लिया
- **courtesy words (ignored beside a taken phrase):** ji, jee, please, thanks, thank, you, already, maine, ne, hai, hain, है, हैं, जी
- **not_yet:** en: not yet, later, not now, i will take it later; hi: abhi nahi, baad mein, nahi li, अभी नहीं, बाद में (plus the lexicon "later" list and any lexicon negation token)
- **stop_calls (en):** stop calling me, stop calling, stop the calls, do not call me, don't call me, no more calls
- **stop_calls (hi):** band karo, call band karo, call mat karo, call mat karna, phone mat karo, फोन मत करो, कॉल बंद करो, बंद करो
- **warning categories:** breathing, chest_pain, swelling, bleeding, fainting; variants in `data/warning_words.json` (Hindi not native-reviewed, marked in `_meta`)

## Warning-plus-stop rule

One reply with a warning word and a stop phrase has one call outcome, `stopped`: Nadi says `call_warning` then `setup_refused`, exactly one `warning` alert and one `stop_calls` alert are written in the same transaction, the stop flag reason is `patient_stop`, the slot is `stopped`, and the patient turn has intent `stop`. Events publish as `call.ended`, `alert.created`, `alert.created`, `dose.changed`.

## A stop is cleared only by demo reset

`stop_all` sets the same `calls_stopped` flag the setup refusal used. Nothing resumes calls except `POST /api/demo/reset` (D-P3). The README and the deck (Phase 4) must say so.

## Task Commits

1. **Task 1 (tracer): hold the mic on a dose call** - `7127db7` (feat)
2. **Task 2 RED: warning words and stop on a dose call tests** - `a55e31f` (test)
3. **Task 2 GREEN: find_warning, wants_stop, safety.py, dose-voice safety order, warning_words** - `75da1a9` (feat)

Plan metadata commit follows this summary.

## Deviations from Plan

### Auto-fixed Issues

None needing a rule. Small choices inside the plan's latitude:

- `stop_all` / `raise_warning` take `(conn, ref, patient, now_iso)` as the plan names them; both return `[("alert.created", ...)]` and never commit.
- `hain` / `हैं` were added to the courtesy set (the plan's list ended at `hai`/`है`/`जी`): "le li hain" is a natural taken reply and the extra word cannot change a meaning.
- `dose-reply` was refactored onto the shared `_conclude` helper (same claim, rows, settle and publish order; the 03-01 tests in `tests/test_dose_flow.py` pass unchanged).
- `data/warning_words.json` was rewritten with `json.dump(indent=2)`, so the diff reformats existing arrays across lines; the content of the original phrases is unchanged.
- Tests cover (g) for warning and stop in `tests/test_dose_safety.py` (the plan's Task 2 file) and for taken / not_yet in `tests/test_dose_voice.py`.

**Total deviations:** 0 rule-based; the items above are scope-neutral.

## Test Results

- `bash scripts/test.sh -q`: exit 0 (full suite, demo mode, Docker). Task 1 verify set (`test_dose_voice`, `test_dose_flow`, `test_utterance`, `test_refdata`, `test_pages`) and Task 2 set (`test_dose_safety`, `test_dose_voice`, `test_dose_flow`, `test_refdata`) pass; `tests/test_utterance.py` untouched.
- `node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js`: exit 0.
- `bash scripts/smoke.sh`: SMOKE OK.
- Acceptance greps: `"/dose-voice"` in phone.js 1, `def dose_meaning` 1, `def find_warning` 1, `def stop_all` 1.
- Live voice on a real microphone is an end-of-phase human check (plan 03-07).

## Known Stubs

None. The Hindi intents, warning and stop wording is authored by Claude and not native-reviewed (labelled in each file's `_meta`).

## Notes for later plans

- **03-03:** alerts of kinds `warning` and `stop_calls` now exist (messages are the filled `alert_warning` / `alert_stop_calls` templates); the Alerts card should render them. `alert.created` events carry `{id, kind, message}`.
- **03-04:** `app/calls/safety.py` does not touch the setup call; per D-P6 the setup "No" stays Not now. Do not import `dose.wants_stop` on the setup call.
- **03-05:** extend `_conclude` and the unclear path in `app/api/dose.py`; the unclear path writes patient intent `'unclear'`, source `stt`, text NULL, then one nadi row per line. The understanding fallback may only run for `meaning == "unclear"` after the warning and stop checks (already ahead of it). `repeat` / `which one` replies are unclear in this plan.
- **03-06:** reuse `safety.stop_all` / `safety.raise_warning` with the same transaction pattern; `_active_dose_call` is the dose-call guard, the test-call routes need their own WR-04 guards. `/api/calls/{id}/reply` and `/reply-voice` still do not check the call kind.
- Test helpers: `tests/test_dose_voice.py` exports `voice(client, call_id, version)`, `ring(client)`, `turns_of`, `CountingLLM`; `tests/test_dose_safety.py` has `alerts(client, kind)`, `stop_flag`, `every_stored_word`.

## Threat Flags

None beyond the plan's threat model (T-03-07 to T-03-10, T-03-12, T-03-13 mitigated and tested).

## Self-Check: PASSED

- Created files exist: `app/calls/safety.py`, `tests/test_dose_voice.py`, `tests/test_dose_safety.py`.
- Commits `7127db7`, `a55e31f` and `75da1a9` are on `main`.
