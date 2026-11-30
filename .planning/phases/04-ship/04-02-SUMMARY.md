---
phase: 04-ship
plan: 02
subsystem: docs
tags: [readme, claims, secret-scan, fresh-clone, live-eval, env-vars]
requires:
  - phase: 04-01
    provides: scripts/eval.py and data/eval/RESULTS.md that the live run regenerated
provides:
  - "README.md judge-first run, try, variables, measure and limits, pinned by tests/test_ship_docs.py"
  - "CLAIMS.md claims table (C-01..C-23) with evidence and status, and the not-claimed list"
  - "complete .env.example and a Dockerfile that bakes the root docs in"
  - "scripts/secret_scan.py (every commit and tracked file) and scripts/fresh_clone_smoke.sh (judge path end to end)"
  - "a committed live eval run: STT 10/10, LLM 19/19, TTS 6/6, vision not run"
affects: [deck, submission]
status: complete
requirements: [INFRA-03, EVAL-05]
actuals:
  tokens: 40000
  tasks: 3
  commits: 7
plan_head_before: 980210ae33bea15b752ca11a5d51b89d8c73a23c
plan_head_after: 7363ab3e2c08e231a46dc480d08143b0d031ba64
tech-stack:
  added: []
  patterns: ["ship docs pinned by tests so a limit cannot be softened silently", "secret scan walks git history, not just the tree"]
key-files:
  created:
    - scripts/secret_scan.py
    - tests/test_secret_scan.py
    - tests/test_ship_docs.py
    - scripts/fresh_clone_smoke.sh
    - README.md
    - CLAIMS.md
  modified:
    - .env.example
    - Dockerfile
    - data/eval/RESULTS.md
    - data/audio/manifest.json
key-decisions:
  - "README does not copy eval numbers (it points at RESULTS.md); CLAIMS C-23 carries the measured latency with its n, status Measured live"
  - "Vision accuracy stays in the not-claimed list: n=0, no sample photos"
  - "Speech-to-text latency is on synthetic Bulbul clips and is labelled as saying nothing about recognition accuracy"
metrics:
  duration: "about 2 sessions"
  completed: 2026-11-30
---

# Phase 4 Plan 2: Ship docs, secret scan and fresh-clone smoke Summary

README, claims table, a history-wide secret scan and a fresh-clone judge-path smoke, plus the developer's live eval run, all committed and passing.

## Tasks

| Task | Name | Commit |
|------|------|--------|
| 1 | README, CLAIMS, complete .env.example, Dockerfile, pinned ship-doc tests | eee7f7f |
| 2 | Secret scan and extended fresh-clone smoke | 75ceeae |
| 3 | Developer ran the live eval and key-history search; results and audio committed | bfff571, c0f06d7, 6200dc5, 7363ab3 |

`cbdede6 fix(quick-upload)` landed inside the range as a separate quick fix and is not part of this plan's work; it is counted in `commits: 7`.

## Live eval (data/eval/RESULTS.md, mode live, 2026-11-30)

- Speech-to-text 10/10 calls, p50 344 ms (n=10), on synthetic Bulbul clips.
- LLM 19/19 calls, p50 474 ms (n=19). Fallback accuracy: 13 correct, 2 wrong, 4 not understood, 0 invented (n=19).
- Text-to-speech 6/6 calls, p50 426 ms (n=6).
- Vision: not measured, n=0 (no sample photos on this machine).

RESULTS.md was checked for keys and personal data before commit: none.

## Verification

- `bash scripts/test.sh`: 2826 passed, 4 skipped.
- `bash scripts/fresh_clone_smoke.sh`: FRESH CLONE OK.
- `python3 scripts/secret_scan.py`: SECRET SCAN OK, 275 commits and 340 files scanned.

## Deviations from Plan

**1. [Rule 1 - Bug] Stale mp3s failed the manifest test**
- **Found during:** Task 3 verification
- **Issue:** Regenerating the manifest dropped 22 lines (dose-call lines removed by the voice-first call changes), leaving 22 orphaned committed mp3s, so `test_the_manifest_describes_exactly_the_pinned_voice` failed.
- **Fix:** `git rm` the 22 orphans (none referenced outside data/audio).
- **Commit:** 7363ab3

**2. [Honesty] CLAIMS updated to the live numbers**
- C-20 moved from "Built, not verified live" to "Built and tested" with the live call counts; vision stated as not run live. New row C-23 (Measured live) holds the latency with its n. Two not-claimed lines reworded to the measured state, topics unchanged. Commit 6200dc5.

## Known Stubs

None.

## Threat Flags

None.

## Self-Check: PASSED
