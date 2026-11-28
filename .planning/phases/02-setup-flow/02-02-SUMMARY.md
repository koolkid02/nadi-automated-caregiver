---
phase: 02-setup-flow
plan: 02
subsystem: rx
tags: [brand-matcher, closed-world, drugs-csv, ingredients, doubt-policy, rapidfuzz, tdd]
status: complete

requires:
  - phase: 01-foundation
    provides: app/refdata/loader.py (Drug, SoundAlikePair, ReferenceData), app/samples.py HIGH_AT, rapidfuzz and jellyfish pins
provides:
  - app/rx/matcher.py: normalise_brand, Match, BrandMatcher(ref).match / family / label / strengths / strength_label / resolve / partners, EXACT_MARGIN, NEAR_AT, PHONETIC_AT
  - app/rx/ingredients.py: ingredient_names, ALLOWED_INGREDIENTS (43 canonical names), SharedIngredient, shared_ingredients
  - app/rx/doubt.py: Option, Doubt, doubts_for, pattern_neighbours, CONFIDENCE_AT, PATTERN_CHOICES, DOSE_CHOICES, FOOD_CHOICES, FORM_CHOICES, NONE_OF_THESE
  - data/drugs.csv grown from 10 to 56 rows (one row per commonly sold strength) and data/sound_alike.csv from 2 to 8 pairs
affects: [02-04 finalise and read-back, 02-06 duplicate caution, 02-08 utterance parser, 02-13 developer data spot-check, 04 EVAL-03 negative set]

actuals:
  tokens: 14000
  tasks: 3
  commits: 6
plan_head_before: e7e5f6183f2317f1ff0082e8cac6fe73fe245cce
plan_head_after: 0c7adfde63921e16109287eff118c44d2aacb71c

tech-stack:
  added: []
  patterns:
    - "Plain fuzz.ratio on normalised base names only; WRatio, partial_ratio and token_set_ratio are never used (they score a subset name near 100)"
    - "Phonetics (jellyfish.metaphone) generate near candidates; equality never promotes above near"
    - "Rows sharing a base name form a family; one-row families label as the full brand, multi-row families drop the number"
    - "Ingredient allow-list is typed by hand and pinned equal to what drugs.csv produces, so a typo cannot hide a duplicate"
    - "doubts_for takes plain values and never imports app.schedule; a confidence of None is never doubt by itself"

key-files:
  created:
    - app/rx/__init__.py
    - app/rx/matcher.py
    - app/rx/ingredients.py
    - app/rx/doubt.py
    - tests/test_matcher.py
    - tests/test_doubt.py
  modified:
    - data/drugs.csv
    - data/sound_alike.csv
    - tests/test_data_stubs.py
    - tests/test_refdata.py

key-decisions:
  - "Near candidates are drawn from the keys that are eligible (ratio >= 80, or metaphone-equal with ratio >= 70), within 10 points of the best eligible, at most 3; a weak non-eligible runner-up is never suggested"
  - "A near or unmatched match carries family None and no rows, so a caller cannot mistake it for a resolved brand; only an exact match sets family, rows, strengths and drug"
  - "Near brand still reports the independent doubts (form, pattern, dose, food) but skips strength, which needs a family; unmatched returns the single brand doubt and nothing else"
  - "A pattern doubt whose code has fewer than two neighbours (0-1-0, SOS) falls back to every PATTERN_CHOICES with the code first, so no non-brand doubt is ever a single option"
  - "Written strength is checked against every number in the matched row's brand and strength columns, so Augmentin 625 Duo accepts 625 and 500 mg + 125 mg but asks about 375"
  - "metoprolol (not metoprolol succinate) and levothyroxine are the canonical names so salt variants of one ingredient still count as a duplicate"

patterns-established:
  - "Option ids are field:value (strength:650, brand:pan d, food:AC, pattern:1-0-1, dose:0.5, strength:other:375); every brand closed choice ends with brand:__none__"

requirements-completed: []

duration: 25min
completed: 2026-11-28
---

# Phase 2 Plan 02: Closed-World Matcher and Doubt Policy Summary

**Nadi never guesses a medicine name: plain-ratio brand matching over a 56-row drugs.csv, canonical-name ingredient sharing, and one pure doubt policy that decides which fields must be asked as a closed choice no bare yes can satisfy.**

## Performance

- **Duration:** about 25 min
- **Tasks:** 3 (tracer, data, doubt policy), 6 commits (a RED test commit and a GREEN commit per cycle)
- **Files:** 4 new modules or packages, 2 data files grown, 4 test files

## Accomplishments

- `BrandMatcher.match("Tab. Dolo650")` resolves Dolo 650 with paracetamol; `"Tab Dolo"` is exact but leaves the strength open (500 or 650); `"Pan 40"` is exact but carries Pan-D as a sound-alike; `"xyz"` is none with no suggestion.
- Subset and sound-alike variants never auto-accept: `Zerodol-P` is near because `Zerodol SP` sits inside the margin, `Glucomet 500` is near with Glycomet, `Dulo 650` and `Telmi 40` are near, and every one of the 15 non-list brands and 6 generic names lands below every cut-off.
- `ingredient_names` splits fixed-dose combinations on `+`, drops parenthesised parts (Shelcal, Ascoril per 5 ml) and keeps the text before the first digit; `shared_ingredients` finds two different medicines on one canonical name.
- `doubts_for` produces the ordered closed choices (brand, strength, form, pattern, dose_count, food) with option ids and labels that can never be a bare yes.

## Task Commits

1. **Task 1: Tracer, Dolo650 matches Dolo 650 and shows paracetamol**
   - RED `63affcd` (stubs raise NotImplementedError; the target tests fail on behaviour)
   - GREEN `2b35eaf`
2. **Task 2: Closed world data, allow-list, negative set**
   - RED `8334ac2` (the 7 ingredient tests fail; the matcher negative-set tests already passed against the new data)
   - GREEN `0d256c6`
3. **Task 3: Doubt policy**
   - RED `40fa394` (40 of 42 fail on the stub)
   - GREEN `0c7adfd`

The plan is `type: execute`, not `type: tdd`, so no plan-level TDD gate record or `check tdd-red-evidence` classifier run was required; each RED was checked by reading the failing output (assertion or NotImplementedError on the target behaviour, not a collection error).

## Matcher measurements on the final drugs.csv (A13, A16)

Re-run once drugs.csv was final. Negative set, all `none` with no candidates (best ratio / margin): Zyrtec 36.4, Lipitor 53.3, Tylenol 50.0, Glucophage 66.7, Norvasc 61.5, Crestor 46.2, Synthroid 58.8, Panadol 66.7, Brufen 31.6, Voveran 46.2, Disprin 66.7, Sinarest 46.2, Liv 52 44.4, Volini 42.9, Xyz 33.3; generics telmisartan 62.5, metformin 58.8, amlodipine 62.5, paracetamol 47.1, atorvastatin 66.7, pantoprazole 55.6. Highest is 66.7, below the 80 cut-off and the 70 phonetic floor, so no threshold was changed. Near by design: Dulo 650 (dolo, 75, metaphone equal), Telmi 40 (telma, 80), Augmentin 625 without "Duo" (augmentin duo, 81.8). Research table said `Zerodol` is near and `Dulo` is none; the final list and the metaphone rule make Zerodol exact (margin 12.5 over `zerodol p`, still confirmed through its sound-alike partners) and Dulo near. Neither is ever auto-accepted.

## Files Created/Modified

- `app/rx/matcher.py` - normaliser, families, tiers, sound-alike partners
- `app/rx/ingredients.py` - canonical ingredient names, hand-typed allow-list, shared ingredients
- `app/rx/doubt.py` - the pure doubt policy and its closed-choice constants
- `data/drugs.csv` - 56 rows, every source "pack labelling as commonly sold in India (team-entered; not clinically reviewed)", verified_by empty; Shelcal 500 ingredients rewritten to the canonical form
- `data/sound_alike.csv` - 8 pairs (the two Phase 1 pairs plus Zerodol / Zerodol P, Zerodol / Zerodol SP, Zerodol P / Zerodol SP, Telma 40 / Telma H, Ecosprin 75 / Ecosprin AV 75, Amaryl 1 / Amlong 5)
- `tests/test_matcher.py` (new, 97 cases incl. parametrised negatives), `tests/test_doubt.py` (new, 42), `tests/test_data_stubs.py` and `tests/test_refdata.py` (size pins relaxed, honesty tests added)

## Decisions Made

See `key-decisions` above. Option ids and the near-vs-exact tier behaviour are what plans 02-04 (read-back wiring) and 02-06 (duplicate caution speech) consume.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 3 - Blocking] Stub modules for a valid RED**
- **Found during:** Tasks 1, 2, 3
- **Issue:** Tests importing a not-yet-existing symbol would fail at collection (INVALID_RED, not a behaviour failure)
- **Fix:** Committed the RED step with minimal stubs that raise NotImplementedError so the target tests fail on the planned behaviour
- **Files modified:** app/rx/matcher.py, app/rx/ingredients.py, app/rx/doubt.py (all replaced in GREEN)
- **Commits:** 63affcd, 8334ac2, 40fa394

**2. [Rule 2 - Missing critical] Pattern doubt never a single option**
- **Found during:** Task 3
- **Issue:** `pattern_neighbours` returns only the code for `0-1-0` and `SOS`, which would make a one-option "closed choice" that a bare confirm could satisfy; the plan also requires every non-brand doubt to have at least two options
- **Fix:** `doubts_for` falls back to every PATTERN_CHOICES (code first) when fewer than two neighbours exist; `pattern_neighbours` itself keeps the plan's behaviour
- **Files modified:** app/rx/doubt.py, tests/test_doubt.py
- **Commit:** 0c7adfd

**3. [Plan interpretation] Added a third Zerodol pair**
- The plan listed Zerodol / Zerodol P and Zerodol P / Zerodol SP; Zerodol / Zerodol SP is the third family pair the list creates, so it was added (8 pairs, plan minimum 7).

None of the plan's acceptance numbers were relaxed.

## Honesty and data notes (for 02-13's developer spot-check)

- All 56 compositions are from team knowledge, not clinically reviewed, and say so in `source`. Strengths worth the developer's eye first: Telma H (telmisartan 40 mg + hydrochlorothiazide 12.5 mg), Ecosprin AV 75 (aspirin 75 mg + atorvastatin 10 mg, listed as capsule), Zerodol SP (serratiopeptidase 15 mg), Meftal Spas (mefenamic acid 250 mg + dicyclomine 10 mg), Cyclopam (dicyclomine 20 mg + paracetamol 500 mg), Ascoril LS (ambroxol 30 mg + levosalbutamol 1 mg + guaifenesin 50 mg per 5 ml, syrup), Montair LC (montelukast 10 mg + levocetirizine 5 mg), Met XL 25 (canonical name metoprolol).
- Multi-vitamin brands whose composition varies by pack version were left out, as planned.
- `tests/test_data_stubs.py` now fails if any file under `data/` or `app/web/` says "clinically reviewed" other than in "not clinically reviewed".

## Issues Encountered

None blocking.

## Known Stubs

None. (The stub modules used for RED were fully replaced.)

## Threat Flags

None. No new network endpoint, auth path or file access; the module is pure and reads only the existing data directory.

## Requirements

RX-04, CONF-04 and CONF-07 are deliberately left Pending in REQUIREMENTS.md. This plan delivers the matcher, the detection function and the policy function, but none of them is satisfied end to end yet: RX-04 needs the generic ingredients shown on the read-back (plan 02-04), CONF-04 needs the reducer to ask the closed choice and reject a bare yes (plan 02-04), and CONF-07 needs the spoken duplicate caution (plan 02-06).

## Next Phase Readiness

- Plan 02-04 can call `BrandMatcher.match` and `doubts_for` directly; plan 02-06 can call `shared_ingredients` over the confirmed medicines.
- Phase 4 EVAL-03 can reuse the negative set in `tests/test_matcher.py` (`NOT_ON_THE_LIST`, `GENERIC_NAMES`).
- Cut-offs (80, 100 plus margin 8, confidence 0.8) are still assumption A13; tune on the first recorded fixtures.

## Verification

Full suite in the image, run after the last code commit: **782 passed, 6 skipped** (up from 638 passed, 6 skipped after 02-01).

## Self-Check: PASSED

All created files exist; all six task commits are ancestors of HEAD; full suite 782 passed, 6 skipped.
