# Phase 1: Skeleton + Demo Mode - Context

**Gathered:** 2026-11-27
**Status:** Ready for planning

<domain>
## Phase Boundary

A judge with no API keys runs `docker compose up` on a fresh clone and clicks through a working Nadi shell at `localhost:8000`:
- a demo-mode badge
- a patient profile (with meal times and two consents) that survives a reload
- the 3 self-made sample prescriptions shown next to their recorded extraction output
- a time-travel control that moves the app clock to the next meal slot, so the real 5 s ticker rings a simulated phone that plays a test line and accepts a reply

The Day-1 live probes (Sarvam Document AI on the 3 samples, Saaras on browser-recorded audio, Bulbul English and Hindi speakers) run in this phase and their results go to `.planning/`.

Requirements: INFRA-01, INFRA-02, INFRA-05, PROF-01, PROF-02, PROF-03, RX-03, CALL-01.

Not in this phase: matching, voice confirmation, schedule engine, real dose calls, Ask Nadi, dashboard adherence (Phases 2–3).

</domain>

<decisions>
## Implementation Decisions

### App layout & look
- **D-01:** **Split view.** On a laptop-width screen the caregiver pages (Setup, Dashboard) sit on the left and the patient's simulated phone sits on the right, always visible, so judges see the phone ring while they click through setup. On a narrow (phone-sized) screen it collapses to separate pages; the phone is reachable as its own page (e.g. `/phone`). The caregiver side stays mobile-first (PROF-01). — **Reversibility:** costly — every later page (confirmation in Phase 2, dashboard in Phase 3) is built inside this shell.
- **D-02:** **Warm and friendly look.** Warm accent on cream (e.g. a turmeric or saffron accent), rounded cards, body text 18px or larger, big tap targets. It should feel like a family companion, not a clinical tool.
- **D-03:** **The UI is English only.** All labels and buttons are in English. Nadi's *spoken* lines (and their on-screen captions) follow the patient profile language (English or Hindi). No UI translation toggle.
- **D-04:** **One mode badge with a popover.** A single "Demo mode" pill sits in the header. Tapping or clicking it opens a popover listing Vision, Speech-to-text, Text-to-speech and LLM, each marked live or demo (INFRA-02). The page title or header still reads "Nadi — demo mode" when any capability is demo (ROADMAP success criterion 1). Each capability turns live only when its key is present and non-empty.

### Simulated phone
- **D-05:** **A simple call card, not a drawn phone mock.** Incoming: a card that says "Nadi is calling…" with an Answer button (and a Decline). In call: a caption of what Nadi says, plus reply controls. No phone frame and no theatrical ringtone needed; a short ring sound is optional (Claude's discretion). Tapping Answer unlocks browser audio playback.
- **D-06:** **Demo voice comes from committed Bulbul mp3s.** A one-off script (e.g. `scripts/pregen_audio.py`) that the developer runs with their key pre-generates mp3s for fixed lines in English and Hindi. These are committed so no-key judges hear the real Sarvam voice. Any line without a committed mp3 falls back to browser `speechSynthesis` (voice filtered by `lang`, never a hardcoded voice name). Captions always show. When the TTS key is present, live Bulbul is used, with a disk cache.
- **D-07:** **The Phase 1 test line is plain:** "Hello, this is Nadi. This is a test call." (plus a Hindi equivalent when the profile language is Hindi), with an **[OK]** tap reply. This is purely a pipeline check; the real welcome and check-in scripts come in Phase 3.
- **D-08:** **Replies use tap buttons plus a hold-to-talk mic button.** Tap buttons always work. The mic button records via MediaRecorder (feature-detect webm, then ogg, then mp4, with a 15 s cap). In demo mode the recording is not transcribed and the app shows "voice reply received". With an STT key it may be sent to Saaras. Either way the app shows the reply as received (CALL-01, success criterion 4). This also exercises the browser mic path that the Saaras probe needs.

### Time travel
- **D-09:** **It lives in the header bar on every page.** The header shows the app clock in IST (e.g. "Fri 13:29 IST"), a "⏩ Next slot" button, and, when the clock is shifted, a visible offset tag (e.g. "+3h 12m") and a "Reset" link. It is always reachable mid-demo and always honest that the clock has moved.
- **D-10:** **It jumps to the next event only.** One button jumps to just past the next thing due. In Phase 1 that is the next meal slot from the saved profile's meal times (breakfast, lunch, dinner, bedtime). In later phases the same button lands on the next dose, re-call or call-back. There is no slot picker and no fixed-step buttons. After setting the offset, run `tick()` immediately instead of waiting for the 5 s heartbeat. The offset is persisted (it survives a restart).
- **D-11:** **Reset clears the clock and the demo data.** "Reset" sets the offset back to zero and clears call and reply records (the demo activity), so the demo can be rerun cleanly. The patient profile is kept. Later phases extend what is cleared (calls, adherence, alerts). Whether a confirmed prescription and schedule survive a reset is for Phase 2/3 to decide; the default leaning is to keep them.
- **D-12:** **With no profile or no call consent, the clock still moves but nothing rings.** Pressing time travel moves the clock, no call is placed, and a hint shows: "Save a patient profile with call consent to get calls." The consent rule applies from day 1 (PROF-03).

### Sample prescriptions & probes
- **D-13:** **Claude drafts the 3 sample prescription scripts; the user writes or prints them.** The planner or executor proposes 3 prescriptions of about 3 medicines each, using common Indian brands, chosen to exercise later hard cases:
  - a 1-0-1 / BD / HS mix
  - AC vs PC
  - an FDC that shares paracetamol with another medicine (duplicate caution)
  - one sound-alike pair
  - one SOS
  - one missing duration

  Rendering: one printed, one in neat handwriting, one messy. `drugs.csv`, `sound_alike.csv` and `shorthand.json` stubs are written to cover exactly these medicines. **The draft list must be produced early (first task or near it)** because the user has to create the images before the Document AI probe can run (STATE.md blocker). Only self-made content; never real patient prescriptions. — **Reversibility:** costly — fixtures, data stubs, demo audio and the Phase 4 eval all depend on the chosen medicines.
- **D-14:** **Fixtures are whatever the probe returns.** The demo fixtures are the real recorded Sarvam Document AI output, errors included. The voice confirmation loop (Phase 2) corrects mistakes, and that gives honest before/after numbers for the eval. If the API fails outright, try the fallback vision provider and record its output instead. No hand-correcting. If any fixture ever has to be hand-written, it must be labelled and not claimed as recorded output.
- **D-15:** **The sample viewer shows the photo next to medicine cards.** Three thumbnail tiles to pick from (Printed, Neat, Messy). The chosen one shows the photo (tap to zoom) next to one simple card per medicine: brand, strength, pattern, food, duration, each with a confidence indicator. This becomes the base for the Phase 2 confirmation screen. No raw-JSON view is needed in Phase 1.
- **D-16:** **The developer runs the probes from scripts; results go to `.planning/`.** Claude writes small scripts in `scripts/probes/` that read `SARVAM_API_KEY` from the environment. The key is never printed, never read into the conversation, and never committed. The user runs them. They write results (output shape, per-field confidence, latency, a go/fallback decision) to `.planning/phases/01-skeleton-demo-mode/01-PROBES.md`. The browser STT probe is a small `/probe` page the user opens on Chrome desktop, Android Chrome and iPhone Safari; it records audio and posts it to the server, which forwards it to Saaras. The Bulbul probe auditions 2–3 speakers each for en-IN and hi-IN, and the chosen speakers are pinned in config.

### Claude's Discretion
- What the call card does on Decline or no answer in Phase 1 (e.g. Decline ends the call; with no answer after about 30 s the call ends and is logged as "no answer").
- Whether there is a short ring sound, and the exact palette, fonts and spacing within the warm-and-friendly direction (D-02).
- The exact Hindi wording of the test line.
- How the phone gets the "ringing" event (the research recommends SSE with reconnect recovery).
- Profile form validation details (Indian 10-digit mobile format, required fields).

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Scope and requirements
- `nadi_gsd_brief.md` — the brief (v3), the source of truth for scope, demo-mode rules and the phase plan
- `.planning/PROJECT.md` — core value, constraints, Key Decisions table, Out of Scope
- `.planning/REQUIREMENTS.md` — INFRA-01/02/05, PROF-01/02/03, RX-03, CALL-01 text and traceability
- `.planning/ROADMAP.md` §Phase 1 — goal, 5 success criteria, "Also builds" list (SQLite volume, clock, ticker, provider interfaces, data stubs, `.gitignore` / `.dockerignore` / `.env.example` in the first commit)
- `.planning/STATE.md` — Phase 1 blockers (sample images early; unverified Document AI shape), YOLO mode for Phase 1 only

### Architecture and stack
- `.planning/research/SUMMARY.md` — build order; Phase 1 "Delivers" list; risk reconciliation (e.g. tick = 5 s, derived confidence)
- `.planning/research/ARCHITECTURE.md` — Pattern 1 (DB-driven tick with virtual clock and time travel), the provider/demo split, directory layout, the server-driven dialog turn shape (`say[]` with audio_url or speechSynthesis fallback)
- `.planning/research/STACK.md` — pinned versions, Sarvam endpoint contracts (Document AI async job, Saaras `keyterms`/`codemix`, Bulbul codecs and speakers), Compose and healthcheck gotchas, browser MediaRecorder format matrix
- `.planning/research/PITFALLS.md` — fresh-clone Compose failures, scheduler duplicates, demo drift / silent canned fallback
- `.claude/CLAUDE.md` — project instructions (stack table, What NOT to Use, the GSD workflow rule)

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- None yet. This is a greenfield repo (only `.gitignore`, `.claude/CLAUDE.md` and the planning docs are tracked).

### Established Patterns
- None in code yet. Phase 1 sets them: the provider Protocol plus demo implementation plus registry, the `Clock.now()` = real time + persisted offset, the single `IntervalTrigger(seconds=5)` tick with `max_instances=1` and `coalesce=True`, and the capability resolver that treats an empty string as "no key".

### Integration Points
- The `nadi-data` volume at `/code/data/runtime` (SQLite and the temporary photo). Reference data in `/data` is baked into the image, never put in the volume.
- `/health` (cheap, does not touch Sarvam) is used by the Python-based Compose healthcheck.
- `/api/capabilities` feeds the mode badge popover (D-04).

</code_context>

<specifics>
## Specific Ideas

- The test call line: "Hello, this is Nadi. This is a test call." → [OK].
- The header time-travel bar reads like `Nadi [Demo mode] | Fri 13:29 IST (+3h12m) [⏩ Next slot] [Reset]`.
- The sample viewer card reads like `Dolo 650 ● high — 1-0-1 PC 5 days`.
- The user is a vibe-coder building by voice with Wispr Flow: plans should be small, explained steps (PROJECT.md, user memory).

</specifics>

<deferred>
## Deferred Ideas

None. The discussion stayed within the phase scope. (A Hindi UI toggle and a realistic phone mock were offered and declined, not deferred.)

</deferred>

---

*Phase: 01-skeleton-demo-mode*
*Context gathered: 2026-11-27*
