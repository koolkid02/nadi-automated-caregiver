---
phase: 02-setup-flow
plan: 13
subsystem: demo-audio-and-fresh-clone-proof
tags: [tracer, voice-01, demo-audio, pregen, smoke, fresh-clone, drug-spot-check]
status: complete

requires:
  - phase: 02-setup-flow
    provides: the confirmation reducer (02-05), the sample start and answer and confirm API (02-05/02-06), the upcoming schedule with provenance_notes (02-07), the setup phrases (02-03/02-04), the live vision path (02-12)
provides:
  - app/rx/demo_walk.py: scripted_choice and demo_lines(data_dir, lang), every line Nadi says on the scripted path through printed, neat and messy (24 distinct lines per language)
  - scripts/pregen_audio.py: generation set is the fixed phrases plus the demo lines; the dry run lists both groups with a total; manifest entries for demo lines carry phrase_id "demo_line"
  - data/audio: 120 new committed Bulbul mp3s (bulbul:v3, en priya, hi ritu, pace 0.9), 124 files and 124 manifest entries in all
  - scripts/smoke.sh and scripts/fresh_clone_smoke.sh: the Phase 2 path (profile with consent, printed sample, every answer, confirm, upcoming doses with the label, photo 404)
  - data/drugs.csv: Met XL 25 corrected to metoprolol succinate, extended release
affects: [phase-2-verification]

actuals:
  tokens: 22000
  tasks: 3
  commits: 3
plan_head_before: f0beaccdd53e30a8e2c0273cacef7284c0c849d3
plan_head_after: cdd578a225aee10a93dade9816f84317b3326e8a

tech-stack:
  added: []
  patterns:
    - "The audio a no-key judge hears is produced by walking the same reducer the app runs, with a fixed IST clock and the default meal times, so the pregen text equals the runtime text and the cache key matches by construction"
    - "A manifest test pins every entry to speech_key over the pinned voice, so a stale or hand-edited file cannot sit in data/audio"

key-files:
  created:
    - app/rx/demo_walk.py
    - tests/test_demo_walk.py
    - data/audio/*.mp3 (120 files)
  modified:
    - scripts/pregen_audio.py
    - scripts/smoke.sh
    - scripts/fresh_clone_smoke.sh
    - tests/test_tts_probe.py
    - tests/test_demo_assets.py
    - data/audio/manifest.json
    - data/drugs.csv
    - .planning/phases/01-skeleton-demo-mode/01-PROBES.md

key-decisions:
  - "The Phase 2 smoke block is inlined (stdlib urllib) in both scripts rather than shared, because the plan's acceptance grep needs /api/schedule/upcoming in fresh_clone_smoke.sh"
  - "The test data dir for the pregen tests stays trimmed to the two Phase 1 call phrases (no samples), so their counts come from generation_set(); one new test runs the full data dir through a mocked Bulbul"
  - "Met XL 25 keeps the canonical ingredient name metoprolol: the succinate and extended-release detail sits in parentheses (which ingredient_names strips) and the field is quoted in the CSV because it contains a comma. ALLOWED_INGREDIENTS and sound_alike.csv are untouched"
  - "Limcee 500 is really a chewable tablet but its form stays tablet, because any other form makes a medicine unsupported (not scheduled); recorded here only"

patterns-established:
  - "Developer steps that need a key or a person are recorded as run, skipped or pending in the SUMMARY; asset tests skip with the missing step named and never fake the asset"

requirements-completed: [VOICE-01, CONF-01]

duration: 40min
completed: 2026-11-28
---

# Phase 2 Plan 13: Demo audio, drug spot-check and fresh-clone proof Summary

**A no-key judge now hears the pinned Bulbul voice (priya English, ritu Hindi) for every fixed setup line and every line of the three samples' scripted walk, from 124 committed mp3s, and a fresh clone with no key walks the printed sample to a saved, labelled schedule.**

## What was built

- `app/rx/demo_walk.py`: `scripted_choice` (the rx_walk rule) and `demo_lines`, which runs `start` then `apply_input` over each sample fixture at a fixed Sat 28 Nov 2026 15:00 IST and returns the distinct `Say` texts in speaking order (intro, partial sentences, closed-choice questions, read-backs, "Got it.", the SOS line, the paracetamol caution, the summary line).
- `scripts/pregen_audio.py`: renders the fixed phrases plus the demo lines in English and Hindi; the dry run prints both groups and a total (76 fixed + 48 demo = 124); keys, manifest and the stale report cover both; the "pin only after a clean run" rule is unchanged.
- `scripts/smoke.sh` and `scripts/fresh_clone_smoke.sh`: print "check: Phase 2 sample to schedule", save a profile with call consent, start the printed sample, answer every question with the scripted rule, confirm, assert at least one upcoming dose group and a provenance label ("Hand-written fixture (not recorded output)" or the recorded label), and assert the photo answers 404.
- Tests: `tests/test_demo_walk.py` (new), count pins in `tests/test_tts_probe.py` computed from `generation_set`, and a demo-line audio test in `tests/test_demo_assets.py`.

## Developer steps (Task 2)

| Step | Result |
| ---- | ------ |
| 1. Generate the audio with the key | **Ran** (coordinator, with the developer's approval): `Generated 120, skipped 4, failed 0`. No speaker flags; voices were already pinned. |
| 2. Listen to Hindi files | **Pending.** Six Hindi clips were sent to the developer's phone (Dolo 650 read-back, "500 या 650?", the paracetamol caution, the SOS explanation, Augmentin 625 Duo, Telma and Telma H). Hindi clips sent to developer; listening verdict pending. No code depends on it; the caption is always on screen as the fallback. |
| 3. Drug composition spot-check | **Web-verified (49 OK / 1 corrected / 6 unverified); physical-pack check still on the developer checklist.** Done online at the developer's request, against pharmacy listings and manufacturer product information, not against a physical pack. Corrected: Met XL 25 (metoprolol succinate, extended release). Unverified: Dolo 500, Telma 40, Amaryl 1, Galvus 50, Losar 50, Levocet 5. Limcee 500 is a chewable tablet; form left as tablet (see decisions). |
| 4. Make the sample photos and record Document AI fixtures | **Skipped** ("skip 4": no laptop). The three fixtures stay hand-written and labelled so; the three sample photos do not exist, so their three photo tests skip naming the step. |
| 5. Saaras mic check on the laptop | **Skipped** ("skip 5"). `01-PROBES.md` has no new probe:stt block. |

The source column of `data/drugs.csv` still says "team-entered; not clinically reviewed", and nothing in the app or the repo calls this data clinically reviewed.

## Verification

- `bash scripts/test.sh`: 1400 passed, 3 skipped (the three missing sample photos). The setup-line and demo-line audio tests run with no skip.
- Manifest: 124 entries, every key equals `speech_key` over the pinned voice and its text, every mp3 exists and is an mp3, none is unreferenced.
- `bash scripts/smoke.sh`: SMOKE OK (after Task 1). `bash scripts/fresh_clone_smoke.sh`: FRESH CLONE OK after Task 1 and again after the audio and drug-row commits.
- `git grep -nE 'SARVAM_API_KEY=[A-Za-z0-9]'` prints nothing (exit 1).
- No live Sarvam call was made by an executor; the only live run was the developer-approved pregen.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Met XL 25 composition and the CSV comma**
- **Found during:** Task 3 (developer finding relayed by the coordinator)
- **Issue:** `metoprolol 25 mg` omitted that Met XL is the succinate, extended-release salt. Writing `metoprolol succinate` directly would have made `ingredient_names` return "metoprolol succinate", a name outside ALLOWED_INGREDIENTS, and hidden a duplicate with any other metoprolol product.
- **Fix:** `generic_ingredients` is now `"metoprolol 25 mg (succinate, extended release)"`, quoted because it contains a comma; the parenthesis is stripped by `ingredient_names`, so the canonical name stays "metoprolol". Form stays tablet. The matcher, doubt and ingredient tests pass unchanged.
- **Files modified:** data/drugs.csv
- **Commit:** cdd578a

**2. [Rule 3 - Blocking] Trailing "== 4" literal in the pregen test**
- **Found during:** Task 1
- **Issue:** the plan asks count pins to come from the generation set; one assertion kept a literal.
- **Fix:** all pins use `expected_count(data_dir)`.
- **Commit:** dcb4100

None otherwise. The plan was executed as written.

## Known Stubs

- The three samples remain hand-written fixtures (labelled "Hand-written fixture (not recorded output)") and have no photos, because step 4 was skipped. This is intentional and honest, not a stub that blocks the goal; recording them is the developer's step 4 (optional per the plan).

## Issues and follow-ups for end-of-phase verification

- Hindi listening verdict and any mangled brand names are still to come from the developer.
- Physical-pack check of the 6 unverified drug rows and the rest of the combination rows.
- The end-of-phase walkthrough (`SARVAM_API_KEY= docker compose up --build` at laptop width and 375 px, English on Printed, Hindi on Neat), and the Hindi wording, which is not native-reviewed.
- Optional: sample photos plus the Document AI probe (step 4), and the Saaras mic check (step 5), with `ALLOWED_HOSTS=*.trycloudflare.com` in `.env` for a phone tunnel.

## Threat Flags

None. No new network endpoint, auth path or schema; the generated audio is fictional sample content, and the credential header name is absent from every committed demo file (checked by tests).

## Self-Check: PASSED

- FOUND: app/rx/demo_walk.py, tests/test_demo_walk.py, data/audio/manifest.json (124 entries, 124 mp3s)
- FOUND commits: dcb4100, 92575bc, cdd578a (all ancestors of HEAD)
