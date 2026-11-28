---
phase: 02-setup-flow
plan: 08
subsystem: rx-typed-answers
tags: [tracer, utterance-parser, lexicon, hindi, hinglish, devanagari, eval-set, negation-first, fuzzy-spelling]
status: complete

requires:
  - phase: 02-setup-flow
    provides: reducer, pending edits and validate_edit (02-04, 02-06), confirmation API and screen (02-05), typed edit form (02-06)
provides:
  - app/rx/utterance.py: normalise, numbers, Parsed, ParseCtx, parse(text, ctx), deterministic and pure
  - data/lexicon.json and ReferenceData.lexicon (validated at startup); intents remove, keep, ongoing, change added to both languages
  - data/eval/setup_utterances.json (n=181) and tests/test_utterance_eval.py, reused by Phase 4 EVAL-02
  - app/api/rx.py: answer type "text" and public understand_and_apply(request, rx_id, text, source, expected_version)
  - app/rx/machine.py: a parsed answer is accepted as an intent value; parse_ctx(session, ctx)
  - confirm.js: "Type your answer" box and Send button
affects: [02-09 voice (calls understand_and_apply with source "voice"), 02-10 LLM fallback (runs between the load and the save in understand_and_apply, before not_caught), Phase 4 EVAL-02 and the deck (the eval numbers below)]

actuals:
  tokens: 40000
  tasks: 3
  commits: 3
plan_head_before: 07e7d8792128fa5d515519c7c3c77501d91595c0
plan_head_after: 245d194e12bf5ddbfe60136451faee7718c41b17

tech-stack:
  added: []
  patterns:
    - "Negation first: a pure yes needs a yes word and no negation; 'theek nahi hai', 'ji nahi', 'not 650' are a no, never a yes or a set"
    - "Adjacency decides which number a negation rejects (English before it, Hindi after it, one unit or gap word allowed); only then the current value, then ambiguous re-asks the closed choice"
    - "Multi-word phrases claim tokens before numbers, numbers before single words, then a long romanised spelling can match one listed word at fuzz.ratio >= 88 (never yes, no, remove or keep; a tie or a close second with another meaning is never guessed)"
    - "A typed correction is a pending edit through validate_edit, read back with Correct, Change, Undo; a change that is invalid or names nothing says 'Sorry, I didn't catch that' and changes nothing"

key-files:
  created:
    - app/rx/utterance.py
    - data/lexicon.json
    - data/eval/setup_utterances.json
    - tests/test_utterance.py
    - tests/test_utterance_eval.py
  modified:
    - app/refdata/loader.py
    - app/rx/machine.py
    - app/api/rx.py
    - app/web/js/confirm.js
    - data/intents_en.json
    - data/intents_hi.json
    - tests/test_refdata.py

key-decisions:
  - "ParseCtx carries `current` (a dict of the medicine's current values) instead of a `medicine` object, so the parser stays pure and the eval file can state its own context"
  - "Parsed has one extra intent, `change` ('badlo' at a read-back starts the Change flow), beyond the plan's list"
  - "One change per answer: more than one change in one answer ('500 mg after food') is unclear, never half applied"
  - "A bare number below 10 with no unit at a read-back is unclear (dose or duration cannot be told); 10 or more is a strength; either way the reducer validates it with validate_edit"
  - "An English 'no' or 'not' directly before a number rejects it ('no 500' is a no), as the plan specifies; this is the conservative direction"
  - "A time-of-day word ('also', 'only', 'remove', 'band') belongs to the nearest time of day, so 'morning wali band karo, sirf night' removes the morning and keeps the night"

requirements-completed: [CONF-06]

duration: 75min
completed: 2026-11-28
---

# Phase 2 Plan 08: Typed answers, lexicon and eval set Summary

**The caregiver can type an answer in English, Hindi or Hinglish, in Devanagari or romanised script, and a deterministic negation-first parser turns it into a confirm, a closed-choice pick or a correction that is read back and needs an explicit yes; a 181-utterance labelled eval set keeps it honest.**

## Eval line (what Phase 4 should quote)

`bash scripts/test.sh tests/test_utterance_eval.py -s` prints:

```
n=181 en=71 hi=110 safety=18
accuracy overall=1.000 en=1.000 hi=1.000 safety=1.000
```

Read this honestly:

- The parser and the labels were written by the same author (Claude) in the same sitting, and the Hindi is **not native-reviewed**. 100% here is a regression guard, not a measurement of how well real caregivers will be understood. Do not quote it as accuracy on real speech.
- Floors asserted: n >= 70, overall >= 0.90, en >= 0.90, hi >= 0.85, safety 100%.
- The first time the set was run (n=121, core only) it scored 0.992 (1 miss: "the first one" at a closed choice, because "one" was read as a strength, fixed in the parser). At the Task 2 commit the set had n=150 and scored overall 0.947, en 0.957, hi 0.938, safety 1.000: the 8 misses were the "natural" and Hindi-breadth phrasings that Task 3 then added support for ("a week", "tonight also", "one and a half tablets" which wrongly came out as 0.5, "khali pet", "band karo", "saadhe chhe sau" which came out as 600, "pachas din"). After Task 3 (n=181) all pass.
- One entry I wrote ("pachas" expected unclear) was ill-posed (it is a spelling variant of 50, and a bare 50 at a read-back is a strength); I removed it before committing rather than relabel it. No other label was changed to fit the parser.
- 47 of the 110 Hindi or Hinglish entries are in Devanagari (43%, the plan asked for about half); the test asserts at least 40%.
- The eval's LLM-fallback half is live-only and is **not run**: plan 02-10 adds it, and it must be reported as not run in demo mode, never as a number.
- Group counts: closed 38, breadth 31, yes_no 22, safety 18, duration 16, natural 16, slots 11, correction 9, food 6, repeat 4, remove 4, unclear 4, dose 2.

## Accomplishments

- **Tracer (Task 1):** on the reopened Dolo 650 card, typing "500, not 650" gives a read-back "Dolo 500, one tablet, in the morning and at night, after food, for 5 days. Is that correct?" with Correct, Change and Undo change; typing "haan" confirms it and moves on; "asdf qwerty" says the not_caught line and keeps the same question; "theek nahi hai", "not 650" and "नहीं" ask what to change and never confirm. The normaliser keeps every Devanagari vowel sign (the Unicode category L, M, N filter, never a `\w` regex; "नहीं" stays "नहीं", "हाँ" equals "हां", "१२" becomes "12").
- **Core set (Task 2):** D-14 yes and no words in both scripts, number words 1-99 (romanised and Devanagari) plus English 0-90 and "sau" composition ("paanch sau" 500, "chhe sau pachaas" 650, "पाँच सौ" 500), times of day (add, set, remove), food, durations (days, weeks x7, months x30), ongoing, dose counts, remove only at a read-back and the unsupported turn, repeat, change, and closed-choice answers by tap id, label, number, number word, ordinal or meaning. A bare yes at a closed choice only re-asks; anything outside the options chooses nothing.
- **Breadth (Task 3, ran, not cut):** long romanised spellings match one listed word at fuzz.ratio >= 88 ("pachas", "chalis", "pandra"), saadhe, aadha, aadhi, dedh, dhai, "one and a half", Hindi ordinals (pehla, doosra, teesra), khali pet, hamesha, "sone se pehle", "a week", "morning wali band karo, sirf night". Spelling safety test: dropping or doubling one letter of every romanised number word of 6+ letters (1,051 variants) gave 1,001 right, 50 unknown and 0 wrong; adding vowel and consonant swaps (1,447 variants) gave 1,131 right, 314 unknown and 2 wrong (two spellings of 85, "pachaasy" and "pachaase", land on 50; both would be read back and need a yes, and the test pins this).
- **Plumbing:** `ReferenceData.lexicon` is loaded and validated at startup (a missing file or key raises ReferenceDataError naming lexicon.json); `understand_and_apply` loads the session and closes the connection, parses, applies, saves with the version check and responds; answer text is capped at 200 characters (Pydantic) and a blank or stale answer is 422 or 409.
- **Real-browser check (headless Chrome through CDP against a no-key compose project, since torn down):** the "Type your answer" box and Send appear under the buttons; "haan" at the strength choice gave "Please choose one: 500 or 650." with the buttons kept; "asdf qwerty" gave "Sorry, I didn't catch that. Please tap or type your answer."; the Devanagari "पाँच सौ" chose 500 and Nadi read "Dolo 500 ... Is that correct?"; "650 nahi 500" at the read-back kept 500 as a pending edit with Undo change; "haan" confirmed and moved to Pan 40. No console errors. No audio was heard (headless).

## Task Commits

1. **Task 1 (tracer):** `6dd267c` feat: tracer, the caregiver types "500, not 650", Nadi reads Dolo 500 back and "haan" confirms it
2. **Task 2:** `341e2dd` feat: the D-14 Hindi and Hinglish core in both scripts, every correction op and a labelled eval set with a perfect safety group
3. **Task 3:** `245d194` feat: Hindi breadth beyond the core, spelling variants, saadhe, halves, Hindi ordinals and Hinglish forms

Tracer feedback gate: no `gate="blocking-human"`; the automated verify (tests, JS syntax check, full suite) was re-run end to end after Task 1 and passed before Tasks 2 and 3 expanded.

## Verification (real counts)

- `bash scripts/test.sh` full run in the image: **1152 passed, 4 skipped** (959 passed, 4 skipped after 02-07; +193 new: 173 in test_utterance, 3 in test_utterance_eval, 17 in test_refdata). The 4 skips are unchanged.
- `bash scripts/smoke.sh`: SMOKE OK.
- `node --experimental-vm-modules scripts/check_js.mjs app/web/js/*.js`: exit 0. `cat app/web/js/*.js | grep -c innerHTML`: 0.
- Acceptance greps: `test -f data/lexicon.json` ok, `lexicon` in loader.py, `def parse` and `unicodedata` in utterance.py, `def understand_and_apply` in rx.py exactly once, eval set n=181 (>= 70) with 18 safety entries (>= 10), `पाँच|पांच` in the lexicon 2 lines, `"remove"` in intents_hi.json 1 line, "not native-reviewed" in the lexicon `_meta`, `saadhe` in the lexicon, `fuzz.ratio` in utterance.py.
- No packages added (rapidfuzz was already a Phase 1 pin). No live Sarvam call was made; every test and the smoke ran with SARVAM_API_KEY empty.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] "the first one" at a closed choice read "one" as a strength**
- **Found during:** Task 2 (first eval run)
- **Issue:** a number that is not one of the options returned unclear straight away, so an ordinal that contains a number word could not choose
- **Fix:** a number outside the options chooses nothing at that step and the label, keyword and ordinal steps still run; "800" at the strength choice is still unclear
- **Commit:** 341e2dd

**2. [Rule 1 - Bug] A word like "only" or "band" could be given to the wrong time of day**
- **Found during:** Task 3 ("morning wali band karo, sirf night" came out unclear, and a first attempt produced the wrong slots)
- **Fix:** each "only", "also", "remove" or "band" word belongs to the nearest time of day within three tokens (a verb that ends the phrase takes the one before it), instead of every time of day near it
- **Commit:** 245d194

**3. [Rule 1 - Bug] "do not remove it" read English "do" as the Hindi number 2**
- **Found during:** Task 2 (writing the safety entries)
- **Fix:** multi-word phrases claim their tokens before numbers do ("hata do" is remove, not 2), and a stray small number next to a negation falls through to the negation-first rule, so "do not remove it" is a no
- **Commit:** 341e2dd

### Plan interpretation

**4. `ParseCtx.current` instead of `ParseCtx.medicine`** (see key-decisions). The plan's signature `ParseCtx(awaiting, medicine, options, lexicon, intents)` becomes `ParseCtx(awaiting, lexicon, intents, field, reason, options, current)`; `reason` is needed to tell the unsupported question from a normal read-back.

**5. Extra lexicon keys.** Beyond the required keys, lexicon.json has optional `negation_before`, `negation_after`, `gap`, `units`, `connectors`, `stop` and `saadhe` word lists (validated when present). `forms` is an object (tablet and capsule) rather than a flat list, so a typed form can name the right one.

**6. Eval set is larger than "about 35 + 35".** 181 entries (71 en, 110 hi) instead of about 70, because Task 3 added one entry per new form and a "natural" group written without looking at the parser.

**7. Hindi lines.** No new lines were added to data/phrases_hi.json; the Hindi of this plan is vocabulary only (lexicon.json and intents_hi.json), all author-written and not native-reviewed.

## Known limitations

- An English "no" or "not" directly before a number rejects it, so "no, 500" (comma stripped) is a no, not a set to 500; the caregiver is asked what to change. This follows the plan and fails safe. The Hindi "nahi 500" is a set.
- A lone time of day at a read-back ("morning") is not guessed (add it or make it the only time?); "also" or "only" decides it.
- A typed strength that is not in the matched family ("800 mg") says "Sorry, I didn't catch that" instead of the validation message the edit form shows; nothing changes either way.
- Two spellings of 85 ("pachaasy", "pachaase") are matched to 50; both are read back and need an explicit yes.
- The eval measures the parser against the author's own idea of what people say. It is not evidence about real speech or about native Hindi usage; native review of lexicon.json and intents_hi.json is still pending for the whole project.
- The "Type your answer" box has no CSS of its own (app.css is outside this plan's files); it reuses the row, hint and btn classes.

## Known Stubs

None.

## Requirements

- **CONF-06** (type or tap any answer instead of speaking): complete. Tap buttons (02-05), the typed edit form (02-06) and now the free-text answer box with the parser all work, checked through the API tests and in a real browser.
- **CONF-02** (confirm or correct by voice): left pending. The typed half is done ("correct / haan / theek hai", "500, not 650", "afternoon also", "5 days" in words), and the same `understand_and_apply` path is what 02-09 calls with source "voice", but nothing is spoken yet.
- **CONF-03** was already complete (02-06); this plan keeps it true for typed corrections (read back, explicit yes).

## Self-Check: PASSED

- Files exist: app/rx/utterance.py, data/lexicon.json, data/eval/setup_utterances.json, tests/test_utterance.py, tests/test_utterance_eval.py.
- Commits exist on main: 6dd267c, 341e2dd, 245d194.
