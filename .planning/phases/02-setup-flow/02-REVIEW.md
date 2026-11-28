---
phase: 02-setup-flow
reviewed: 2026-11-28T00:00:00Z
depth: standard
files_reviewed: 60
files_reviewed_list:
  - app/api/rx.py
  - app/api/rx_edit.py
  - app/api/rx_upload.py
  - app/api/rx_voice.py
  - app/api/samples.py
  - app/api/schedule.py
  - app/calls/slots.py
  - app/config.py
  - app/db/schema.sql
  - app/main.py
  - app/privacy.py
  - app/providers/base.py
  - app/providers/demo.py
  - app/providers/demo_vision.py
  - app/providers/registry.py
  - app/providers/sarvam/adapters.py
  - app/providers/sarvam/docai.py
  - app/providers/sarvam/llm.py
  - app/refdata/loader.py
  - app/rx/__init__.py
  - app/rx/demo_walk.py
  - app/rx/doubt.py
  - app/rx/extraction.py
  - app/rx/ingredients.py
  - app/rx/llm_fallback.py
  - app/rx/machine.py
  - app/rx/matcher.py
  - app/rx/model.py
  - app/rx/photo.py
  - app/rx/readback.py
  - app/rx/store.py
  - app/rx/utterance.py
  - app/rx/vision_job.py
  - app/samples.py
  - app/schedule/__init__.py
  - app/schedule/engine.py
  - app/schedule/patterns.py
  - app/web/css/app.css
  - app/web/js/confirm.js
  - app/web/js/dashboard.js
  - app/web/js/samples.js
  - app/web/js/setup.js
  - app/web/js/upcoming.js
  - app/web/js/upload.js
  - app/web/js/voice_io.js
  - data/drugs.csv
  - data/eval/setup_utterances.json
  - data/intents_en.json
  - data/intents_hi.json
  - data/lexicon.json
  - data/phrases_en.json
  - data/phrases_hi.json
  - data/samples/fixtures/messy.json
  - data/samples/fixtures/neat.json
  - data/samples/fixtures/printed.json
  - data/shorthand.json
  - data/sound_alike.csv
  - scripts/fresh_clone_smoke.sh
  - scripts/pregen_audio.py
  - scripts/smoke.sh
findings:
  critical: 3
  warning: 6
  info: 4
  total: 13
  necessity: 0
status: issues_found
---

# Phase 2: Code Review Report

**Reviewed:** 2026-11-28
**Depth:** standard
**Files Reviewed:** 60
**Status:** issues_found

## Summary

Reviewed the schedule engine, the confirmation reducer and its utterance parser, the PII scrubber and LLM
fallback, the photo lifecycle, the store/version logic, the API shells and the web JS. Where a claim below
says "verified" it was reproduced by running the code in a scratch venv (parser, reducer and engine are pure;
Presidio itself was not installed, so the scrubber findings are from the regexes in `app/privacy.py`).

What holds up: the schedule engine is correct for IST, the AC/PC/bedtime offsets, midnight spill, inclusive end
dates and SOS/unsupported never getting rings (checked at 15:00, 20:00 exact-ring, 23:59, UTC input, dinner 23:45).
No path found where an LLM proposal confirms, denies or deletes anything (`llm_fallback.ALLOWED_OPS`, the
`proposal_is_valid` re-check, and the `at_read_back` gate all hold). A bare "yes" correctly cannot pass a closed
choice (`_on_intent` -> `_closed_choice_reply`). Photo ids are regex-gated before any path or SQL, EXIF/GPS is dropped
by re-encoding, uploads are bounded, all JS builds DOM with textContent, SQL is parameterised, hand-written fixtures
keep their label through summary, saved rows and the dashboard.

What does not hold up: the deterministic parser turns the most common English negations into "yes" and "remove",
the doubt policy omits several low-confidence fields that CONF-04 says must be asked, and the unsupported-form check
ignores drugs.csv's own form for the matched medicine. All three can put a wrong medicine or schedule on the screen
behind an "Is that correct?" that a typed or spoken answer then confirms.

No necessity findings (`necessity: 0`); the rubric was read.

## Critical Issues

### CR-01: English negated contractions are parsed as "yes" and "remove" (a denial confirms the medicine)

**File:** `app/rx/utterance.py:109-120` (normalise), `app/rx/utterance.py:586-597` (`_words_intent`), `data/lexicon.json` (`negation`, `negation_before`)
**Issue:** `normalise` replaces the apostrophe with a space, so "isn't" becomes the tokens `isn`, `t`. Neither is in the
negation list (`no, nope, not, nahi, ...`). "correct", "right" and "ok" then count as a yes with no negation, and
"remove" counts as remove. Verified against the real lexicon at a read-back:

| utterance | parsed as |
|---|---|
| "isn't correct", "that isn't right", "it isn't correct", "wasn't right", "doesn't look right", "isnt right", "aint right" | **yes** -> `_confirm` (medicine confirmed) |
| "don't think it's right", "can't say it's correct" | **yes** |
| "don't remove", "dont remove", "i don't want to remove" | **remove** -> `_remove` (medicine deleted from the schedule) |

At a `brand_free` choice "don't remove" is picked as the `remove` option (`_keyword_choice`) and also deletes the medicine.
This is the typed/voice path (Saaras returns apostrophes), and `data/eval/setup_utterances.json` contains no contraction at
all, so the eval numbers that feed the Phase 4 deck cannot show it. A caregiver saying "that isn't right" is the single most likely way
to reject a wrong read-back, and it confirms it instead.
**Fix:** normalise contractions before the punctuation filter and add the stems to the negation lists:
```python
# in normalise(), before the category filter
text = re.sub(r"\b(can)['’]?t\b", r"\1 not", text)           # can't / cant
text = re.sub(r"n['’]t\b", " not", text)                    # isn't, don't, doesn't, wasn't, won't...
text = text.replace("cannot", "can not").replace("ain't", "is not")
```
and add `isnt, arent, wasnt, werent, dont, doesnt, didnt, cant, wont, never, aint` to `lexicon.json`
`negation` and `negation_before`. Add at least 15 English contraction utterances (and their Hindi/Hinglish equivalents such as
"theek na hai") to `data/eval/setup_utterances.json`, each expected `no`/`unclear`, never `yes`/`remove`.

### CR-02: CONF-04 is only partly implemented: low-confidence duration (and brand, strength, dose) never becomes a closed choice

**File:** `app/rx/doubt.py:163-215` (`doubts_for`), `app/rx/extraction.py:201-222` (`medicine_doubts`), `app/rx/machine.py:390-402` (`needs_duration`)
**Issue:** CONF-04 / D-01 say a low-confidence field is asked as a closed choice and "cannot be accepted by a bare yes". `doubts_for`
asks only: brand by match tier, strength (and only when the family has more than one strength and the row is unresolved or
confidence is low), form, pattern, dose (letter codes only) and food. It never looks at the confidence of **duration**, of an **exact-match brand**,
of a single-strength family's strength, or of a positional pattern's dose. `needs_duration` fires only for a missing duration.
Verified: a card with `duration_days` confidence 0.2 and `brand` confidence 0.2 (Losar 50, exact match) goes straight to
`"Losar 50, one tablet, in the morning, after food, for 15 days. Is that correct?"`, and a bare "yes" then marks it `confirmed`.
The messy fixture's Augmentin duration is 0.74 (below `HIGH_AT`) and is likewise just spoken as fact. A wrong course length on an antibiotic
(5 vs 15 days) is exactly what the closed choice is meant to catch, and the summary then bakes that end date into the saved rows.
**Fix:** pass duration confidence into the doubt policy. At minimum, when the duration is below `CONFIDENCE_AT`, omit it from the sentence
and ask `ask_duration` with `DURATION_CHOICES` plus the read value, the same path as a missing duration:
```python
def needs_duration(med, ctx):
    if med.is_sos or med.unsupported_reason is not None:
        return False
    state = med.fields["duration_days"]
    return facts(med, ctx).duration is None or (not state.by_caregiver and state.confidence is not None and state.confidence < CONFIDENCE_AT)
```
Do the same for a low-confidence exact brand (offer the family + partners) or document in D-01 that these are intentionally exempt,
and reconcile REQUIREMENTS.md (CONF-04 is marked Complete).

### CR-03: A syrup or injection in drugs.csv is scheduled as a tablet when the photo's form text says tablet

**File:** `app/rx/extraction.py:166-174` (`refresh`), `app/schedule/patterns.py:255-280` (`unsupported_reason`)
**Issue:** SCHED-05 says syrups, drops and insulin are never scheduled. The form check uses only the **written** form field
(`form=text_of(med.fields["form"].value)`); the matched drugs.csv row's own form is used only to fill an *empty* form, and the
form doubt fires only on a low-confidence mismatch (`doubt.py:156-159`). Insulin escapes by ingredient, but `Ascoril LS` is `syrup` in drugs.csv
and nothing else catches it. Verified: extracted `{"brand":"Ascoril LS","form":"tablet","pattern":"BD","food":"PC","duration_days":5}`
becomes `unsupported_reason=None` and Nadi says "Ascoril LS, one tablet, in the morning and at night, after food, for 5 days. Is that correct?".
Document AI's `form` enum (`docai.py:57`) forces a value, so "tablet" for an unwritten or "Tab."-prefixed syrup is plausible.
**Fix:** feed the matched rows' forms into the unsupported check, and ask when the written and listed forms disagree:
```python
row_forms = {r.form.strip().lower() for r in match.rows}
reason = unsupported_reason(form=written_form, pattern=..., brand=..., ingredients=med.ingredients, shorthand=...)
if reason is None:
    for listed in row_forms:
        reason = unsupported_reason(form=listed, pattern=None, brand="", ingredients=(), shorthand=...) or reason
med.unsupported_reason = reason
```
and add a form doubt (closed choice from `FORM_CHOICES` plus the listed form) whenever `match.tier == "exact"` and the written form is not in `row_forms`.

## Warnings

### WR-01: The typed "Edit" path can turn a clinically unsupported medicine into a daily one

**File:** `app/rx/machine.py:1064-1079` (`edit_medicine`), `app/rx/machine.py:1004-1011` (`validate_edit` pattern), `app/web/js/confirm.js:271-273`, contract in `app/schedule/patterns.py:37-39`
**Issue:** `patterns.py` and `_unsupported_options` state that only an unreadable pattern is correctable and that a clinical reason
"never allows a hurried OD that turns weekly into daily". But every non-removed card, including "Nadi will not schedule this one" cards, has an
**Edit** button, and `edit_medicine` applies any valid `pattern` or `form`, then `refresh` recomputes `unsupported_reason` from the new text.
Verified: a "once weekly" Losar 50 (unsupported `weekly`) edited with `{"pattern": "OD"}` becomes scheduled, read back as "...in the morning...
Is that correct?", and a "Correct" saves a daily schedule. The same works for a syrup form changed to tablet. It does need the caregiver's explicit
Correct, so it is not a silent default, but it bypasses the lock the rest of the design relies on.
**Fix:** in `edit_medicine` raise `InvalidInput` when `med.unsupported_reason` is set and not in `CORRECTABLE_REASONS` and the edit touches `pattern` or `form`
(allow brand edits, which re-match); hide Edit on `unsupported_reason` cards in `confirm.js` except for `pattern_unreadable`.

### WR-02: "Remove" by typed or spoken words deletes a medicine at once, with no read-back and no way back

**File:** `app/rx/machine.py:731-732` (`_on_parsed`), `app/rx/utterance.py:589-590`, `app/rx/machine.py:280` (`_summary` hides removed), `app/rx/machine.py:824` (`reopen`)
**Issue:** D-15 / CONF-03 say every correction is read back and needs an explicit yes. A word list match for remove/delete/hata do
(including a speech-to-text mishearing, and CR-01's "don't remove") calls `_remove` immediately. The tap path has a "Really remove?" second tap,
the voice and text path has nothing. A removed medicine is dropped from the summary entirely (`status != "removed"`), `reopen` refuses it, and the only
recovery is re-adding it by hand, so a mis-heard remove silently leaves a medicine out of the saved schedule.
**Fix:** make remove from words a pending state ("Remove Dolo 650? Say yes or no", options `remove`/`undo`) applied only on an explicit yes, or keep removed
cards visible on the summary as "Removed - restore" so the caregiver sees what is missing before Confirm.

### WR-03: The PII fail-closed digit rule is bypassed by any separator other than a space or hyphen

**File:** `app/privacy.py:42` (`_DIGIT_RUN`), `app/privacy.py:75` (`in_mobile`), `app/privacy.py:151`
**Issue:** The scrubber's backstop is `\d{8,}` on the already-scrubbed text, and the mobile pattern allows only `[\s-]?` between digits.
Checked with the same regexes: "98765.43210", "98765,43210", "98765/43210", "1234 5678 9012" (an ID-shaped number starting 1) and "0987 6543 2109"
match no recogniser and no digit run, so they would be sent to `sarvam-105b`. The claim in `app/config.py:66`, "personal details removed first",
and the module docstring's "fail closed" are stronger than the code. (Separately, the prescription photo itself, with names and any printed ID, goes
unscrubbed to Document AI by design; the label should not imply it is covered.)
**Fix:** refuse on total digit count, not on a contiguous run:
```python
digits = re.sub(r"\D", "", text)
refused = len(digits) >= 8   # a medicine correction never needs 8+ digits
```
Add test cases for `.` `,` `/` and 4-4-4 grouping starting with 0 or 1.

### WR-04: Photo copies of abandoned or failed prescriptions are only swept at process start

**File:** `app/main.py:71-81` and `app/main.py:95`, `app/rx/store.py:301-340`
**Issue:** RX-05 says the photo is stored "only until confirmation". Confirm and Start over delete it, but a caregiver who closes the tab after an upload (or whose reading failed
and who never taps Retake or Type) leaves a `failed` or `confirming` prescription with its photo in the volume. `janitor` marks those abandoned and deletes the file
only at startup, and only if `updated_at` is over 24 h old. A `docker compose up` that runs for days keeps a prescription photo (names, doctor, possibly IDs) on disk indefinitely,
and a restart inside 24 h does not remove it either.
**Fix:** run `rx_store.janitor` from the existing 5 s scheduler on a slower cadence (for example every 15 minutes, using `clock.now()`), or call it at the start of each upload; consider a shorter
stale limit for `failed` rows, whose photo is no longer needed once the reading is declared failed.

### WR-05: Document AI's own "none" food value triggers a spurious food question

**File:** `app/schedule/patterns.py:165-174` (`parse_food`), `app/providers/sarvam/docai.py:60`
**Issue:** The extraction schema's `food` enum is `["AC","PC","none"]`, but `parse_food("none")` returns `"unknown"` (only `None`/blank mean none; the shorthand has no "none" alias),
and `food_state == "unknown"` raises the closed "Which food instruction" doubt. Verified: `{"food":"none"}` produces that question for every medicine without a food instruction.
Safe, but every live photo with such a medicine gets an extra question, and `tests/test_patterns.py` does not cover the value.
**Fix:** treat `none`, `no`, `na`, `n/a` and `no food instruction` as `"none"` in `parse_food`, and add them to the test table.

### WR-06: A missing confidence is treated as confident, so CONF-04 is silently off if the live annotation shape differs

**File:** `app/rx/doubt.py:94-95` (`_low`), `app/samples.py:248-269` (`_confidence_for`), `app/rx/vision_job.py:165`
**Issue:** `_low(None)` is False by design (D-12), and `_confidence_for` returns None for any annotation shape it does not recognise. If the Day-1 probe shows a shape the normaliser misses, every
field of every live medicine has `confidence=None` and the only doubts left are the matcher's. The card says "confidence not given", but nothing stops the read-back, and the reducer
accepts a bare yes on all of it. It is a documented trade-off, but it makes CR-02 worse for the live path.
**Fix:** in `vision_job.run_extraction`, when no card has any non-None confidence, set a session flag (or a provenance note) and treat the low-confidence-prone fields (pattern, duration, strength, food) as doubtful, or at least show a visible warning on the confirmation screen.

## Info

### IN-01: Unused import in the upload route

**File:** `app/api/rx_upload.py:16`
**Issue:** `import hashlib` is never used (the sha256 matching lives in `RecordedVisionProvider.sample_for_image`). Flagged by pyflakes.
**Fix:** remove the import.

### IN-02: Hand-written fixtures carry invented per-field confidences that the cards render like model output

**File:** `data/samples/fixtures/{neat,printed,messy}.json` (`response.annotations`), `app/web/js/confirm.js:41-47` (`provenanceWord`)
**Issue:** The fixtures are labelled "Hand-written fixture (not recorded output)" in the provenance line and on every summary and dashboard entry, which is correct. But the per-field
words on each card ("high", "medium", "low") come from numbers typed by hand (for example `duration_days: 0.74`), and read as extraction quality. A judge looking at a card, not the banner, could take them as Sarvam's scores.
**Fix:** for `provenance_kind == "hand_written"`, show "sample value" instead of a confidence word, or add the label to the field chip.

### IN-03: TTS cache keeps audio of any OCR text that is spoken

**File:** `app/api/rx.py:158-169` (`_voice`), `app/rx/readback.py:140-155`
**Issue:** A brand "kept as written" or a typed name is spoken verbatim and, in live mode, sent to Bulbul and cached as an mp3 keyed by a hash of the text. If OCR read a patient name as a brand and the
caregiver chose Keep, that audio persists in the runtime cache after the photo is deleted. TTS is not an LLM, so SAFE-02 does not apply, but RX-05's spirit does.
**Fix:** skip the disk cache (or the live synthesis) for lines containing a caregiver- or OCR-supplied brand that did not match drugs.csv.

### IN-04: Starting a new prescription abandons the old one before the new one exists

**File:** `app/api/rx.py:247-263`, `app/api/rx_upload.py:123-127`
**Issue:** `_abandon_open` commits "abandoned" (and deletes the photo) before `create_prescription`/`create_extracting` runs. If the later step fails (disk full, DB error), the caregiver has lost their in-progress confirmation and has nothing new.
**Fix:** create the new prescription first, then abandon the others in the same transaction or immediately after it commits.

---

_Reviewed: 2026-11-28_
_Reviewer: Claude (gsd-code-reviewer)_
_Depth: standard_
