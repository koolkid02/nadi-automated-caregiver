# Phase 2: Setup Flow - Context

**Gathered:** 2026-11-28
**Status:** Ready for planning

<domain>
## Phase Boundary

This phase builds the core value end to end. A caregiver supplies a prescription in one of two ways: a photo (live, with a Sarvam key) or one of the 3 samples (demo). Nadi extracts every medicine and matches each brand against `drugs.csv` with its generic ingredients. Nadi then reads each medicine aloud in English or Hindi. The caregiver confirms or corrects it by voice, typing or tap. Nadi never guesses on doubtful fields, cautions on duplicate ingredients, and produces a confirmed summary. The summary creates a deterministic IST dose schedule from the patient's meal times. The dashboard lists upcoming doses, and the photo is deleted.

Requirements: RX-01, RX-02, RX-04, RX-05, CONF-01–CONF-08, SCHED-01–SCHED-06, VOICE-01–VOICE-03, SAFE-02, DASH-02.

Not in this phase: dose calls, the welcome call, missed-dose escalation, Ask Nadi and alerts (Phase 3); the deck and eval numbers (Phase 4).

</domain>

<decisions>
## Implementation Decisions

### Read-back and confirmation pacing
- **D-01:** **One sentence per medicine, then ask.** Example: "Dolo 650, one tablet, morning and night, after food, for 5 days. Is that correct?" Doubtful fields (low confidence, unmatched, sound-alike) are not covered by that "correct?". They are asked separately as closed choices after the sentence ("500 or 650?"), and a bare "yes" cannot pass them (CONF-04).
- **D-02:** **Full list on screen with the current medicine highlighted.** The photo sits on one side and all medicine cards on the other. The card being read is highlighted, and its doubtful fields are visibly marked. The caregiver can tap any card to revisit it. This builds on the Phase 1 sample viewer (01-CONTEXT D-15) inside the split-view shell (01-CONTEXT D-01). On a narrow screen the photo stacks above the list.
- **D-03:** **Auto-advance after a confirm.** After "correct / haan / theek hai", Nadi says a short acknowledgement ("Got it") and moves straight on to the next medicine. Tapping a confirmed card reopens it for correction.
- **D-04:** **The caregiver can add a missed medicine and remove a wrong one.** "Add medicine" opens an empty card. The caregiver fills it by voice, typing or tap, then Nadi reads it back and it goes through the same confirmation rules. Each card has Remove. A manually added medicine is labelled as caregiver-entered, not extracted.

### Dose timing rules (schedule engine)
- **D-05:** **Before-food (AC) doses ring 30 min before the meal time.** After-food (PC) doses ring 30 min after the meal time, as PROJECT.md already decided. The schedule engine is deterministic and unit-tested (SCHED-06).
- **D-06:** **Standard frequency mapping:**
  - OD = breakfast
  - BD = breakfast + dinner
  - TDS = breakfast + lunch + dinner
  - QID = breakfast + lunch + dinner + bedtime
  - HS = bedtime
  - Positional codes (1-0-0, 0-1-0, 0-0-1, 1-0-1, 1-1-1) map literally to morning (breakfast) / afternoon (lunch) / night (dinner).
  - The caregiver can still correct the timing per medicine.
- **D-07:** **Food-independent medicines go into the after-food check-in.** These are medicines with no AC/PC instruction. They join the meal+30 check-in for their slot, so the patient gets one check-in per meal slot (SCHED-02). AC medicines for that meal have their own meal−30 call. The planner decides how the grouping data model shows this (per PROJECT.md: "one check-in per meal slot").
- **D-08:** **The schedule starts at the next upcoming slot today.** If the schedule is confirmed after lunch, the first dose is tonight's slot, and day 1 counts toward the duration. End dates are computed from that start. "Ongoing" has no end date (SCHED-04).

### Live photo path and failures
- **D-09:** **If vision fails, retry once, then offer to type.** This covers a Document AI error, a timeout, or no usable medicines. Nadi says it couldn't read the photo and offers two choices:
  - "Retake photo"
  - "Type the medicines", which opens empty cards (same flow as D-04) that Nadi reads back and confirms normally.

  No second vision API key is required. The `VisionProvider` interface stays, so a general vision LLM fallback can be added later behind config, but it is not built in this phase.
- **D-10:** **While Document AI works, show progress and have Nadi speak.** The photo is shown with a "Reading your prescription…" progress bar. Nadi says one line: "I'm reading the prescription, this takes about a minute." The job polls every 2–3 s, and a hard timeout at 90 s leads to the D-09 failure path.
- **D-11:** **Demo mode never fakes an extraction.** With no key, an upload shows "Reading new photos needs a Sarvam key — try one of the 3 sample prescriptions." `RecordedVisionProvider` only answers for the 3 samples (01-06), and never for an arbitrary image. The upload button stays visible in demo mode with this message.
- **D-12:** **The Document AI response shape is still unverified.** The user's Day-1 Document AI probe (01-07 Task 2, step 3) has not run yet. Phase 2 code must accept the shapes `app/samples.py` already normalises (array, flat, nested and dotted confidences) and fail cleanly into D-09 on anything else. When the probe runs, its GO/FALLBACK decision in `01-PROBES.md` may require a small adapter change. This is expected, not scope creep.

### Understanding answers
- **D-13:** **Deterministic phrase matching runs first. The Sarvam LLM runs second, and only with a key, before re-asking.**
  - If no phrase matches, the transcript is scrubbed by Presidio (SAFE-02) and sent to `sarvam-105b` with a strict JSON schema, reasoning off, temperature 0.1, and the closed intent/field enum.
  - The parsed result is validated against this prescription. For example, "500, not 650" must refer to a medicine and field that exist. The result is then read back for explicit confirmation (CONF-03).
  - If it is still unclear, or in demo mode, Nadi says "Sorry, I didn't catch that" and shows tap/type options.
  - Nadi never acts on a guess.
  - Wiring the LLM flips `config.WIRED["llm"]` to true. Vision flips to true once the live Document AI path is wired. See 01-REVIEW-FIX WR-03.
- **D-14:** **Hindi/Hinglish coverage is the core set, in both Devanagari and romanised script:**
  - yes/no: haan, ji, theek hai, sahi, nahi, galat
  - numbers: Hindi number words plus digits
  - times of day: subah, dopahar, shaam, raat
  - food: khane se pehle / khane ke baad
  - durations: "5 din", "ek hafta", "chalta rahega" = ongoing

  That is about 150 phrases in `data/phrases_hi.json` / `intents_hi.json`, with English equivalents. A tested eval set of utterances is required, because those numbers feed the Phase 4 deck.
- **D-15:** **Every correction is read back and needs an explicit yes (CONF-03).** No extra warning step is added for strength or dose changes beyond that read-back.

### Decisions after research (2026-11-28)
- **D-16:** **Demo uses hand-written fixtures, labelled.** Three fixtures are written from `data/samples/SAMPLE_SCRIPTS.md`, with a few deliberately doubtful fields so the closed-choice flow is exercised. Everywhere they surface, the app labels them "Hand-written fixture (not recorded output)". They are never claimed as Sarvam output. When the user runs the Document AI probe, the recorded fixtures replace them and the label goes away (per 01-CONTEXT D-14). — **Reversibility:** reversible — fixture files swap without code changes.
- **D-17:** **Before-food medicines keep their own call.** An AC dose rings at meal−30. After-food and food-independent doses ring at meal+30. A meal with both kinds therefore gets two calls. SCHED-02 is reworded to "grouped per meal slot" to match. Research recommendations adopted at Claude's discretion:
  - A timeout is terminal. Only fast failures get the one retry (D-09/D-10).
  - The bedtime slot ignores AC/PC.
  - Start dates are tracked per medicine.
  - Hindi caution and SOS lines are authored by Claude and labelled "not native-reviewed".

- **D-18:** **Clarifies D-09 against D-17.** The 90 s timeout is terminal and gets no retry. Every other vision failure gets exactly one automatic retry before the Retake / Type the medicines choice. That covers a fast API error, a result with no usable medicines (zero medicines or all-null brands) and an unknown response shape. This follows D-09's original wording.

### Claude's Discretion
- How the confirmation state machine is modelled (per-medicine states, doubtful-field queue), and the API shape.
- Which fields count as "doubtful". This means the confidence threshold, the rapidfuzz cutoff plus the margin over the runner-up, and always for `sound_alike.csv` pairs. The researcher and planner pick and test these.
- How the "Two medicines contain X" duplicate-ingredient caution is worded in Hindi. Content stays limited to the caution only (CONF-07).
- How the SOS one-time explanation is worded (SCHED-03), and where it appears (summary screen plus Nadi line).
- How dose times and end dates are shown on the summary and the dashboard upcoming-doses list (DASH-02).
- Whether a confirmed prescription survives the time-travel Reset. Default leaning, per 01-CONTEXT D-11: keep the prescription and schedule; Reset clears only calls and adherence.
- How the photo is deleted (RX-05). It is stored only in the volume until confirm, then deleted, and the deletion is verified by a test.

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Project scope and rules
- `.planning/PROJECT.md` — core value, constraints, Key Decisions (no free-form LLM answers to patients, deterministic schedule engine, after-food = meal+30, one check-in per meal slot)
- `.planning/REQUIREMENTS.md` — RX-01/02/04/05, CONF-01–08, SCHED-01–06, VOICE-01–03, SAFE-02, DASH-02
- `.planning/ROADMAP.md` § Phase 2 — goal and 5 success criteria
- `.claude/CLAUDE.md` — stack pins, Sarvam API specifics (Document AI job flow, Saaras `keyterms`, Bulbul, sarvam-105b strict JSON), Presidio registry setup, phonetic matching guidance

### Research
- `.planning/research/STACK.md`, `ARCHITECTURE.md`, `PITFALLS.md`, `FEATURES.md`, `SUMMARY.md` — Presidio IN_* recognizers disabled by default, metaphone candidate and rapidfuzz ranker, Document AI async job, browser audio formats

### Phase 1 outputs this phase builds on
- `.planning/phases/01-skeleton-demo-mode/01-CONTEXT.md` — D-01 split view, D-03 English UI with spoken lines in the profile language, D-06 committed Bulbul audio, D-08 hold-to-talk, D-14 fixtures are recorded output only, D-15 sample viewer
- `.planning/phases/01-skeleton-demo-mode/01-0{1..7}-SUMMARY.md` — what exists (provider registry, speech path, samples normaliser, reference-data loader, call bus)
- `.planning/phases/01-skeleton-demo-mode/01-REVIEW-FIX.md` — WR-01 host/origin middleware (ALLOWED_HOSTS for the tunnel), WR-03 `config.WIRED` honesty flags, WR-05/06 Sarvam error handling
- `.planning/phases/01-skeleton-demo-mode/01-PROBES.md` — Bulbul GO (bulbul:v3, priya/ritu, pace 0.9); Document AI and Saaras PENDING
- `.planning/phases/01-skeleton-demo-mode/01-VERIFICATION.md` — open Phase 1 gaps (sample photos and fixtures, probes)

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `app/providers/registry.py` `build_providers(settings, bus)`: the single live-versus-demo switch; Phase 2 adds the live vision and LLM adapters here.
- `app/providers/sarvam/docai.py` + `client.py`: Document AI submit/poll/fetch with array and flat schemas, ZIP fallback, retry rules (WR-06).
- `app/providers/sarvam/stt.py` (saaras:v4, codemix, keyterms ≤50×64) and `tts.py`; `app/speech.py` `resolve_audio_url` (committed mp3 → cache → live → browser voice).
- `app/samples.py` normaliser (array/flat/nested/dotted confidences) and `app/providers/demo_vision.py` `RecordedVisionProvider`.
- `app/refdata/loader.py`: validated loading of `drugs.csv`, `sound_alike.csv`, `shorthand.json`, `phrases_*.json`, `intents_*.json`, `warning_words.json` (Phase 1 stubs; Hindi marked "not native-reviewed").
- `app/web/js/recorder.js` (webm → ogg → mp4, 15 s cap, WR-07 guards), `samples.js` (photo plus cards, tap-to-zoom), `phone.js` audio queue.
- `app/clock.py` app clock with persisted offset; `app/calls/slots.py` meal-slot logic from Phase 1.

### Established Patterns
- Tests run in the image via `bash scripts/test.sh`. Smoke via `scripts/smoke.sh`. Fresh-clone proof via `scripts/fresh_clone_smoke.sh`.
- No wall-clock reads outside `app/clock.py`. textContent only (no innerHTML). Per-request SQLite connections. One uvicorn worker.
- Honesty: `config.WIRED` gates "live" labels. Recorded or hand-written provenance labels must never be blurred.

### Integration Points
- The setup page (`app/web/js/setup.js`, `#samples-section`) becomes the confirmation flow.
- The dashboard (`app/web/js/dashboard.js`) gains the upcoming-doses list.
- The schedule rows created here are consumed by Phase 3 dose calls (the tick and time travel "next event").

</code_context>

<specifics>
## Specific Ideas

- Example read-back: "Dolo 650, one tablet, morning and night, after food, for 5 days. Is that correct?"
- Example closed choice: "500 or 650?". A bare "yes" never passes it.
- Unsupported pattern line: "I can't schedule this — please ask your doctor or pharmacist" (weekly, tapering, insulin, drops, syrups). Never default these to daily.
- Duplicate-ingredient caution: "Two medicines contain paracetamol — please confirm with your doctor". No other advice.
- Unmatched brand: "I can't find that name". Never guessed.

</specifics>

<deferred>
## Deferred Ideas

- A general vision LLM fallback (second API key) behind `VisionProvider`: interface kept, not built in Phase 2 (D-09).
- An extra warning step for strength or dose changes: rejected for now; read-back plus explicit yes is enough (D-15).

</deferred>

---

*Phase: 02-setup-flow*
*Context gathered: 2026-11-28*
