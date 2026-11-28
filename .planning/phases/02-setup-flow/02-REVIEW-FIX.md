---
phase: 02-setup-flow
fixed_at: 2026-11-28T00:00:00Z
review_path: .planning/phases/02-setup-flow/02-REVIEW.md
iteration: 1
findings_in_scope: 11
fixed: 11
skipped: 0
status: all_fixed
---

# Phase 2: Code Review Fix Report

**Fixed at:** 2026-11-28
**Source review:** .planning/phases/02-setup-flow/02-REVIEW.md
**Iteration:** 1

**Summary:**
- Findings in scope: 11 (CR-01..CR-03, WR-01..WR-06, IN-01, IN-04). IN-02 and IN-03 were left untouched as instructed.
- Fixed: 11
- Skipped: 0

Every fix is one commit on `main`, each ending with the single `Claude-Session:` line and no co-author trailer.
Fixes that change a rule or a condition are marked "requires human verification" because the syntax and test checks
only prove the rule as written, not that the rule is the right one.

## Verification

Run in the project's own image with `SARVAM_API_KEY` empty, from the main checkout (no worktree: the commits had to land
on `main` and the Compose smokes build from the project directory). No `.env` was read, no live Sarvam call was made.

| Gate | Before | After |
|---|---|---|
| `bash scripts/test.sh` | 1400 passed, 3 skipped | **1526 passed, 4 skipped** |
| `bash scripts/smoke.sh` | OK | **SMOKE OK** |
| `bash scripts/fresh_clone_smoke.sh` | OK | **FRESH CLONE OK** |

The skips: 3 are the sample-photo checks that were already skipped ("photos not added yet"). The new 4th is
`tests/test_demo_assets.py::test_every_demo_line_has_a_committed_mp3_once_pregenerated`: 10 demo lines (5 en, 5 hi, all
in the messy sample) have no committed Bulbul mp3 any more, because CR-02 changed what Nadi asks and says for that
sample. They are listed under CR-02. The app falls back to the browser voice for them; re-running `scripts/pregen_audio.py`
with a key regenerates them (not done here: no live calls).

## Eval line (CR-01), `bash scripts/test.sh tests/test_utterance_eval.py -s`

Before: `n=181 en=71 hi=110 safety=18`, accuracy 1.000 everywhere (no contraction in the set, so it could not show the bug).

After adding 50 safety entries (u182..u231):

```
n=231 en=105 hi=126 safety=68
accuracy overall=1.000 en=1.000 hi=1.000 safety=1.000
```

Per group: yes_no 22/22, closed 38/38, correction 9/9, slots 11/11, food 6/6, duration 16/16, dose 2/2, repeat 4/4,
remove 4/4, unclear 4/4, natural 16/16, breadth 31/31, safety 68/68.

Honesty: the 50 labels were written before the parser was touched (the "contraction" and "do not remove" cases expect
`no`; none expects `yes` or `remove`). Run against the old parser they scored overall 0.870, en 0.724, hi 0.992, safety
0.559 (30 misses, every one a negation parsed as `yes`, `remove` or a `remove` choice). No label was changed afterwards.
The 50 are 19 English contractions at a read-back, 7 "don't remove" forms at a read-back, 4 at the brand choice, 2 at
the unsupported choice, 2 at a strength choice, 8 Hinglish and 5 Devanagari negations beside a yes word, 2 "mat hatao" (read-back and brand choice) and 1 "haan nahi" at a strength choice.

## Fixed Issues

### CR-01: English negated contractions are parsed as "yes" and "remove"

**Files modified:** `app/rx/utterance.py`, `data/lexicon.json`, `data/eval/setup_utterances.json`, `tests/test_utterance.py`, `tests/test_machine.py`
**Commit:** 79b7bce
**Status:** fixed: requires human verification
**Applied fix:** `normalise` now unifies curly and other apostrophes, spells out `can't`/`cannot`, `won't`, `shan't`, `ain't`
and every `n't` as `not` before the punctuation filter, so "isn't", "doesn't", "don't", "wasn't", "aren't" and the rest
tokenise to a negation. The apostrophe-less spellings (`isnt`, `dont`, `cant`, `wont`, `aint`, `never`, ...) are in the
lexicon `negation` and `negation_before` lists. Beyond the review's fix: a negation anywhere in the sentence next to a
`remove` or `keep` choice (`_keyword_choice`, and the remove/keep labels in `_label_choice`) is a `no`, so "i don't want to
remove it" and the Hindi "mat hatao" (a negation after, which the old adjacency rule missed) never pick Remove; and a
negation with a remove or stop word over a time of day ("don't remove the morning", "subah wali band mat karo") is a `no`
rather than a slot removal. The 50 eval entries and reducer tests (a denial never confirms, "don't remove" never removes)
are added. A second look at the English negation vocabulary by a native speaker is still worthwhile.

### CR-02: low-confidence duration, exact-match brand, single-strength strength and positional dose were never asked

**Files modified:** `app/rx/doubt.py`, `app/rx/extraction.py`, `app/rx/machine.py`, `app/rx/readback.py`, `tests/test_doubt.py`, `tests/test_machine.py`
**Commit:** a7266fd
**Status:** fixed: requires human verification
**Applied fix:** every extracted field below `CONFIDENCE_AT` (0.8, the card colour threshold) now becomes a closed choice that
a bare yes cannot pass:
- **Duration** (`extraction.duration_doubt`): below the threshold it is asked like a missing duration (the sentence omits it, then
  `ask_duration`), with the read value as the first option followed by 5, 7, 10, 14, 30 days and Ongoing. The standard lengths
  plus Change at the read-back stand in for "other"; there is no separate "other" button. The value is never spoken as fact.
  The card marks it as a field to check, the language switch rebuilds the same options, and the demo walk's "first option" rule
  still means the value as read.
- **Exact-match brand** (`low_confidence`): offers the family and its sound-alike partners plus None of these.
- **Single-strength family** (`low_confidence`): asks the one row strength as a closed choice (a one-option question: tap or say
  the number; a bare yes does not pass).
- **Positional dose**: a positional pattern carries its own dose, so its confidence is the pattern field's, which was already
  asked. A separately read dose that is barely legible and disagrees with the pattern's per-slot counts now asks the timing again.
- A written "none" food below the threshold is asked; an unwritten food stays unasked.
- Form is unchanged on purpose: for an exact match drugs.csv corroborates the form, a mismatch below the threshold is already asked,
  and CR-03 now decides schedulability from the listed form.

Fixture effect: printed and neat doubts are unchanged. The messy sample now asks the Augmentin and Pan-D durations and the
Augmentin strength (single-strength, 0.76) in addition to what it asked before. Those are the 10 demo lines without committed audio:
`Augmentin Duo, after food, for 5 days.`, `Which strength: 625?`, `Augmentin 625 Duo, one tablet, in the morning, at noon and at night,
after food.`, `Which strength: 40?`, `Pan-D, one capsule, in the morning, before food.` and their Hindi forms.

### CR-03: a syrup or injection in drugs.csv was scheduled when the photo said tablet

**Files modified:** `app/rx/extraction.py`, `tests/test_machine.py`
**Commit:** 5055d38
**Status:** fixed: requires human verification
**Applied fix:** `refresh` now also checks the matched drugs.csv row's own form (`listed_form_reason`). A resolved row speaks for
itself; if the strength left several rows with different forms, a written form that is one of them picks among them, otherwise every
listed form counts. A listed form that is not tablet or capsule is never scheduled (a syrup, an injection, or a form Nadi does not
know). A listed form outranks a pattern reason, insulin outranks both, and a written syrup for a listed tablet stays unsupported.
Tests: Ascoril LS and Lantus written as "tablet" are unsupported, kept without reminders saves empty slots and no dates, Dolo 650
stays schedulable. I did not add the review's separate form doubt for a written/listed mismatch: the medicine is simply not
scheduled, which is the safe outcome.

### WR-01: the typed Edit could turn a will-not-schedule medicine into a daily one

**Files modified:** `app/rx/machine.py`, `app/web/js/confirm.js`, `tests/test_machine.py`, `tests/test_rx_edit.py`
**Commit:** 3a860b8
**Status:** fixed: requires human verification
**Applied fix:** `is_locked(med)` is true for any unsupported reason except `pattern_unreadable`. `edit_medicine` refuses every edit of a locked
medicine (422 "Nadi will not schedule this medicine, so it can only be kept without reminders or removed"), the view carries
`locked`, and `confirm.js` hides Edit on those cards (Remove stays). The only ways out are Keep without reminders, Remove, or Undo
of the edit that made it unsupported. An unreadable pattern stays editable through the known-pattern choices, still read back.
Tests cover weekly to OD, syrup to tablet, brand edits, Undo, and the unreadable-pattern exception. Together with CR-03 the lock also
holds against a form edit because the listed form is checked again after the edit.

### WR-02: "Remove" by words deleted a medicine at once

**Files modified:** `app/rx/model.py`, `app/rx/machine.py`, `app/rx/readback.py`, `data/phrases_en.json`, `data/phrases_hi.json`, `tests/test_machine.py`, `tests/test_utterance.py`
**Commit:** a9c0fff
**Status:** fixed: requires human verification
**Applied fix:** a typed or spoken remove at a read-back now sets a `remove_confirm` question: "Remove Dolo 650? Say yes to remove it,
or no to keep it." (Hindi added, with a slot so it is not a fixed phrase needing audio). Only an explicit yes, the Remove tap, or the
word "remove" again removes it; no, "keep it", the Keep tap, "don't remove" or "mat hatao" drop the request and read the medicine back
from the start; anything unclear says "not caught" and keeps waiting. The request survives a reload and a language switch, is dropped if
another card is reopened, saves nothing while pending, and the LLM fallback is never asked at this question. The tap path's "Really
remove?" is unchanged. One existing test asserted the old immediate removal and was rewritten to the new behaviour.

### WR-03: the PII digit backstop was bypassed by `.` `,` `/` and 4-4-4 groups starting 0 or 1

**Files modified:** `app/privacy.py`, `app/config.py`, `tests/test_privacy.py`, `tests/test_capabilities.py`, `tests/test_llm_fallback.py`
**Commit:** f496de0
**Status:** fixed: requires human verification
**Applied fix:** separators between digit groups (space, `.` `,` `/` `-` `_` brackets, Unicode dashes) are removed for the check only, and
8 or more digits in a row then means refused (never sent). The mobile, Aadhaar-shaped and ABHA patterns also accept those separators, so
"98765.43210" and "+91 98765.43210" are replaced by `<MOBILE>` rather than only refused, and a stored phone number matches with any
separator. Deliberately not the review's total digit count: three numbers in a row such as "500 650 500" are refused too (fail closed), but
"1-0-1 for 30 days", "Dolo 650, 500 mg, 5 days" and "0.5 tablet 1.5 tablet" are not. One existing "ordinary correction" example
("take 1500 1000 2000 units", 12 digits in a row) is now refused and was changed to "take 1500 or 1000 units". Tests cover each
bypass (`.` `,` `/` `_` brackets, Unicode hyphen and en dash, 4-4-4 starting 0 and 1, ordinary numbers never refused, nothing reaches the inner LLM).
`config.py`: the LLM capability now reads "personal details removed from the text it receives", and vision reads "the photo itself is sent
as it is, not scrubbed".

### WR-04: forgotten photo copies were only swept at process start

**Files modified:** `app/main.py`, `app/rx/store.py`, `app/rx/vision_job.py`, `app/api/rx.py`, `tests/test_rx_store.py`, `tests/test_photo_lifecycle.py`, `tests/test_rx_upload.py`
**Commit:** 873a086
**Status:** fixed: requires human verification
**Applied fix:** `store.sweep` (stale prescriptions abandoned with their photo; orphan files deleted) is split out of `janitor`. The janitor
still marks `extracting` rows failed at start; a running app must never do that, so only `sweep` runs live. The existing 5 s heartbeat calls
`maybe_sweep`, which runs the sweep every 15 minutes of app-clock time (there is still exactly one scheduler job and no extra worker). Limits:
a failed reading 30 minutes, an untouched confirmation 24 hours. The sweep also runs after Start over and after a failed reading. Note that the
app clock is the time-travel clock, so a time jump past those limits also abandons an open setup, as the startup janitor already did.
A failed reading keeps its own photo for Retake or Type the medicines until the 30 minutes pass. Tests: both limits, an extracting row untouched,
orphans, the 15-minute gate, the heartbeat carrying the sweep, abandon and fail paths.

### WR-05: Document AI's own "none" food value raised a food question

**Files modified:** `app/schedule/patterns.py`, `tests/test_patterns.py`, `tests/test_machine.py`
**Commit:** 1f23bbd
**Status:** fixed
**Applied fix:** `parse_food` treats `none`, `no`, `na`, `n/a`, `nil` and `no food instruction` as food-independent. Added to the parse table and a reducer test
that a `none` food raises no question and says nothing about food.

### WR-06: a missing confidence was treated as confident

**Files modified:** `app/rx/extraction.py`, `tests/test_machine.py`
**Commit:** 78e08cc
**Status:** fixed: requires human verification
**Applied fix:** `policy_confidence` gives the doubt policy 0.0 for a value read from the photo that came with no confidence, so every field of such a card is doubtful and
nothing is accepted by a bare yes. Fields filled from drugs.csv, settled by the caregiver, or empty stay "nothing to judge". With no annotations at all a card asks brand,
strength, timing, food and duration before it can be read back. This is the real-probe-shape safety net: if the live annotation shape differs from what the normaliser knows,
Nadi asks more, never less. No visible warning banner was added beyond the existing "confidence not given" word on the cards.

### IN-01: unused import in the upload route

**Files modified:** `app/api/rx_upload.py`, `tests/test_rx_upload.py`
**Commit:** 8c9b365
**Status:** fixed
**Applied fix:** removed `import hashlib`; a test parses the module and asserts it imports nothing it does not use.

### IN-04: starting a new prescription abandoned the old one before the new one existed

**Files modified:** `app/api/rx.py`, `app/api/rx_upload.py`, `tests/test_photo_lifecycle.py`, `tests/test_rx_upload.py`
**Commit:** 655879d
**Status:** fixed: requires human verification
**Applied fix:** both the sample start and the upload now create the new prescription first, copy or write its photo second, and abandon the earlier ones last
(`_abandon_open(..., keep=new_id)`, which logs rather than raises). A failed create leaves the old session and its photo untouched; a failed photo copy or write
abandons only the half-made new prescription. The row now exists before its photo, which also removes a race with the periodic sweep (WR-04). Tests: a failed create,
a failed copy, a failed write, and the order.

## Skipped Issues

None. IN-02 and IN-03 were out of scope by instruction and are unchanged.

## Requirements honesty

- **CONF-04** (marked Complete) was not met as written until CR-02 and WR-06: a low-confidence duration, exact-match brand, single-strength strength and any field
  with no confidence went straight into an "Is that correct?" sentence a bare yes confirmed. It is met after these two commits. REQUIREMENTS.md was not edited.
- **CONF-03** (marked Complete) said every correction is read back; a typed or spoken removal was applied at once. It is met after WR-02, and CR-01 closes the
  path where a denial confirmed the medicine.
- **CONF-05** (still Pending) now also covers a barely legible duration.
- The honesty claim "personal details removed first" in the capability line was stronger than the code until WR-03; the wording and the digit rule now agree.

## Still open for the developer

- Re-run `scripts/probes/run.sh scripts/pregen_audio.py` with a key to add audio for the 10 messy-sample lines (and mark the old mp3s stale if the script reports any).
- Hindi additions (`rx_remove_ask`, the "रखें" label) are author-written and not native-reviewed, like the rest of the Hindi.

---

_Fixed: 2026-11-28_
_Fixer: Claude (gsd-code-fixer)_
_Iteration: 1_
