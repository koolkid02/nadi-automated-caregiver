---
phase: 02-setup-flow
plan: 10
subsystem: llm-fallback-privacy
tags: [tracer, presidio, scrubber, sarvam-105b, strict-json, fail-closed, pii, d-13]
status: complete

requires:
  - phase: 02-setup-flow
    provides: understand_and_apply, parse_ctx and Parsed (02-08), the reducer's validate_edit and pending-edit read-back (02-04, 02-06), build_providers and the WIRED capability table (Phase 1)
provides:
  - app/privacy.py: build_analyzer (Presidio IN_AADHAAR, IN_PAN, custom IN_ABHA and IN_MOBILE, no-op NLP engine), Scrubber.scrub, ScrubResult, ScrubbedLLM
  - app/providers/sarvam/llm.py: SarvamLLM.classify_json over POST /v1/chat/completions (CHAT_PATH, MODEL)
  - app/rx/llm_fallback.py: CORRECTION_SCHEMA, SYSTEM_PROMPT, ALLOWED_OPS, build_text, propose, LLM_TIMEOUT_SECONDS
  - app/rx/machine.py: proposal_is_valid(session, parsed, ctx), the reducer's own check for a proposal
  - the live LLM step inside understand_and_apply, and config.WIRED["llm"] = True
affects: [02-11 to 02-13 (the confirmation screen now gets a live fallback with a key, no UI change), Phase 3 (any new external LLM use must go through ScrubbedLLM), Phase 4 EVAL (the fallback has no eval and was never run against the real model)]

actuals:
  tokens: 12700
  tasks: 2
  commits: 2
plan_head_before: 581c2edc1d314517bdfc3c9cb47b314125dfac2f
plan_head_after: d45498aa653e43944c7b527f0fd458e730f84e8a

tech-stack:
  added: []
  patterns:
    - "One door to the external LLM: build_providers returns ScrubbedLLM(SarvamLLM(...), Scrubber()) with a key and NullLLM without; nothing else constructs SarvamLLM (guard grep)"
    - "The model only classifies: closed strict schema, reasoning off, temperature 0.1; its answer is untrusted, validated with pydantic (extra=forbid, strict numbers), limited to ALLOWED_OPS, checked with the reducer's validate_edit, and applied only as a pending edit that is read back"
    - "Fail closed twice: a run of 8+ digits after scrubbing refuses the call; every LLM problem returns None and the caller says 'Sorry, I didn't catch that'"
    - "No log line formats the utterance, prompt or content; only constant strings and exception type names"

key-files:
  created:
    - app/privacy.py
    - app/providers/sarvam/llm.py
    - app/rx/llm_fallback.py
    - tests/test_privacy.py
    - tests/test_llm_fallback.py
  modified:
    - app/api/rx.py
    - app/config.py
    - app/providers/base.py
    - app/providers/demo.py
    - app/providers/registry.py
    - app/rx/machine.py
    - app/rx/utterance.py
    - tests/test_capabilities.py
    - tests/test_providers.py

key-decisions:
  - "Presidio runs with the no-op NLP engine (no spaCy model). The mobile recognizer accepts +91 or 0, a leading 6-9 and any single space or hyphen between digits ('9876 543 210'), a little wider than the research pattern, so odd spacing cannot slip through"
  - "Every Unicode decimal digit (not only Devanagari) is turned into ASCII before matching, so Arabic-Indic or other-script digit strings are caught by the same patterns and the 8-digit fail-closed rule"
  - "Name tokens of 3+ characters are replaced as plain case-insensitive substrings (privacy over cosmetics). A side effect is that a profile name like 'Care Giver' also turns the template word 'Caregiver' into <NAME><NAME>; harmless to the classification, noted rather than worked around"
  - "The canonical medicine sent is the matcher's family label (e.g. 'Dolo') of a matched medicine, not med.matched_brand, which is empty when the written strength is not a drugs.csv row (Dolo 500); OCR brand text is never sent"
  - "The user message also carries the medicine's current strength, form, dose, pattern, food and duration (prescription values, no profile data) so 'make it the bigger tablet' has something to be bigger than; the plan's wording otherwise kept"
  - "At a closed choice the model's set is mapped to one of the awaiting options (via the parser's own _choose) and only for the field being asked; at a read-back only strength, dose_count, food, duration and the slot operations can be changed. form, pattern and brand from the model are never applied"
  - "Parsed gained source ('rules' by default, 'llm' for a proposal) so a proposal is distinguishable in tests; no behaviour depends on it"
  - "No reload after the model call: nothing changes while the model is asked (no transaction is open), and save_session's version check already makes a session that moved a 409, so the reload the plan sketched would repeat that check"

requirements-completed: [SAFE-02]

duration: 55min
completed: 2026-11-28
---

# Phase 2 Plan 10: The LLM fallback behind the scrubber Summary

**With a key, a correction the phrase lists cannot understand ("make it the bigger tablet") is scrubbed of Aadhaar, PAN, ABHA, mobile numbers and the patient's and caregiver's names, classified by sarvam-105b into a closed strict-JSON schema, validated against this prescription and applied only as a pending edit that Nadi reads back and the caregiver must confirm; every failure is "Sorry, I didn't catch that".**

## Performance

- **Duration:** about 55 min
- **Completed:** 2026-11-28
- **Tasks:** 2 (1 tracer, 1 auto)
- **Files modified:** 14 (5 created, 9 modified)

## Accomplishments

- `ScrubbedLLM` is the only live LLM `build_providers` returns; `config.WIRED["llm"]` is now true, so with a key `/api/capabilities` reports the LLM live ("Sarvam-105B (correction fallback; personal details removed first)"), vision still demo, overall "Partly live". Without a key the LLM is `NullLLM` with `live = False`.
- `understand_and_apply` runs the deterministic parser first. Only when it says `unclear`, and only with a live LLM, it awaits `propose` outside any transaction (8 s timeout, no retry on 5xx) and applies the validated proposal through the same `apply_input` path as a typed edit.
- The scrubber table covers a Verhoeff-valid Aadhaar (234567890124), an invalid one (234567890123, caught by the 12-digit pattern), PAN, two ABHA shapes, six mobile shapes, Devanagari digits, English and Devanagari names and both stored phones, plus "Dolo 650 not 500 for 5 days" and "take 1500 1000 2000 units" unchanged.
- 20 distinct LLM failure answers (HTTP 429/500/503, timeout, empty, non-JSON, non-object, no choices, confirm, deny, delete_medicine, unclear, a strength Dolo does not have, an unsupported pattern, a model-set brand, an extra property, an unknown op, a bool, an out-of-range duration, an unknown food, an unknown meal) all give the not_caught line and leave the medicine and its options exactly as they were.

## Task Commits

1. **Task 1 (tracer): scrubber, adapter, registry wiring, WIRED flip, fallback step in understand_and_apply, pinned tests updated** - `3c09268` (feat)
2. **Task 2: scrubber table, fail-closed and log tests** - `d45498a` (test)

**Plan metadata:** the docs commit that adds this file and the state updates.

_Note: the tracer commit carries its own tests (tests/test_llm_fallback.py and the updated capability and registry pins); the privacy table in Task 2 passed on first run, so no scrubber or validator change was needed there._

## Files Created/Modified

- `app/privacy.py` - Presidio analyzer build, `Scrubber`, `ScrubResult`, `ScrubbedLLM`; the module docstring states the number-words limit
- `app/providers/sarvam/llm.py` - `SarvamLLM`: both auth headers, `reasoning_effort` null, strict `json_schema`, content parsed to a dict or `ProviderUnavailable`
- `app/rx/llm_fallback.py` - schema, fixed system prompt, `ALLOWED_OPS`, `build_text`, `propose`
- `app/rx/machine.py` - `proposal_is_valid`
- `app/rx/utterance.py` - `Parsed.source`
- `app/api/rx.py` - the live LLM step
- `app/providers/base.py`, `demo.py`, `registry.py`, `app/config.py` - `live` and `redact` on the LLM protocol, the wrapped live branch, the WIRED flip
- `tests/test_privacy.py`, `tests/test_llm_fallback.py` - new; `tests/test_capabilities.py`, `tests/test_providers.py` - pins updated

## Decisions Made

See `key-decisions` above.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 3 - Blocking] A public validator in machine.py**
- **Found during:** Task 1
- **Issue:** `propose` needs the reducer's own check (`_typed_fields` plus `validate_edit`), which is private to `app/rx/machine.py`, and that file is not in the plan's file list.
- **Fix:** added `proposal_is_valid` to machine.py's public surface (about 20 lines, no change to existing behaviour).
- **Files modified:** app/rx/machine.py
- **Committed in:** 3c09268

**2. [Rule 1 - Bug] The canonical medicine name was "unknown" for Dolo 500**
- **Found during:** Task 1 (the request-inspection assertion)
- **Issue:** `med.matched_brand` is None when the written strength is not a drugs.csv row, so the first draft sent "Medicine: unknown" for the plan's own example.
- **Fix:** send `ctx.matcher.label(med.matched_family)` of a matched medicine instead.
- **Files modified:** app/api/rx.py
- **Committed in:** 3c09268

**3. [Rule 2 - Missing critical] Current values in the prompt, `Parsed.source`**
- Small additions described under key-decisions (current values give "bigger tablet" a referent; `source` marks a proposal). Neither carries personal data.

### Other differences

- The plan named four files touched by the WIRED flip's pinned tests (test_capabilities, test_pages, test_providers, test_llm_fallback). tests/test_pages.py needed no change: it only checks the no-key (all demo) case and the pill's JavaScript rule.
- No reload after the model call (see key-decisions); the version check on save covers it.

---

**Total deviations:** 3 auto-fixed (1 Rule 1, 1 Rule 2, 1 Rule 3). **Impact on plan:** none on scope; all needed for correctness.

## Issues Encountered

None beyond the Dolo name above.

## Authentication Gates

None. No live Sarvam call was made; sarvam-105b is played by `httpx.MockTransport` and every test and smoke run uses an empty `SARVAM_API_KEY`.

## Known Stubs

None.

## Not verified (needs the developer's key)

The real `sarvam-105b` has never been called. Two things are only known from docs: that `response_format` `json_schema` with `strict: true` is honoured (the docs give no verbatim example and strict support is unconfirmed), and that the model classifies short Hinglish corrections well. If the model ignores strict mode the pydantic validation still rejects any malformed answer, so the worst case is more "Sorry, I didn't catch that", never a wrong edit. The fallback has no eval; Phase 4 EVAL-01 should add one (the 30-utterance set in tests/test_utterance_eval.py skips the LLM by design).

**Requirements:** SAFE-02 is marked complete in REQUIREMENTS.md: the scrubber tests prove Aadhaar, PAN, ABHA, mobile numbers and the patient's name never reach the LLM, and ScrubbedLLM is the only live LLM path. CONF-02 stays pending: the live fallback half is built, but "corrects by voice" still needs the real-microphone and Saaras checks 02-09 listed, and this plan adds a third thing only the developer can check (the live model).

## Threat Flags

None. The one new outbound call (api.sarvam.ai chat completions) is the plan's T-02-22 to T-02-26 surface and is mitigated as registered.

## Verification

- `bash scripts/test.sh` (full suite, nothing truncated): **1274 passed, 4 skipped**, exit 0 (was 1179 passed, 4 skipped after 02-09).
- `bash scripts/smoke.sh`: **SMOKE OK**.
- Guard greps: `SarvamLLM(` outside registry.py and llm.py = 0; `has_sarvam_key` outside config.py, registry.py and probe.py = 0; `"llm": True` in config.py = 1; `ScrubbedLLM` in registry.py = 3; `Authorization`, `reasoning_effort`, `NoOpNlpEngine`, `number words`, `234567890124`, `ABCDE1234F`, `abdm` each present.

## Next Phase Readiness

The confirmation screen gets the live fallback with no UI change. 02-11 onward are screens. Before judges see "Partly live", the developer should type one unusual correction with the real key and see the read-back come back (and check the capability pill says the LLM is live).

## Self-Check: PASSED

- FOUND: app/privacy.py, app/providers/sarvam/llm.py, app/rx/llm_fallback.py, tests/test_privacy.py, tests/test_llm_fallback.py
- FOUND commits: 3c09268, d45498a (ancestors of HEAD)
