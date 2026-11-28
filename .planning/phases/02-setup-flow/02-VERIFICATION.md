---
phase: 02-setup-flow
verified: 2026-11-28T00:00:00Z
status: human_needed
score: 5/5 must-haves verified
covered_files:
  - ".planning/phases/02-setup-flow/02-01-PLAN.md"
  - ".planning/phases/02-setup-flow/02-01-SUMMARY.md"
  - ".planning/phases/02-setup-flow/02-02-PLAN.md"
  - ".planning/phases/02-setup-flow/02-02-SUMMARY.md"
  - ".planning/phases/02-setup-flow/02-03-PLAN.md"
  - ".planning/phases/02-setup-flow/02-03-SUMMARY.md"
  - ".planning/phases/02-setup-flow/02-04-PLAN.md"
  - ".planning/phases/02-setup-flow/02-04-SUMMARY.md"
  - ".planning/phases/02-setup-flow/02-05-PLAN.md"
  - ".planning/phases/02-setup-flow/02-05-SUMMARY.md"
  - ".planning/phases/02-setup-flow/02-06-PLAN.md"
  - ".planning/phases/02-setup-flow/02-06-SUMMARY.md"
  - ".planning/phases/02-setup-flow/02-07-PLAN.md"
  - ".planning/phases/02-setup-flow/02-07-SUMMARY.md"
  - ".planning/phases/02-setup-flow/02-08-PLAN.md"
  - ".planning/phases/02-setup-flow/02-08-SUMMARY.md"
  - ".planning/phases/02-setup-flow/02-09-PLAN.md"
  - ".planning/phases/02-setup-flow/02-09-SUMMARY.md"
  - ".planning/phases/02-setup-flow/02-10-PLAN.md"
  - ".planning/phases/02-setup-flow/02-10-SUMMARY.md"
  - ".planning/phases/02-setup-flow/02-11-PLAN.md"
  - ".planning/phases/02-setup-flow/02-11-SUMMARY.md"
  - ".planning/phases/02-setup-flow/02-12-PLAN.md"
  - ".planning/phases/02-setup-flow/02-12-SUMMARY.md"
  - ".planning/phases/02-setup-flow/02-13-PLAN.md"
  - ".planning/phases/02-setup-flow/02-13-SUMMARY.md"
  - "app/api/rx.py"
  - "app/api/rx_upload.py"
  - "app/api/rx_voice.py"
  - "app/privacy.py"
  - "app/rx/doubt.py"
  - "app/rx/extraction.py"
  - "app/rx/machine.py"
  - "app/schedule/engine.py"
covered_digest: "v4:sha256:4be941c34419e5efec3a4a6502dc3853bd422da0d9f9cbedbc1ce0935c5cc745"
behavior_unverified: 0
overrides_applied: 0
re_verification: null
gaps: []
deferred: []
human_verification:
  - test: "Open Setup in a real browser on a laptop and at 375 px wide (Chrome and, if possible, iPhone Safari). Pick each of the 3 samples, walk it to the summary by tap, confirm, and open the Dashboard."
    expected: "Cards show every field with its word (high/medium/low or 'set by you'); one question at a time; the summary is grouped per meal slot with the hand-written label; after Confirm the photo panel is gone and the Dashboard lists upcoming doses. Nothing overflows or is unreachable at 375 px."
    why_human: "Only headless Chrome was used by executors. Layout, tap targets and readability for an elderly or low-vision caregiver cannot be proven by tests."
  - test: "Make the 3 self-made sample photos (printed, neat, messy) and drop them in data/samples/ (see data/samples/SAMPLE_SCRIPTS.md); reload Setup and start each sample."
    expected: "The photo appears beside the read-back (CONF-01) and the fixtures still match what is printed on it."
    why_human: "data/samples holds no .jpg files, so in the real demo the photo panel is empty. The 3 photo tests are skipped for the same reason. The code path (copy, serve, delete) is verified with a synthetic JPEG; the real photos are the developer's own assets."
  - test: "With a real key, upload a real prescription photo (RX-01/RX-02) and run the Document AI probe on the samples (D-12)."
    expected: "The job completes inside 90 s, cards_from_response reads the live response shape into brand, strength, form, dose count, pattern, food, duration with per-field confidence; if the shape differs, Nadi asks more (every field doubtful) rather than guessing, and a total miss offers Retake or Type the medicines."
    why_human: "The live Document AI response shape is unverified; live upload is tested only against mocks."
  - test: "On localhost over Chrome desktop and on a phone (Android Chrome, iPhone Safari over a tunnel), hold the mic button and say 'haan', 'theek hai', '500 not 650', 'afternoon also', '5 days', and a Hinglish reply, with a real key."
    expected: "Recording stops at 15 s, Saaras (codemix, keyterms = this prescription's brand names) returns text the same way typed input does, brand names stay in Latin script, the caregiver sees what was heard, and without a key Nadi says voice is not available and changes nothing."
    why_human: "Real-browser MediaRecorder, mic permission, Saaras on real speech and the live keyterms behaviour have never been run by a person (VOICE-02, VOICE-03)."
  - test: "With a real key, trigger a free-form correction that the phrase lists cannot parse (for example a long Hinglish sentence) and watch the logs and the result."
    expected: "sarvam-105b is called only with the scrubbed text (names, mobile, Aadhaar, PAN, ABHA replaced by tokens), its answer is validated against the closed schema, and an invalid or unavailable answer falls back to 'not caught' with no state change."
    why_human: "sarvam-105b has never been called for real; SAFE-02 is proven against fake LLMs and the scrubber's own tests, not the live model."
  - test: "Listen to the 6 Hindi Bulbul clips and the 10 newly generated lines (Augmentin Duo ... Pan-D, en and hi) and give a verdict."
    expected: "Speaker, pace and brand pronunciation are clear and calm for an elderly listener; any mangled brand is recorded for a pronunciation dictionary."
    why_human: "Audio quality is subjective; the developer has not yet given a listening verdict."
  - test: "A native Hindi (and Hinglish) speaker reads data/phrases_hi.json, the new rx_remove_ask and the 'रखें' label, and data/lexicon.json; an English speaker re-reads the English negation vocabulary."
    expected: "Wording is natural and safe; negations such as 'theek nahi hai', 'mat hatao', 'don't remove' behave as a person expects."
    why_human: "All Hindi is author-written; the review fixer says a native-speaker read is still worthwhile (CR-01 note)."
  - test: "Check the 6 drug compositions in data/drugs.csv that were web-checked as 'unverified' (and the 1 that was corrected) against a pharmacist or the physical strip."
    expected: "Generic ingredients and strengths match the real product; anything uncertain is removed or labelled."
    why_human: "Compositions were web-verified (49 OK, 1 corrected, 6 unverified), never physically checked, and shorthand.json says 'not clinically reviewed'."
  - test: "Decide whether hand-written fixture confidences should read as 'sample value' instead of high/medium/low on the cards (review item IN-02)."
    expected: "A judge looking only at a card, not at the provenance banner, does not mistake invented numbers for Sarvam's scores."
    why_human: "A product and honesty judgement for the deck-versus-code rule; the banner is present, the per-field words are not marked."
  - test: "At the 'What should I change?' prompt, say or type '5 days'."
    expected: "It should not be read as the fifth option (Food); the answer should either set the duration or be 'not caught'."
    why_human: "Observed in a scripted run: '5 days' there opens the Food question. It fails safe (a question, no data change), so it is not a blocker, but a person should decide whether bare ordinals should choose an option in that prompt."
---

# Phase 2: Setup Flow Verification Report

**Phase Goal:** A caregiver turns a prescription photo into a correct, confirmed dose schedule by listening to Nadi read each medicine back in English or Hindi and confirming or correcting it by voice or tap (the core value, end to end)
**Verified:** 2026-11-28
**Status:** human_needed (no code gaps; remaining items need a person or a live key)
**Re-verification:** No, initial verification

## How this was checked

Not from SUMMARY.md. On HEAD, with SARVAM_API_KEY empty and no live Sarvam call:

- `bash scripts/test.sh` run again: **1527 passed, 3 skipped** (the 3 skips are the sample-photo checks, because no `.jpg` exists in `data/samples`).
- `bash scripts/smoke.sh` run again: **SMOKE OK** (includes "Phase 2 sample to schedule: saved 8 dose group(s) ... photo is gone (404)"). `fresh_clone_smoke.sh` was not re-run (needs a clean tracked tree; the tree has two untracked files only, so it could be run, but the smoke covers the same path). The fixer's earlier FRESH CLONE OK is not independently re-confirmed.
- Four scripted API scenarios (TestClient in the project image, hand-written fixtures, synthetic JPEG, `TZ=UTC` for two of them) driving the real routes. Results are quoted per truth below.
- Source read: `app/rx/doubt.py`, `app/rx/extraction.py`, `app/api/rx.py`, `app/api/rx_voice.py`, `app/api/rx_upload.py`, `app/rx/vision_job.py`, `app/providers/registry.py`, `app/providers/sarvam/stt.py`, `app/web/js/{confirm,upload,voice_io,upcoming}.js`.
- The two claims the fixer called overstated before the fix, CONF-04 and CONF-03, were tested independently (below). Both hold now.

## Goal Achievement

### Observable Truths (the 5 ROADMAP Phase 2 success criteria)

| # | Truth | Status | Evidence |
|---|-------|--------|----------|
| 1 | Photo (live) or sample (demo) gives every medicine with brand, strength, form, dose count, pattern, food, duration, each with confidence, plus generic ingredients (FDC included); a name not in `drugs.csv` is flagged "I can't find that name", never guessed | VERIFIED (demo path run; live path mocks only, see human items 1, 2, 3) | Demo: `POST /api/rx/sample/printed` returns cards with per-field confidence words (`confirm.js` `provenanceWord`), ingredients line "paracetamol", Combiflam "ibuprofen + paracetamol" (FDC). Added medicine "Zyqwx Plus": `match_tier none`, ingredients line "I can't find that name.", never matched. Live: `rx_upload.py` -> `store.create_extracting` -> `vision_job.run_extraction` -> `cards_from_response` -> `new_session`; 90 s hard budget, no retry after timeout; unknown shape gives no cards and Retake or Type the medicines. Absent confidence is treated as 0.0 (WR-06) so Nadi asks more, never less. |
| 2 | Nadi reads each medicine aloud one at a time in English or Hindi beside the photo; caregiver holds to talk (<=15 s) and says correct / haan / "500, not 650" / "afternoon also" / "5 days" (or types or taps) and Nadi reads the updated medicine back | VERIFIED for typed and tap and Hindi; hold-to-talk code present and unit-tested against mocks (human items 4, 6, 7) | Typed run (en): "500, not 650" -> "Dolo 500, one tablet, in the morning and at night, after food, for 5 days. Is that correct?"; "afternoon also" -> "...in the morning, at noon and at night..."; "7 days" -> "...for 7 days. Is that correct?". Hindi profile on messy sample reads every line in Devanagari with brand names Latin; `/api/rx/{id}/language` switches read-back language. `recorder.js` caps at 15 s (`maxMs=15000`), `voice_io.holdToTalk` binds pointer and key events, `rx_voice.py` sends `saaras:v4` `codemix` with `keyterms` (<=50 terms, <=64 chars), transcript goes through the same `understand_and_apply` as typed text, audio is never stored; no key gives "Voice isn't available in demo mode". Photo copy served at `/api/rx/{id}/photo` (no real sample photos exist yet, see human item 2). |
| 3 | Nadi never guesses: low-confidence, unmatched and sound-alike fields are a closed choice a bare yes cannot pass; missing duration asked ("ongoing" accepted); unsupported patterns get "I can't schedule this" | VERIFIED | CONF-04 re-tested independently: printed sample strength 0.55 -> "Which strength: 500 or 650?" with the value never spoken; bare "yes" and "haan" both returned "Please choose one: 500 or 650." and changed nothing. Messy sample (Hindi): Augmentin pattern 0.45, strength 0.76, duration 0.74 each became closed questions (`1-1-1 या 1-0-1`, `625?`, duration options 5/7/10/14/30 days/चलता रहेगा); Pan-D brand/strength/food/duration asked. Neat sample: "Glucomet 500" asked as "Glycomet or Glucobay 50?" with "None of these". Weekly edit: "Glucomet 500: I can't schedule this — please ask your doctor or pharmacist." then only Keep without reminders / Remove / Undo. CR-03 form lock (`listed_form_reason`) and WR-01 lock (`is_locked`) present in `extraction.py` and `machine.py`. A denial ("that isn't correct") opens "What should I change?" and never confirms (CR-01). |
| 4 | Two medicines sharing an ingredient: only the caution is spoken; caregiver confirms a summary with dose times from the patient's meal times in IST (grouped per meal slot, SOS no reminder with a one-time explanation, end dates shown); dashboard lists upcoming doses; photo deleted | VERIFIED | Printed sample run: spoken lines after Combiflam are exactly "Medicines marked 'when needed' get no reminder — Nadi will not call for them." then "Two medicines contain paracetamol — please confirm with your doctor." then the summary prompt. Summary groups: Breakfast 07:30 before food (Pan 40), 08:30 after food (Dolo 500), Dinner 21:00 after dinner; dates "from 28 Nov to 2 Dec"; SOS "When needed — no reminder"; label "Hand-written fixture (not recorded output)" on every entry. Messy sample in Hindi: three scheduled medicines with 08:30/14:00/21:00 groups, confirm said "शेड्यूल सेव हो गया है।", `uploads/` directory empty afterwards (photo deleted). Smoke: dashboard route `/api/schedule/upcoming` returned 8 dose groups and the photo URL gave 404. `upcoming.js` is mounted by `dashboard.js`. Ran under `TZ=UTC` as well. |
| 5 | Tests show the schedule engine passes the hand-written table including under a UTC container clock, and that Aadhaar, PAN, ABHA, mobile numbers and the patient's name are removed from any text before it reaches the LLM | VERIFIED | `tests/test_schedule_engine.py` parametrised over UTC, Asia/Kolkata, Pacific/Kiritimati, America/Los_Angeles with `time.tzset()` (26 tests, all in the passing 1527). `tests/test_privacy.py` covers PAN, ABHA (digit and address forms), Aadhaar, mobile with separators and the patient's own name; WR-03 digit backstop refuses 8+ digits in a row. Wiring: `providers/registry.py` builds the only live LLM as `ScrubbedLLM(SarvamLLM(settings), Scrubber())`; `SarvamLLM(` appears nowhere else in `app/` or `scripts/`. The unverified part is the live model call (human item 5). |

**Score:** 5/5 truths verified, 0 present-but-behavior-unverified. The behavior-dependent truths (denial never confirms, remove needs a second yes, photo deleted after commit, bare yes never passes a doubt, 90 s timeout not retried) each have a passing test and were also exercised by my scripted runs.

### Required Artifacts

| Artifact | Expected | Status | Details |
|----------|----------|--------|---------|
| `app/schedule/{patterns,engine}.py` | Shorthand to IST dose times, groups, unsupported reasons | VERIFIED | Substantive; used by `api/schedule.py`, summary, and store; table tests pass under 4 zones |
| `app/rx/matcher.py`, `doubt.py`, `ingredients.py`, `data/drugs.csv` (56 rows), `sound_alike.csv` | Closed-world brand match and doubt policy | VERIFIED | Read in full; low-confidence brand, strength, form, pattern, dose, food, duration all closed choices |
| `app/rx/{model,extraction,machine,readback,store}.py` | Session core, reducer, read-back, provenance store | VERIFIED | `machine.py` 1217 lines; routes call `apply_input`, `finalise_rows`, `reopen`, `start` |
| `app/rx/utterance.py`, `data/lexicon.json`, `data/eval/setup_utterances.json` | EN/HI/Hinglish parser, eval | VERIFIED | Eval run inside the suite: n=231, accuracy 1.000 overall (the labels were written before the CR-01 fix per the fix report; I did not re-derive that claim) |
| `app/api/rx.py`, `rx_edit.py`, `rx_voice.py`, `rx_upload.py`, `schedule.py` | Routes | VERIFIED | All registered; ids validated before SQL or paths; stale-version checks return 409 |
| `app/rx/vision_job.py`, `photo.py`, `providers/sarvam/docai.py` | Live upload job | VERIFIED (mocked) | Hard 90 s, one retry for non-timeout failures, photo re-encoded as clean JPEG; live shape unverified |
| `app/rx/llm_fallback.py`, `app/privacy.py` | Scrubbed LLM fallback | VERIFIED | Only reachable via `ScrubbedLLM`; closed intent schema |
| `app/web/js/{confirm,upload,voice_io,recorder,upcoming,dashboard,setup,samples}.js` | UI | VERIFIED (code and headless only) | Imports resolve; `capture="environment"` file input; fetches match route paths |
| `data/audio/*.mp3` (133 files), `scripts/pregen_audio.py` | Committed Bulbul demo audio | VERIFIED | The "every demo line has an mp3" test passes (no longer skipped) after the 10 new clips |

### Key Link Verification

| From | To | Via | Status |
|------|----|-----|--------|
| `setup.js` | `upload.js` -> `confirm.js` | `mountUpload`, `mountConfirm` | WIRED |
| `confirm.js` | `/api/rx/*` answer, answer-voice, language, confirm, reopen, medicines, abandon | fetch | WIRED |
| `rx_upload.py` | `vision_job.run_extraction` -> `new_session` -> `store.set_extraction_result` | `start_extraction` | WIRED |
| `rx_voice.py` | `providers.stt.transcribe` -> `understand_and_apply` | typed and voice share one path | WIRED |
| `registry.build_providers` | `ScrubbedLLM(SarvamLLM)` | only constructor of the live LLM | WIRED |
| `api/rx.py` confirm | `store` rows -> `api/schedule.py` upcoming -> `upcoming.js` -> dashboard | `finalise_rows`, `active_medicines` | WIRED |
| photo copy | deleted after the confirming commit, and by `store.sweep` on a 15-minute app-clock cadence, after Start over, and after failures | `store.delete_photo`, `maybe_sweep` in the 5 s tick | WIRED |

### Data-Flow Trace (Level 4)

| Artifact | Data | Source | Real data | Status |
|----------|------|--------|-----------|--------|
| Summary groups | dose times | `schedule.engine` over patient meal times in the DB | Yes (08:30/21:00 etc. follow the profile) | FLOWING |
| Dashboard upcoming | rows | `store.active_medicines` written at confirm | Yes | FLOWING |
| Cards | fields and confidence | fixture (demo) or Document AI (live) through `cards_from_response` | Demo: hand-written by design (D-16, labelled). Live: mocks only | FLOWING (demo) |
| Ingredients | `generic_ingredients` | `drugs.csv` row | Yes | FLOWING |

### Behavioral Spot-Checks

| Behavior | Command | Result | Status |
|----------|---------|--------|--------|
| Whole suite | `bash scripts/test.sh` | 1527 passed, 3 skipped | PASS |
| Compose smoke including Phase 2 path | `bash scripts/smoke.sh` | SMOKE OK | PASS |
| Bare yes on a doubtful strength | scripted API run | refused, same question | PASS |
| "500, not 650", "afternoon also", "7 days" | scripted API run | read back updated | PASS |
| Hindi messy sample to saved schedule, photo removed | scripted API run | saved, `uploads/` empty | PASS |
| Weekly edit | scripted API run | "I can't schedule this" | PASS |
| Unmatched added name | scripted API run | "I can't find that name." | PASS |

### Probe Execution

SKIPPED. No `scripts/*/tests/probe-*.sh` are declared by this phase's plans. (`scripts/probes/` holds the developer's live-key probes, which must not be run by a verifier.)

### Requirements Coverage

All 23 IDs appear in the PLAN frontmatter of at least one of the 13 plans and in ROADMAP Phase 2; no ID in REQUIREMENTS.md mapped to Phase 2 is orphaned.

| Requirement | Status | Evidence |
|-------------|--------|----------|
| RX-01 upload or take photo | SATISFIED in code (live untested) | `upload.js` file input with `capture`, `/api/rx/upload`, demo message without key |
| RX-02 extraction with per-field confidence | SATISFIED in code (live shape unverified) | `docai.py`, `cards_from_response`, WR-06 safety net |
| RX-04 match, generics incl. FDC, unmatched flagged | SATISFIED | printed and neat runs |
| RX-05 photo deleted on confirm | SATISFIED | run showed empty `uploads/`, 404 on photo URL |
| CONF-01 read back one at a time with photo | SATISFIED in code; real photos absent (human item 2) | `photo_url` in view; demo has none until samples are made |
| CONF-02 confirm or correct by voice | SATISFIED typed; voice mock only | runs above; human item 4 |
| CONF-03 read back after every correction | SATISFIED after WR-02 and CR-01 | removal needs a read-back and second yes; every edit returns a confirm turn |
| CONF-04 closed choice, no bare yes | SATISFIED after CR-02 and WR-06 | independent runs above |
| CONF-05 missing duration asked, "ongoing" allowed | SATISFIED | Hindi run showed `चलता रहेगा` option |
| CONF-06 type or tap | SATISFIED | choice and text answers, typed edit form |
| CONF-07 duplicate-ingredient caution only | SATISFIED | exact spoken lines in run |
| CONF-08 summary then confirm | SATISFIED | summary view then `/confirm` |
| SCHED-01 patterns to IST times | SATISFIED | table tests, 4 zones |
| SCHED-02 per-meal grouping, 30 min before and after | SATISFIED | 07:30 before / 08:30 after breakfast |
| SCHED-03 SOS no reminder, explained once | SATISFIED | one line, not repeated on reopen (tested) |
| SCHED-04 end dates | SATISFIED | "from 28 Nov to 2 Dec"; ongoing has none (tested) |
| SCHED-05 unsupported never daily | SATISFIED | weekly run, CR-03 and WR-01 locks |
| SCHED-06 table incl. UTC clock | SATISFIED | test suite |
| VOICE-01 English and Hindi speech | SATISFIED (audio unheard, human item 6) | committed mp3 for fixed lines, browser voice fallback |
| VOICE-02 understands spoken replies, keyterms | PRESENT in code, mock only | human item 4 |
| VOICE-03 hold to talk, 15 s cap | PRESENT in code, headless only | human item 4 |
| SAFE-02 PII scrub before LLM | SATISFIED | registry wiring plus privacy tests (live model unverified) |
| DASH-02 upcoming doses | SATISFIED | `/api/schedule/upcoming` plus smoke |

**Bookkeeping, not a code gap:** `REQUIREMENTS.md` still shows 12 of these IDs as unchecked or Pending (RX-01, RX-02, RX-04, RX-05, CONF-02, CONF-05, CONF-07, SCHED-02, SCHED-03, VOICE-02, VOICE-03, DASH-02) although the code exists. The orchestrator should tick them, ideally keeping VOICE-02, VOICE-03, RX-01 and RX-02 noted as "live untested". CONF-03 and CONF-04 were already ticked, and are now actually met.

### Prohibitions (must_haves.prohibitions)

14 prohibitions across the plans, 13 are `verification: test` and one is `review` (no live Sarvam call from an executor). The 13 test-tier items each have a wired passing test in the 1527. The `review` item is judgment-tier: no evidence of a live call was found (no key in the environment, executors used mocks), and the fixer's report says none were made. This is a non-authoritative judgment, flagged for the developer: `unverified-prohibition — human review recommended` (low risk).

### Anti-Patterns Found

None blocking. `grep` for TODO/FIXME/XXX/TBD over `app`, `tests`, `scripts` and `data/*.json` found no markers. No debt marker gate failure.

| Item | Severity | Impact |
|------|----------|--------|
| IN-02: hand-written fixture confidences render as high/medium/low | Warning | Labelled by the provenance banner and per-entry label; per-field words are not marked "sample value" (human item 9) |
| IN-03: TTS cache keeps audio of a spoken, unmatched OCR brand in live mode | Info | Not SAFE-02 (TTS is not an LLM); persists after photo deletion; left unfixed by instruction |
| "5 days" at "What should I change?" opens Food | Info | Fails safe; see human item 10 |

### Deferred Items

None. Everything not yet verified is a live-key or human task, not later-phase work (Phase 3 owns calls, Ask Nadi, warning words, escalation).

### Human Verification Required

See the `human_verification` list in the frontmatter (10 items). Summary: browser click-through at laptop and 375 px; make the 3 sample photos; live Document AI shape and upload; real mic and Saaras; live sarvam-105b with scrubbed text; Hindi audio listening verdict; native-speaker read of Hindi and negation vocabulary; the 6 unverified drug compositions; whether hand-written confidences should be marked; the "5 days" ordinal oddity.

### Gaps Summary

No code gap blocks the phase goal. The core value (photo or sample, read-back, voice or tap confirmation and correction, then a correct, confirmed, IST-timed schedule with the photo deleted and doses on the dashboard) works end to end in demo mode, which is what judges will run, and is covered by 1527 passing tests plus a passing Compose smoke. What is not proven is everything that needs a person or a live key: real photos and real Document AI output, real microphone and Saaras, sarvam-105b, listening to Bulbul, and device layout. These are routed to human verification, not marked failed, because they are outside what can be observed in the codebase and the plans deliberately made them developer checkpoints.

---

_Verified: 2026-11-28_
_Verifier: Claude (gsd-verifier)_
