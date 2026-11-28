---
phase: 02-setup-flow
plan: 04
subsystem: rx
tags: [confirmation-reducer, read-back, closed-choice, store, photo-lifecycle, provenance, hindi, tdd]
status: complete

requires:
  - phase: 02-setup-flow
    provides: schedule engine (02-01), brand matcher and doubt policy (02-02), hand-written fixtures and cards_from_response (02-03)
provides:
  - app/rx/model.py: FieldState, OptionOut, Awaiting, Medicine, Session, Input, RxTurn and the Ctx dataclass (re-exported by machine)
  - app/rx/extraction.py: to_medicines, refresh, facts, medicine_doubts, needs_duration, match_for
  - app/rx/readback.py: fill (strict, one pass), line, sentence, question, ask, reask, display_brand, localise, OPTION_LABELS
  - app/rx/machine.py: Ctx, new_session, start, apply_input, reopen, next_turn, view, finalise_rows, FinaliseError, InvalidInput, DURATION_CHOICES
  - app/rx/store.py: RX_ID_RE, RxStoreError, create_prescription, load_session, save_session, finalise, photo_path, delete_photo, janitor, active_prescription
  - prescriptions and medicines tables (both with provenance_kind), index ix_medicines_active
  - the whole Phase 2 phrase set (50 ids) in English and Hindi; loader requires identical slot names per phrase id
affects: [02-05 API and confirmation screen, 02-06 duplicate caution and SOS speech and unsupported edit, 02-08 utterance parser, 02-09 language switch, 02-11 and 02-12 live photo, 02-13 audio pregeneration, 03 dose calls]

actuals:
  tokens: 26400
  tasks: 3
  commits: 5
plan_head_before: 030f22efdf99c818da6f63a49ee10b60eb8fb12a
plan_head_after: 660f4b4eb054857779cabc89c29f0fe97467f696

tech-stack:
  added: []
  patterns:
    - "One Session document per prescription, changed only by a pure reducer (now and meals come in via Ctx); the store saves it only when expected_version matches"
    - "Doubt state is derived, never stored: medicine_doubts is recomputed from the current fields each turn, minus every field the caregiver has already settled (source caregiver_*)"
    - "Corrections are pending edits: pending_edit keeps a snapshot of the state before the first change, Undo restores it, an explicit Correct clears it"
    - "Templates are filled by one-pass slot replacement (KeyError on a missing or extra slot); the loader pins identical slot names across languages"
    - "Commit first, unlink second: finalise never touches the photo, delete_photo is the caller's step"

key-files:
  created:
    - app/rx/model.py
    - app/rx/extraction.py
    - app/rx/readback.py
    - app/rx/machine.py
    - app/rx/store.py
    - tests/test_machine.py
    - tests/test_rx_store.py
  modified:
    - app/db/schema.sql
    - app/refdata/loader.py
    - data/phrases_en.json
    - data/phrases_hi.json
    - tests/test_refdata.py
    - tests/test_demo_assets.py
    - tests/test_tts_probe.py

key-decisions:
  - "A closed choice (field, duration, brand_free, change_field, the unsupported question) answers an intent yes, no or unclear only with reask_choice or not_caught; nothing changes"
  - "A matched family never speaks a number it is unsure of: with the strength omitted the sentence says the family name with digits stripped (Dolo, not Dolo 650)"
  - "A caregiver-chosen brand resolves straight to that family (no fuzzy re-score that could demote it to near and loop the question); a name kept as written stays unmatched"
  - "Undo restores the state before the FIRST change since the last Correct, so two stacked changes are both undone together"
  - "Keep as written (unmatched name) reads the medicine back before confirming, see the deviation below"
  - "finalise_rows stores slots_json as [[meal, count], ...]; SOS and unsupported medicines get [] and no dates"

patterns-established:
  - "Option ids: field:value as in 02-02, plus correct, change, undo, keep, remove, duration:N and duration:ongoing; the unsupported question uses ids keep and remove with the label Keep without reminders"
  - "Button labels that are not data live in readback.OPTION_LABELS (Hindi not native-reviewed)"

requirements-completed: []

duration: 16min
completed: 2026-11-28
---

# Phase 2 Plan 04: Confirmation Reducer and Prescription Store Summary

**Nadi reads each medicine back one at a time, never speaks a doubtful value as fact, never lets a bare yes pass a closed choice, and a confirmed prescription becomes per-medicine dated rows that remember whether they came from a hand-written fixture.**

## Accomplishments

- Tracer (Task 1): the printed fixture goes from cards to a first turn that says "Dolo, one tablet, in the morning and at night, after food, for 5 days." then "Which strength: 500 or 650?" (650 appears nowhere before the question), through Correct at every read-back to the summary, then to finalised rows: Dolo 650 starts 28 Nov and ends 2 Dec, Pan 40 starts 29 Nov, Combiflam is SOS with slots `[]` and no dates. The store saves and reloads them as three `hand_written` rows. The fixture doubts really surface in the image (the open item from 02-03): Dolo strength `low_confidence`, Pan brand `sound_alike`, Combiflam none; neat shows Glucomet as `near` Glycomet and Telma `sound_alike`; messy asks the 1-1-1 pattern (0.45) and the Pan-D food (0.62).
- The reducer (Task 2): a bare yes, no or unclear at any closed choice, the duration question or the unmatched question only re-asks (state unchanged, pinned over every fixture in English and Hindi); a missing duration is asked with Ongoing among the options and SOS is never asked; Change then a field then a value gives a pending edit read back with Correct, Change and Undo change; a stale tap for another card is refused; reopen puts a confirmed medicine back and the cursor returns to the first other pending one; unmatched and "None of these" lead to Keep as written or Remove; `strength:other:375` keeps the written value, drops the row's composition, keeps the ingredient names and sets the card note only after Correct.
- The store (Task 3): `photo_path` builds a name only from a 32-hex id; `delete_photo` unlinks then stamps `photo_deleted_at` and is idempotent; `janitor` fails extracting rows ("interrupted by a restart"), abandons confirming or failed rows idle for 24 hours and deletes their photos, sweeps orphan copies and logs counts only; a fake `data/samples/printed.jpg` is byte-identical after every call.
- Phrases: all 50 phase ids exist in both languages with identical slot names, enforced by the loader; the Hindi file stays labelled "not native-reviewed".

## Task Commits

1. **Task 1 (tracer):** `557872b` feat: printed fixture to finalised rows, tables, store, first phrase set
2. **Task 2 (TDD):** RED `166f694` (26 failing tests: bare yes, duration, pending edits, brand_free, unsupported, reopen, loader slot check, phrase set) then GREEN `9ffad7c`
3. **Task 3 (TDD):** RED `b05bf09` (19 failing tests against stubs) then GREEN `660f4b4`

The plan is `type: execute` (tasks 2 and 3 carry `tdd="true"`), so no plan-level TDD gate record is required. Each RED was read from the failing output: behaviour assertions and NotImplementedError on the target stubs, no collection or import errors.

Tracer feedback gate: the tracer had no `gate="blocking-human"`; the automated verify (the four test modules, then the full suite) was re-run end to end after the task and passed before Tasks 2 and 3 expanded.

## Verification (real counts)

- `bash scripts/test.sh` full run in the image: **879 passed, 4 skipped** (807 passed, 3 skipped after wave 1). The 4 skips are the 3 sample-photo checks (a user action) and the "every other fixed phrase has an mp3" check, skipped with "run scripts/pregen_audio.py with the key (plan 02-13)".
- Acceptance greps: `CREATE TABLE IF NOT EXISTS prescriptions` 1, `... medicines` 1, `provenance_kind` in schema.sql 3 lines, `"ask_strength"` in phrases_hi.json 1, `def finalise_rows` 1, `def janitor` 1, `RX_ID_RE` in store.py 4, `"reask_choice"` en 1, `"ask_duration"` hi 1, `"vision_failed"` hi 1, "please ask your doctor or pharmacist" en 1, `slot` in loader.py 2, wall-clock guard grep over `app/` outside `app/clock.py` returns 0 lines.
- Mutation checks (not committed): passing `omit=set()` to the first sentence of a doubtful medicine made 3 tests fail; making `_closed_choice_reply` return nothing made 4 fail. Both caught, then reverted.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 3 - Blocking] test_tts_probe counted exactly four phrases**
- **Found during:** Task 1 full-suite run
- **Issue:** five tests in tests/test_tts_probe.py copy `data/` and assert exactly 4 mp3 requests (2 phrases x 2 languages); the new phrase set made it 48 (outside the plan's files list)
- **Fix:** the test fixture keeps only `test_call` and `test_call_end` in its copied phrase files, so the pre-generation mechanics are still pinned unchanged. The real phrase set is checked by test_demo_assets and test_refdata.
- **Files modified:** tests/test_tts_probe.py
- **Commit:** 557872b

**2. [Rule 2 - Missing critical] Unsupported medicines needed a path through the reducer**
- **Found during:** Task 2
- **Issue:** finalise_rows must never ring for an unsupported medicine, but a pending unsupported medicine would otherwise leave the session stuck (plan 02-06 owns the proper `unsupported` and `edit` kinds)
- **Fix:** an unsupported medicine says `unsupported_line` and `ask_unsupported_next` and waits as `confirm` with reason `unsupported` and options keep ("Keep without reminders") and remove. A bare yes re-asks. 02-06 can replace this with its own kind.
- **Files modified:** app/rx/machine.py, tests/test_machine.py
- **Commit:** 9ffad7c

### Plan interpretation (flagged for the verifier)

**3. Keep as written reads the medicine back before it is confirmed.** The plan says "keep confirms it with match tier none and the note". Here Keep sets `match_tier` none and the note "Not in Nadi's medicine list — ingredients not known", then the medicine still goes through the normal remaining steps (any open pattern, food or duration question, then the full read-back ending "Is that correct?"). Reason: an unmatched medicine gets no doubts from the policy except the brand, so confirming at once would schedule a medicine whose timing was never read back. The cost is one extra tap. If a literal "Keep confirms" is wanted, it is a three-line change in `_keep_unmatched`.

**4. `Ctx` is defined in app/rx/model.py** and re-exported by `app.rx.machine`, to avoid a circular import between extraction and machine. `from app.rx.machine import Ctx` works as the plan states.

**5. Form is also filled from a multi-row family when all rows agree** (the plan says a resolved one-row family). It is read back like everything else and its source is `match`.

## Requirements

RX-02, RX-04, RX-05, CONF-03, CONF-04, CONF-05 and CONF-08 are all left **Pending** in REQUIREMENTS.md. This plan is the domain half only: there is no route or screen yet, so no caregiver can do any of these end to end.
- RX-02: the cards carry value, confidence and source into every medicine field, but extraction itself is the fixtures; the live path is plans 02-11 and 02-12.
- RX-04: the matched brand and its generic ingredients are on every medicine and in the view, "I can't find that name" is spoken; showing them on a screen is 02-05.
- RX-05: the deletion mechanics and the janitor are proven, but nothing yet calls `delete_photo` after a confirm or `janitor` at startup (02-05).
- CONF-03, CONF-04, CONF-05: proven at the reducer level (the plan's own stated scope); they need the confirmation screen and the voice and text parser to be true for a user.
- CONF-08: `finalise_rows` and `finalise` exist and are tested; the summary screen and the confirm endpoint come in 02-05.

## Known Stubs

None in the code. Not yet used, by design (later plans wire them): phrases `sos_explain`, `dup_caution`, `rx_saved`, `rx_added`, `ask_fill_in`, `voice_demo`, `voice_failed`, `reading_photo`, `vision_failed`, and the Session flags `sos_explained` and `dup_cautioned`. Only English and Hindi exist; the demo audio for the new phrases is not generated (plan 02-13), which `tests/test_demo_assets.py` reports as a skip, not a pass.

## Notes for later plans

- `OPTION_LABELS` in app/rx/readback.py holds the button labels (Correct, Change, Undo change, Keep as written, Remove, the field names, durations) and the Hindi food, form, dose and "None of these" labels. They are authored by Claude and not native-reviewed, the same as the Hindi phrases (D-17); 02-13 or the developer spot-check should look at them.
- A language switch (02-09) must re-localise `awaiting.options` labels; they are stored already translated.
- `save_session(..., status=)` can move a prescription (for example extracting to confirming) in the same versioned write; the version stored inside `session_json` is overwritten by the column on load.
- Pattern option labels are the codes themselves (1-0-1), so the spoken question reads the code; worth a plain-words label if the audio sounds poor.

## Threat Flags

None. No new endpoint, auth path or network access. T-02-08 (template injection), T-02-09 (rubber-stamping) and T-02-10 (double submit and path safety) are mitigated and pinned by tests; T-02-SC no packages added.

## Self-Check: PASSED

- FOUND: app/rx/model.py, extraction.py, readback.py, machine.py, store.py; tests/test_machine.py, tests/test_rx_store.py
- FOUND: commits 557872b, 166f694, 9ffad7c, b05bf09, 660f4b4 are ancestors of HEAD; full suite 879 passed, 4 skipped
