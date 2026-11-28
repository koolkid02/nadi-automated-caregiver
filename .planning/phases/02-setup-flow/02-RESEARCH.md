# Phase 2: Setup Flow - Research

**Researched:** 2026-11-28
**Domain:** Deterministic voice-confirmation loop over an extracted prescription (state machine, closed-world matching, EN/HI utterance parsing, schedule engine, PII scrubbing) inside the existing FastAPI + vanilla-JS shell
**Confidence:** MEDIUM-HIGH (codebase facts and library behaviour verified by reading code and running probes in the Phase 1 image; live Sarvam response shapes remain unverified, see D-12)

<user_constraints>
## User Constraints (from CONTEXT.md)

### Locked Decisions

**Read-back and confirmation pacing**
- **D-01:** **One sentence per medicine, then ask.** Example: "Dolo 650, one tablet, morning and night, after food, for 5 days. Is that correct?" Doubtful fields (low confidence, unmatched, sound-alike) are not covered by that "correct?". They are asked separately as closed choices after the sentence ("500 or 650?"), and a bare "yes" cannot pass them (CONF-04).
- **D-02:** **Full list on screen with the current medicine highlighted.** The photo sits on one side and all medicine cards on the other. The card being read is highlighted, and its doubtful fields are visibly marked. The caregiver can tap any card to revisit it. This builds on the Phase 1 sample viewer (01-CONTEXT D-15) inside the split-view shell (01-CONTEXT D-01). On a narrow screen the photo stacks above the list.
- **D-03:** **Auto-advance after a confirm.** After "correct / haan / theek hai", Nadi says a short acknowledgement ("Got it") and moves straight on to the next medicine. Tapping a confirmed card reopens it for correction.
- **D-04:** **The caregiver can add a missed medicine and remove a wrong one.** "Add medicine" opens an empty card. The caregiver fills it by voice, typing or tap, then Nadi reads it back and it goes through the same confirmation rules. Each card has Remove. A manually added medicine is labelled as caregiver-entered, not extracted.

**Dose timing rules (schedule engine)**
- **D-05:** **Before-food (AC) doses ring 30 min before the meal time.** After-food (PC) doses ring 30 min after the meal time, as PROJECT.md already decided. The schedule engine is deterministic and unit-tested (SCHED-06).
- **D-06:** **Standard frequency mapping:**
  - OD = breakfast
  - BD = breakfast + dinner
  - TDS = breakfast + lunch + dinner
  - QID = breakfast + lunch + dinner + bedtime
  - HS = bedtime
  - Positional codes (1-0-0, 0-1-0, 0-0-1, 1-0-1, 1-1-1) map literally to morning (breakfast) / afternoon (lunch) / night (dinner).
  - The caregiver can still correct the timing per medicine.
- **D-07:** **Food-independent medicines go into the after-food check-in.** These are medicines with no AC/PC instruction. They join the meal+30 check-in for their slot, so the patient gets one check-in per meal slot (SCHED-02). AC medicines for that meal have their own meal-30 call. The planner decides how the grouping data model shows this (per PROJECT.md: "one check-in per meal slot").
- **D-08:** **The schedule starts at the next upcoming slot today.** If the schedule is confirmed after lunch, the first dose is tonight's slot, and day 1 counts toward the duration. End dates are computed from that start. "Ongoing" has no end date (SCHED-04).

**Live photo path and failures**
- **D-09:** **If vision fails, retry once, then offer to type.** This covers a Document AI error, a timeout, or no usable medicines. Nadi says it couldn't read the photo and offers two choices: "Retake photo" / "Type the medicines" (opens empty cards, same flow as D-04, read back and confirmed normally). No second vision API key is required. The `VisionProvider` interface stays, so a general vision LLM fallback can be added later behind config, but it is not built in this phase.
- **D-10:** **While Document AI works, show progress and have Nadi speak.** The photo is shown with a "Reading your prescription..." progress bar. Nadi says one line: "I'm reading the prescription, this takes about a minute." The job polls every 2-3 s, and a hard timeout at 90 s leads to the D-09 failure path.
- **D-11:** **Demo mode never fakes an extraction.** With no key, an upload shows "Reading new photos needs a Sarvam key - try one of the 3 sample prescriptions." `RecordedVisionProvider` only answers for the 3 samples (01-06), and never for an arbitrary image. The upload button stays visible in demo mode with this message.
- **D-12:** **The Document AI response shape is still unverified.** The user's Day-1 Document AI probe (01-07 Task 2, step 3) has not run yet. Phase 2 code must accept the shapes `app/samples.py` already normalises (array, flat, nested and dotted confidences) and fail cleanly into D-09 on anything else. When the probe runs, its GO/FALLBACK decision in `01-PROBES.md` may require a small adapter change. This is expected, not scope creep.

**Understanding answers**
- **D-13:** **Deterministic phrase matching runs first. The Sarvam LLM runs second, and only with a key, before re-asking.** If no phrase matches, the transcript is scrubbed by Presidio (SAFE-02) and sent to `sarvam-105b` with a strict JSON schema, reasoning off, temperature 0.1, and the closed intent/field enum. The parsed result is validated against this prescription (e.g. "500, not 650" must refer to a medicine and field that exist). The result is then read back for explicit confirmation (CONF-03). If it is still unclear, or in demo mode, Nadi says "Sorry, I didn't catch that" and shows tap/type options. Nadi never acts on a guess. Wiring the LLM flips `config.WIRED["llm"]` to true. Vision flips to true once the live Document AI path is wired. See 01-REVIEW-FIX WR-03.
- **D-14:** **Hindi/Hinglish coverage is the core set, in both Devanagari and romanised script:** yes/no (haan, ji, theek hai, sahi, nahi, galat); numbers (Hindi number words plus digits); times of day (subah, dopahar, shaam, raat); food (khane se pehle / khane ke baad); durations ("5 din", "ek hafta", "chalta rahega" = ongoing). About 150 phrases in `data/phrases_hi.json` / `intents_hi.json`, with English equivalents. A tested eval set of utterances is required, because those numbers feed the Phase 4 deck.
- **D-15:** **Every correction is read back and needs an explicit yes (CONF-03).** No extra warning step is added for strength or dose changes beyond that read-back.

### Claude's Discretion
- How the confirmation state machine is modelled (per-medicine states, doubtful-field queue), and the API shape.
- Which fields count as "doubtful". This means the confidence threshold, the rapidfuzz cutoff plus the margin over the runner-up, and always for `sound_alike.csv` pairs. The researcher and planner pick and test these.
- How the "Two medicines contain X" duplicate-ingredient caution is worded in Hindi. Content stays limited to the caution only (CONF-07).
- How the SOS one-time explanation is worded (SCHED-03), and where it appears (summary screen plus Nadi line).
- How dose times and end dates are shown on the summary and the dashboard upcoming-doses list (DASH-02).
- Whether a confirmed prescription survives the time-travel Reset. Default leaning, per 01-CONTEXT D-11: keep the prescription and schedule; Reset clears only calls and adherence.
- How the photo is deleted (RX-05). It is stored only in the volume until confirm, then deleted, and the deletion is verified by a test.

### Deferred Ideas (OUT OF SCOPE)
- A general vision LLM fallback (second API key) behind `VisionProvider`: interface kept, not built in Phase 2 (D-09).
- An extra warning step for strength or dose changes: rejected for now; read-back plus explicit yes is enough (D-15).
</user_constraints>

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| RX-01 | Upload/take a photo from a mobile browser | Photo lifecycle (Pillow prep, upload cap, uuid storage), `<input accept="image/*" capture>` UI |
| RX-02 | Extract each medicine with a confidence per field | Reuse `app/samples.py` normaliser via an `extraction.py` adapter; field model with confidence/source |
| RX-04 | Match brand to `drugs.csv`, show generics (incl. FDC); unmatched flagged | Matcher design (plain `fuzz.ratio` on base names, tiers, sound-alike), drugs.csv content scope |
| RX-05 | Photo deleted once schedule confirmed | Commit-then-unlink finalise, startup janitor, deletion test |
| CONF-01 | Read back each medicine aloud, one at a time, with photo alongside | Readback templates, Turn contract, UI split view |
| CONF-02 | Confirm or correct by voice ("500, not 650", "afternoon also", "5 days") | Deterministic utterance parser, correction ops, current-value disambiguation |
| CONF-03 | Read back again after every correction | `pending` edit model: tentative apply, read-back, explicit yes or revert |
| CONF-04 | Low-confidence/unmatched/sound-alike asked as closed choice, no bare "yes" | Doubt policy + `awaiting.kind="field"` that rejects yes |
| CONF-05 | Missing duration asked, "ongoing" allowed | `awaiting.kind="duration"`, SOS exempt |
| CONF-06 | Type or tap any answer | `choice` (tap) and `edit` (typed form) inputs share the validators |
| CONF-07 | Duplicate-ingredient caution only | `ingredients.py` canonical keys, spoken once, no advice |
| CONF-08 | Summary of all medicines, confirm to create schedule | Summary state, finalise transaction |
| SCHED-01 | Patterns map to dose times from meal times, in IST | Pure engine + hand-written table (verified prototype) |
| SCHED-02 | Grouped per meal slot | `Ring(day, meal, phase)` grouping, D-07 two-ring model |
| SCHED-03 | SOS: no reminder, explained once | `is_sos`, `sos_explained` flag, summary line |
| SCHED-04 | Stops on end date; ongoing = none | Per-medicine start/end date rules, inclusive |
| SCHED-05 | Unsupported patterns flagged, never daily | `classify()` with reasons, derived every change |
| SCHED-06 | Table-driven tests incl. UTC container clock | Expectation table below; `time.tzset()` test |
| VOICE-01 | English + Hindi speech | `Say` + `providers.tts.audio_url`, pregen extension |
| VOICE-02 | Understands EN/HI/Hinglish (Saaras codemix + keyterms) | `answer-voice` endpoint reusing `providers.stt`, keyterms = matched brands |
| VOICE-03 | Hold-to-talk, 15 s cap | `recorder.js` reuse; copy the WR-07 guards pinned by tests |
| SAFE-02 | Aadhaar, PAN, ABHA, mobile, patient name removed before external LLM | Presidio registry (verified), `ScrubbedLLM` choke point |
| DASH-02 | Caregiver sees upcoming doses | `GET /api/schedule/upcoming`, dashboard card |
</phase_requirements>

## Summary

Phase 1 left a clean substrate: one live-versus-demo switch (`build_providers`), a Document AI adapter that already tolerates four confidence shapes, a server-driven `Say`/`TurnOut` turn contract, an app clock that is the only wall-clock reader, IST slot math, committed Bulbul audio lookup, and a hold-to-talk recorder. Phase 2 is almost entirely **new pure logic on top of that substrate**: a per-prescription confirmation reducer, a deterministic EN/HI utterance parser, a closed-world brand matcher, a schedule engine, and a PII choke point in front of the LLM. All the pure pieces can be built and tested in the image without any API key, which is the right shape for a one-day phase.

Three facts in the repo change how the phase must be planned. (1) **There are no sample photos and no fixtures** (`data/samples/` holds only a README-style script and a printable HTML; `data/samples/fixtures/` does not exist), so the demo-mode flow has no extraction input at all until hand-written (labelled) or recorded fixtures exist. This is a Wave 0 deliverable, not an afterthought. (2) The Phase 1 tests **pin source text** of `phone.js`/`probe.js` hold-to-talk guards and pin `WIRED` values, so refactoring `phone.js` is a trap and flipping `WIRED` requires updating named tests. (3) Several requirement texts disagree slightly with locked decisions (SCHED-02 "one check-in" vs D-07 two rings; D-09 "retry once" vs D-10 "hard 90 s"); the research below resolves each with a recommendation and flags it in Open Questions.

I verified the risky technical bets by running probes inside the existing Phase 1 image (no Sarvam calls): the Presidio India registry with the no-op NLP engine detects Aadhaar (valid checksum), PAN, ABHA and mobile in about a millisecond; plain `fuzz.ratio` on normalised base names separates `Pan`/`Pan-D`, `Zerodol P`/`Zerodol SP`, `Glycomet`/`Glucobay` correctly where WRatio would not; a naive Unicode normaliser **silently deletes Devanagari vowel signs** (so "नहीं" becomes "नह"); and a `datetime.combine(..., tzinfo=IST)` schedule engine gives identical rings under UTC, IST, Kiritimati and Los Angeles system timezones.

**Primary recommendation:** Build tap-only end to end first (pure model + reducer + schedule engine + API + UI, English), then layer the text/voice parser, Hindi, LLM fallback and live upload on the same `apply_answer` interface. Store the confirmation session as one versioned JSON document per prescription, keep `drugs.csv` as the single closed world (one row per pack strength), and compute rings lazily with a pure function instead of materialising future dose rows.

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Photo capture/upload (RX-01) | Browser (file input + camera) | API (validate, resize, store) | Browser picks the file; server owns validation, EXIF strip, deletion |
| Vision extraction job (RX-02) | API (background asyncio task) | Browser (polls progress) | Key and Sarvam call stay server-side; browser only polls `GET /api/rx/{id}` |
| Brand matching, ingredients, doubt policy | API (pure modules) | Data files | Deterministic, unit-tested, must be identical in demo and live |
| Confirmation state machine | API (pure reducer + SQLite session) | Browser (renders `view`, never decides what to say) | Same rule as Phase 1: server owns the dialog (ARCHITECTURE Pattern 2) |
| Utterance understanding (CONF-02) | API (parser; LLM fallback behind scrubber) | Browser (typed/tap inputs bypass parser) | One parser for voice, typed text; taps are structured and need no parsing |
| Speech in (VOICE-02) | Browser records, API calls `providers.stt` | Sarvam Saaras | Audio held in memory only, as Phase 1 `reply-voice` does |
| Speech out (VOICE-01) | API fills `Say.audio_url` | Browser plays (mp3 else browser voice) | Existing `resolve_audio_url` order |
| Schedule engine (SCHED-*) | API (pure functions, IST) | SQLite (`medicines`) | Dose timing is highest-harm; no clock reads inside, `now` passed in |
| Upcoming doses (DASH-02) | API (`events` computed lazily) | Browser (dashboard card) | No materialised future rows to go stale |
| PII scrub (SAFE-02) | API (`ScrubbedLLM`) | Presidio | Structural choke point so a caller cannot reach an unscrubbed LLM |
| Photo deletion (RX-05) | API (commit, then unlink) + startup janitor | Docker volume | Photo lives only in `data/runtime/uploads/` |

## Standard Stack

**No new packages in this phase.** Everything below is already pinned in `requirements.txt` and imported in the Dockerfile build smoke test. [VERIFIED: requirements.txt, Dockerfile `RUN python -c "import fastapi, uvicorn, apscheduler, httpx, pydantic_settings, PIL, rapidfuzz, jellyfish, presidio_analyzer; ..."`]

### Core
| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| rapidfuzz | 3.14.6 | Brand matching ranker (`fuzz.ratio`, `process.extract`) and spelling-variant tolerance for number words | Pinned; WRatio rejected (see matcher) [VERIFIED: requirements.txt] |
| jellyfish | 1.3.0 | `metaphone()` candidate generator for STT-style spellings | Pinned; verified `Glycomet`/`Glucomet` share code `KLKMT` [VERIFIED: probe in nadi image] |
| presidio-analyzer | 2.2.366 | PII detection with `NoOpNlpEngine` (no spaCy model) | Pinned; no-op engine verified [VERIFIED: probe in nadi image] |
| Pillow | 13.0.0 | EXIF transpose, resize, JPEG re-encode (strips EXIF/GPS) | Pinned; behaviour verified [VERIFIED: probe in nadi image] |
| httpx | 0.29.0 | Sarvam chat completions (new `llm.py`), reuses `SarvamClient` | Existing client |
| pydantic | 2.14.4 | Session model, strict LLM output validation | Existing |
| APScheduler | 3.11.3 | Untouched; Phase 3 consumes rings | Existing |

### Supporting
| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| pytest / pytest-asyncio | 9.2.0 / 1.5.0 | Table-driven tests, eval set | Always; run via `bash scripts/test.sh` |
| tzdata | 2026.6 | IST zone in slim image | Already required by `app/clock.py` |

### Alternatives Considered
| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| JSON session document | Normalised `medicine_fields` tables | Tables are cleaner for queries but cost a day of migrations; session JSON is debuggable by reading one row and fits "derive state from data + one `awaiting`" |
| Lazy ring computation | Materialised `dose_groups` rows at confirm | Materialising needs a horizon for "ongoing" and goes stale when meal times change; Phase 3 can materialise a group only when it actually calls |
| rapidfuzz `ratio` | `WRatio`, `partial_ratio` | They score subsets ~100 ("Pan" vs "Pan-D"); rejected per PITFALLS P3 and the probe |
| LLM for all parsing | Deterministic parser first | Locked by D-13; also the only way to get honest deterministic-versus-LLM numbers for the deck |

**Installation:** none (`pip install` unchanged).

## Package Legitimacy Audit

No external packages are added in Phase 2, so there is nothing to gate. All libraries used are the Phase 1 pins above, installed in the Phase 1 image and import-checked at build time.

| Package | Registry | Age | Downloads | Source Repo | Verdict | Disposition |
|---------|----------|-----|-----------|-------------|---------|-------------|
| (none new) | - | - | - | - | - | n/a |

**Packages removed due to [SLOP] verdict:** none
**Packages flagged as suspicious [SUS]:** none

If the plan wants HEIC support it would need `pillow-heif`; **do not add it** (new dependency, new build risk). Handle HEIC by rejecting with "Please use a JPEG or PNG photo" (the probe shows Pillow rejects unreadable bytes cleanly).

## Existing Code Map: what Phase 2 reuses and where new code goes

| Existing asset | What it gives Phase 2 | How to use / caution |
|----------------|----------------------|----------------------|
| `app/providers/registry.py` `build_providers` | The only live-vs-demo switch. Live branch currently sets `llm=NullLLM()` | Replace with `ScrubbedLLM(SarvamLLM(settings), scrubber)`; never construct the LLM elsewhere [VERIFIED: app/providers/registry.py] |
| `app/providers/base.py` `LLMProvider` | `async def classify_json(self, *, system: str, text: str, schema: dict[str, Any]) -> dict[str, Any]` | Add an optional `redact: Sequence[str] = ()` kwarg to Protocol, `NullLLM`, `SarvamLLM` and `ScrubbedLLM` [VERIFIED: app/providers/base.py:39-43 region, LLMProvider block] |
| `app/providers/sarvam/docai.py` `run_extract` | Submit/poll/fetch, `timeout_seconds: float = 90`, flat/array/zip fallbacks, errors as `ExtractOutcome(status="error")` | `SarvamVisionProvider.extract` already wraps it and raises `SarvamError` on error; it blocks until done, so call it from a background task [VERIFIED: app/providers/sarvam/docai.py, app/providers/sarvam/adapters.py] |
| `app/providers/sarvam/client.py` `SarvamClient.request` | Retry once on 429 (5xx too unless `retry_server_errors=False`), `SarvamError(status, code, message)` | The chat call needs an extra `Authorization: Bearer` header: pass `headers={...}` per request; the client only sets `api-subscription-key` by default [VERIFIED: app/providers/sarvam/client.py] |
| `app/providers/sarvam/stt.py` `SarvamSTT` | `mode="codemix"`, `keyterms` list validated 50 x 64 | Adapter `SarvamSTTProvider.transcribe(... keyterms=...)` already exists [VERIFIED: app/providers/sarvam/stt.py, adapters.py] |
| `app/samples.py` | `FIELDS`, `FieldView`, `MedicineCard`, `normalize_fixture`, `_result_body`, `_is_flat`, `_confidence_for`, `HIGH_AT = 0.8`, `MEDIUM_AT = 0.5` | Do not duplicate. Promote `_cards` to a public `cards_from_response(response)` (it already detects the flat schema by `m1_*` keys, not only by provenance) and build `Medicine` objects from `FieldView.value` + `.confidence`. Tests in `tests/test_samples.py` cover it [VERIFIED: app/samples.py:31-47] |
| `app/providers/demo_vision.py` `RecordedVisionProvider` | Returns `fixture["response"]` for a sample id or exact image sha256; raises `NotASampleError` otherwise; `_usable_fixture` does not check provenance kind, so hand-written fixtures work | Gives D-11 for free [VERIFIED: app/providers/demo_vision.py] |
| `app/refdata/loader.py` | Validated load of drugs/sound_alike/shorthand/phrases/intents/warning_words. `DRUG_COLUMNS = ("brand", "generic_ingredients", "strength", "form", "patient_purpose", "sensitivity", "source", "verified_by")`; phrase ids must match across `en`/`hi`; phrases must be non-empty strings; `ReferenceData` is a frozen dataclass | Adding `lexicon.json` means a loader change + `ReferenceData` field; update `tests/test_refdata.py`/`test_data_stubs.py` expectations (the Phase 1 stub assertions will fail on expanded data) [VERIFIED: app/refdata/loader.py:19-30] |
| `app/speech.py` `resolve_audio_url`, `app/voice.py` `speech_key` | Order: committed mp3, cached mp3, live synth, else None; key = sha256 of `model|speaker|lang_code|pace|text` | Read-back lines with brand names are unseen text: committed audio exists only if the pregen script renders them (see Data section) |
| `app/calls/turns.py` `Say`, `TurnOut` | `Say(text, lang, audio_url, phrase_id)`; server-driven turn contract | Reuse `Say`; define a separate `RxTurn` (do not overload call `TurnOut`) |
| `app/api/calls.py` `_voiced`, `reply_voice` | Pattern: Content-Length required (411), 2 MB cap, `EXT_BY_MIME`, audio never stored, STT failure never fatal | Copy the pattern for `/api/rx/{id}/answer-voice`; import `EXT_BY_MIME`, `MAX_BODY_BYTES`, `MAX_AUDIO_BYTES` from `app/api/probe.py` as `calls.py` does [VERIFIED: app/api/calls.py, app/api/probe.py] |
| `app/clock.py` | `Clock.now()` aware UTC, `IST`, `format_ist` | The engine takes `now` as an argument; only API handlers call `request.app.state.clock.now()` |
| `app/calls/slots.py` | `MEAL_LABELS = ("breakfast", "lunch", "dinner", "bedtime")`, `DEFAULT_MEAL_TIMES`, `_parse_hhmm`, builds with `datetime.combine(day, time(h, m), tzinfo=IST)` | Reuse `MEAL_LABELS` and `_parse_hhmm` (make it public) in the engine [VERIFIED: app/calls/slots.py] |
| `app/db/connection.py` + `schema.sql` | `connect()` per request (WAL, FK on), idempotent `executescript` | Add `prescriptions` and `medicines` tables with `CREATE TABLE IF NOT EXISTS`; bump nothing else |
| `app/security.py` `HostOriginGuard` | Host allow-list and same-origin writes | New POST routes are covered automatically |
| `app/web/js/recorder.js` | `startRecording({maxMs:15000, onTick})`, `canRecord()` | Reuse as is |
| `app/web/js/phone.js` | Private `speak`, `playUrl`, `unlockAudio`, hold-to-talk | **Do not refactor.** `tests/test_pages.py` asserts exact source text in `phone.js` and `probe.js` (`let starting = false;`, `recording \|\| sending) return;`, `} finally {\n      starting = false;`). Create `voice_io.js` for the setup page with the same guard text and add `"setup"`/`"confirm"` to that parametrised test [VERIFIED: tests/test_pages.py] |
| `app/web/js/setup.js`, `samples.js` | Profile form mounts `#samples-section`; `samples.js` renders tiles + photo + cards from `/api/samples/{id}` | Keep `samples.js` as the tile picker; `select()` now calls `POST /api/rx/sample/{id}` and hands the session to the new confirmation component. Keep `textContent`-only rule |
| `app/web/js/dashboard.js` | `card()`, `kv()`, `node()` helpers, SSE refresh | Add an "Upcoming doses" card |
| `app/config.py` `WIRED` | `WIRED = {"vision": False, "stt": True, "tts": True, "llm": False}` | Flip `vision` and `llm` to `True` when wired and **update the tests that pin them** (`test_capabilities.py`, `test_pages.py`, `test_providers.py` per 01-REVIEW-FIX WR-03) [VERIFIED: app/config.py:59] |

### Recommended Project Structure

```
app/
  rx/                      # prescription domain: pure except store.py
    model.py               # Pydantic: Session, Medicine, FieldState, Awaiting, RxTurn, Input
    extraction.py          # vision response -> list[Medicine] (reuses app.samples)
    shorthand.py           # parse_pattern / parse_food / parse_duration (reads shorthand.json)
    matcher.py             # normalise, split base/strength, tiers, sound-alike
    ingredients.py         # canonical ingredient keys, duplicate detection
    classify.py            # unsupported reasons + doubtful fields (pure)
    utterance.py           # normalise(), number words, intent + slot parser
    machine.py             # reducer: apply_input(session, input, ctx) -> (session, turn)
    readback.py            # sentence templates per language
    store.py               # SQLite: prescriptions, medicines; photo lifecycle; janitor
    vision_job.py          # background extraction task + retry/timeout policy
  schedule/
    engine.py              # pure: rings_for, start/end dates, rings_between, group_rings
  privacy.py               # Presidio registry, scrub(), ScrubbedLLM
  providers/sarvam/llm.py  # SarvamLLM.classify_json
  api/rx.py                # /api/rx/*  (auto-discovered router)
  api/schedule.py          # /api/schedule/upcoming
  web/js/confirm.js        # confirmation component (split view, cards, buttons, summary)
  web/js/voice_io.js       # speak() + holdToTalk() for the setup page (copy of phone.js guards)
  web/js/upcoming.js       # dashboard upcoming card
data/
  drugs.csv (expand)  sound_alike.csv (expand)  lexicon.json (new)
  phrases_en.json phrases_hi.json (expand)  intents_en.json intents_hi.json (expand)
  samples/fixtures/{printed,neat,messy}.json   (hand-written, labelled, see Open Question 1)
  eval/setup_utterances.json                   (labelled eval set, new)
tests/
  test_schedule_engine.py  test_matcher.py  test_utterance_eval.py  test_machine.py
  test_privacy.py  test_rx_api.py  test_photo_lifecycle.py  test_vision_job.py
```

### System Architecture Diagram

```
 Caregiver browser
 ┌───────────────────────────────────────────────────────────────────────────┐
 │ setup page: photo | medicine cards | Nadi line | [tap options] [type] [mic] │
 └──┬───────────────┬───────────────────────────────┬────────────────────────┘
    │ upload        │ pick sample                   │ answer: choice | text | edit | voice(blob)
    ▼               ▼                               ▼
 POST /api/rx/upload   POST /api/rx/sample/{id}   POST /api/rx/{id}/answer[-voice]
    │ size/type check,   │ copy sample jpg ->        │ (voice) providers.stt ──► text
    │ Pillow prep, uuid  │ uploads/<uuid>.jpg        │          (NoSTT in demo -> "type or tap")
    ▼                    ▼                           ▼
 prescriptions row (status=extracting)         utterance.parse(text, awaiting, medicine)
    │ background task (vision_job)                   │ no phrase hit? ──► ScrubbedLLM (live only)
    ▼                                                │       Presidio scrub ► sarvam-105b strict JSON
 providers.vision.extract(...)                       │       ► validate vs this Rx ► proposal
    │ live: Document AI job (poll 2.5 s, 90 s cap)   ▼
    │ demo: RecordedVisionProvider (3 samples only)  machine.apply_input(session, Input) ─ pure
    ▼                                                │  confirm / correct (pending edit) / choose / add / remove / reopen
 extraction.to_medicines()  ──► matcher ──► classify (doubtful? unsupported?) ──► session_json
    │                                                │
    ▼                                                ▼
 GET /api/rx/{id}  (poll)  ◄───────────── RxTurn{ view, say[], awaiting, options[], quick_replies }
    │                                                │  say[] -> tts.audio_url (committed | cache | live | none)
    ▼                                                ▼
 UI renders view; plays say[]          all confirmed ► duplicate caution ► summary ► POST /api/rx/{id}/confirm
                                                                                   │
                       finalise txn: assert invariants, write medicines, start/end dates,
                       supersede old Rx, COMMIT, then unlink photo (RX-05)
                                                                                   ▼
                       schedule.engine (pure) ──► GET /api/schedule/upcoming ──► dashboard card (DASH-02)
                                              └──► Phase 3 tick / time travel reads the same rings
```

### Pattern 1: One versioned session document, one pure reducer

**What:** `prescriptions.session_json` holds a Pydantic `Session` (medicines, cursor, `awaiting`, `sos_explained`, `dup_cautioned`, `version`). The only way to change it is `apply_input(session, input, ctx) -> (session, RxTurn)`, a pure function (no I/O, no clock). The API handler loads, calls the reducer, and saves under `BEGIN IMMEDIATE` with an optimistic `version` check (409 on mismatch). Never hold the write transaction across an `await` (the LLM call happens between load and save). [CITED: .planning/research/ARCHITECTURE.md "Anti-Pattern 6" and the repo rule "no transaction held across an await" in app/calls/orchestrator.py docstring]

**State model (recommended):**

| `awaiting.kind` | Meaning | Accepts | Rejects |
|-----------------|---------|---------|---------|
| `confirm` | Medicine read-back asked "Is that correct?" | yes, no, correction ops, repeat, remove | - |
| `field` | Closed choice for one doubtful field, with `options` | choice tap, option text/number/ordinal | **bare yes** (re-ask), anything outside `options` |
| `duration` | Missing duration | integer days, "ongoing" synonyms | bare yes |
| `brand_free` | Brand unmatched, no candidates | typed/spoken brand (re-runs matcher) | - |
| `confirm_correction` | LLM-proposed edit awaiting explicit yes | yes, no | everything else re-asks |
| `dup_ack` (optional) | Duplicate caution spoken once | any | - |
| `summary` | Final summary | confirm button, "yes/haan", "no" back to list | - |
| `add_medicine` | Empty caregiver-entered card being filled | field fills via voice/typing/tap | - |

**Per-medicine flow (resolves D-01 against PITFALLS P1 "never speak a guess as fact"):**

1. Compute `doubtful_fields(med)` (policy below). If none: say the full sentence + "Is that correct?" -> `confirm`.
2. If some: say the sentence **with doubtful fields left out**, then immediately ask the first doubtful field as a closed choice (`field`). After all are resolved, read the **complete** sentence + "Is that correct?" -> `confirm`. A bare "yes" at the closed-choice step re-asks ("Please say 500 or 650").
3. `confirm` + yes -> `status=confirmed`, "Got it", auto-advance to the first non-confirmed medicine (D-03). Tapping a confirmed card sets it back to `confirm` and moves the cursor; after it is re-confirmed the cursor returns to the first non-confirmed medicine.
4. When no medicine is pending: duplicate caution (once), SOS explanation (once, if any SOS), then `summary`.

**Corrections are pending edits, not silent mutations (CONF-03, D-15):** a recognised correction applies tentatively, stores `pending = {field: previous_value}`, and re-reads the medicine. "Yes" clears `pending` and confirms; "no" reverts the pending fields and re-reads the original. The LLM path uses the identical mechanism, so an LLM-parsed edit can never reach a confirmed medicine without the read-back and an explicit yes (D-13/D-15).

**Per-field record:** `{value, confidence | null, source: vision|match|caregiver_voice|caregiver_text|caregiver_tap|llm, status: ok|needs_choice|unresolved, confirmed_via: restated|yes|null}`. Keep `original` (the extracted values) next to the final values. This is not PII and is what Phase 4 EVAL-01 ("accuracy before and after voice confirmation") needs; the raw provider response itself can be dropped at finalise.

### Pattern 2: Doubtful-field policy (pure `classify.py`)

A field is **doubtful** (asked as a closed choice, never covered by a bare "yes") when any of:

| Field | Doubtful when |
|-------|---------------|
| brand | match tier is not `exact`; brand is in any `sound_alike.csv` pair (either side); match margin over runner-up < 8; unmatched ("I can't find that name") |
| strength | missing; vision confidence given and `< 0.8`; not in the allowed strengths for the matched brand family (`drugs.csv` rows sharing the base name); multiple allowed strengths and the extracted one disagrees with the brand text |
| form | missing, or not in `{tablet, capsule}` (other forms are unsupported, below) |
| pattern | missing; does not parse (-> unsupported unless correctable); vision confidence `< 0.8` |
| food | missing is **not** doubtful (means no instruction); vision confidence `< 0.8` when a value is present |
| dose_count | missing for a letter code (default 1 is a guess: ask); positional pattern supplies it per slot |
| duration_days | missing and not SOS and not unsupported -> asked (CONF-05), not "doubtful" |

Confidence `None` ("confidence not given", the label `samples.js` already shows) does **not** by itself make a field doubtful, because D-12 says the live shape is unverified and an absent confidence would otherwise turn 7 fields x N medicines into closed-choice questions. The deterministic checks above carry the weight (PITFALLS P2: "Do not trust model confidence alone"), and **every medicine is still read back** regardless. Thresholds: reuse `HIGH_AT = 0.8` from `app/samples.py` so the card colour and the policy agree. [VERIFIED: app/samples.py:46-47] The 0.8 cut is [ASSUMED]; tune it on the first recorded fixtures.

### Pattern 3: Brand matcher (plain ratio on base names; verified)

Normalise -> split base and numbers -> `fuzz.ratio` against the set of base keys.

Rules (all verified on a 50-brand probe in the nadi image):
- `norm`: casefold, split letter/digit boundaries (`Dolo650` -> `dolo 650`), drop `tab/tablet/cap/capsule/t/mg/mcg/ml/iu`, strip punctuation. Base = tokens that are not pure numbers; numbers = strength candidates. Also **drop number words** from the brand text before matching ("pan forty" scored 57 against `pan d` otherwise).
- Tiers on the base key:
  - `exact`: ratio == 100 **and** margin >= 8 over the runner-up key. (`pan` 100 vs `pan d` 75 passes; `zerodol p` 100 vs `zerodol sp` 95 does **not**, which correctly forces a confirm because OCR dropping the "S" is a real error.)
  - `near`: 80 <= ratio < 100, or metaphone-equal with ratio >= 70 (never auto-accept). Candidates = keys within 10 points of the best, max 3 -> closed choice.
  - `none`: best < 80 and no metaphone-equal -> "I can't find that name". No suggestion is offered (CONTEXT specifics: never guessed); the caregiver types or says the brand (`brand_free`).
- Always confirm when the matched brand appears in `sound_alike.csv` (both `sound_alike` and `subset_name` kinds). Closed choice = the pair.
- Strength set for a family = numbers parsed from each row's `brand` and `strength`. One row in the family and the strength field missing -> fill from the row with `source=match` (still read back). Several rows -> doubtful, closed choice of the family strengths (this is how "500 or 650?" arises: **`drugs.csv` needs both `Dolo 500` and `Dolo 650`**).
- Phonetics are a candidate generator only. Short codes collide (`Dolo`/`Dulo` both `TL`; `telma`/`telma h` both `TLM`), so equality never promotes above `near`.

| Probe input | base | Top scores | Result |
|-------------|------|-----------|--------|
| `Dolo650`, `T. Dolo 650`, `Tab Dolo` | `dolo` | 100 vs 55 | exact |
| `Pan 40` | `pan` | 100 vs `pan d` 75 | exact (+ sound-alike confirm) |
| `Pan-D` | `pan d` | 100 vs 75 | exact (+ sound-alike confirm) |
| `Zerodol-P` | `zerodol p` | 100 vs `zerodol sp` 95 | near (margin 5) |
| `Zerodol` | `zerodol` | 88 / 82 | near, closed choice |
| `Glucomet 500` | `glucomet` | `glycomet` 88 | near |
| `Dulo 650` | `dulo` | `dolo` 75 | none (below 80) |
| `Telmi 40` | `telmi` | `telma` 80 | near (boundary) |
| `Telmisartan`, `Metformin`, `Amlodipine` (generic names) | - | <= 67 | none |
| `Zyrtec`, `Lipitor`, `xyz` (not in list) | - | <= 50 | none |

[VERIFIED: probe in nadi image, scratchpad match_probe.py]. A generic name written on the prescription is **unmatched** by design; do not invent a generic-to-brand resolver. Build a negative set (15 non-list brands + sound-alike pairs + suffix variants) asserting none auto-accept (PITFALLS P3; also EVAL-03 in Phase 4).

### Pattern 4: Utterance parser (deterministic first, EN + HI + Hinglish, both scripts)

One function `parse(text, ctx) -> Parsed` where `ctx` carries `awaiting`, the current medicine, and the closed options. Used for typed text and STT output alike; taps and typed-edit form fields skip it and call validators directly (CONF-06).

Pipeline: `normalise` -> negation-first yes/no -> correction grammar -> closed-set slot fill -> else `unclear`.

Rules that matter:
- **Normalise with a Unicode-category filter, not `\w`.** `re.sub(r"[^\w\s...]")` deletes Devanagari vowel signs and virama because combining marks are not `\w`: the probe turned "नहीं" into "नह" and "हाँ" into nothing, so every Devanagari yes/no silently failed. Keep categories `L`, `M`, `N`, plus `-`, `.`, `/`. Map Devanagari digits to ASCII and unify chandrabindu (`ँ`) with anusvara (`ं`) before matching. [VERIFIED: probe in nadi image]
- **Negation wins.** Any of `no, not, nahi, nahin, नहीं, नही, galat, गलत, wrong, incorrect, mat` makes "theek nahi hai", "sahi nahi", "ji nahi" a **deny**, never a yes. A pure yes needs a yes-token and no negation.
- **"500, not 650" disambiguates by the current value, not by word order.** English "500, not 650" means 500; Hindi "paanch sau nahi, chhe sau pachaas" is naturally "not 500, 650". With two numbers and a negation, the number equal to the field's current value is the wrong one; the other is the new value; if neither (or both) equal it, return `ambiguous` and ask the closed choice. One number plus a negation equal to the current value ("not 650") is a deny, not a set. [VERIFIED: probe, 10 cases]
- **Number words:** digits, English 0-100 words, Hindi words (both scripts) with `sau` composition (`paanch sau` = 500, `chhe sau pachaas` = 650). Romanised Hindi spelling varies wildly (`pachaas`, `chaalis`, `pandra`): match tokens to the lexicon with `fuzz.ratio >= 88` (verified: `pachaas`->`pachas` 92, `chaalis`->`chalis` 92, `pandra`->`pandrah` 92). Unknown spellings fall to `unclear` or a closed choice, never a guess. Also half/one-and-a-half (`aadha`, `aadhi`, `dedh`) for dose count only.
- **Slots:** breakfast/morning/subah/सुबह; lunch/afternoon/noon/dopahar/दोपहर; dinner/night/evening/shaam/raat/रात; bedtime/"sone se pehle"/"at bedtime". `also`/`bhi` -> `add_slot`; `only`/`sirf`/`bas` or an answer to a "when?" question -> `set_slots`. Ask-state decides which op, not the words alone.
- **Duration:** `N days|din|दिन`, `N weeks|hafte` (x7), `N months|mahine` (x30, [ASSUMED] documented), `ongoing|continue|chalta rahega|hamesha|lifelong` -> ongoing.
- **Food:** `before food|khane se pehle|khali pet|empty stomach` -> AC; `after food|khane ke baad|khane ke bad` -> PC.
- **Dose count:** `one|ek|1`, `half|aadha`, `two|do|2`, with the form noun ignored.
- **Remove / repeat:** `remove|delete|hatao|ye nahi hai` as an explicit remove only in `confirm` state; `repeat|phir se|dobara|again` -> re-read.
- Parse **both** lexicons whatever the profile language is: Hindi speakers code-mix, and STT in `codemix` mode returns Latin for English words. Whether Saaras returns digits or number words for spoken numbers is unknown, so handle both.

**Closed-choice answers:** accepted forms for `options=["500","650"]`: tap id; the number; the number word; ordinal (`first/second/pehla/doosra`); the full option text. Anything else, including a bare yes/haan, re-asks and keeps the tap buttons on screen (CONF-04, CONF-06). Phase 1's own `intents_*.json` comment already says negation-first ordering is a later concern; this phase is where it lands.

**Eval set:** `data/eval/setup_utterances.json`, entries `{id, lang: en|hi, script: latin|devanagari|mixed, ctx: {awaiting, field, options, current}, text, expect: {intent, field, value}}`. Recommend n >= 70 (about 35 EN, 35 HI/Hinglish, half of the Hindi in Devanagari), plus a **safety group that must be 100%**: bare yes at a closed choice never passes; `theek nahi hai` is a deny; `not 650` with current 650 is not a set. `tests/test_utterance_eval.py` loads the file, asserts overall accuracy and per-group floors, and prints n. `scripts/eval.py` (Phase 4) imports the same file. The LLM-fallback half cannot run in demo mode: report it as live-only and not-run until a key exists, never as a number. Label every Hindi list "author-written, not native-reviewed" (the loader `_meta.review` fields already carry this).

### Pattern 5: LLM fallback behind the scrubber (SAFE-02)

- `SarvamLLM.classify_json` posts to `/v1/chat/completions` with **both** auth headers (docs list `Authorization: Bearer` as required and `api-subscription-key` as required in one section and optional in another), `model: "sarvam-105b"`, `temperature: 0.1`, `reasoning_effort: null`, `max_tokens` >= 512, `response_format: {"type": "json_schema", "json_schema": {"name", "schema", "strict": true}}`, reading `choices[0].message.content` and `json.loads` + pydantic-validating it. [CITED: docs.sarvam.ai/api-reference/chat/chat-completions-v1.md] The docs give no verbatim json_schema example and `strict` support is unconfirmed live: treat any non-JSON, empty `content`, or schema-invalid result as `unclear` (never an exception to the user).
- Schema (closed): `{op: enum[set, add_slot, remove_slot, set_slots, delete_medicine, confirm, deny, repeat, unclear], field: enum[strength, form, dose_count, pattern, slots, food, duration_days, brand] | null, value: string | number | null}`. Put `required` and `additionalProperties: false`.
- **Validate against this prescription before use:** field exists on the current medicine, value passes the same validator as a typed edit (strength must be a number in or near the family set; pattern must parse; duration an integer 1-365 or ongoing), then apply as a **pending edit** and read back (D-13). An LLM result never confirms anything.
- **Prompt content:** the scrubbed utterance, the field being discussed, and the **canonical** `drugs.csv` brand of the current medicine only if it matched. Do **not** send OCR brand text, the patient's name, or any profile data (OCR text is untrusted and could carry instructions).
- Only called when `has_sarvam_key` and `config.WIRED["llm"]`; in demo mode `NullLLM.classify_json` raises `ProviderUnavailable`, which the reducer turns into "Sorry, I didn't catch that" plus tap/type options.

**Scrubber (`app/privacy.py`)** [VERIFIED: probes in nadi image]:

```python
# Source: probe in the nadi image (presidio-analyzer 2.2.366); NoOpNlpEngine needs models=[...] and .load()
from presidio_analyzer import AnalyzerEngine, RecognizerRegistry, PatternRecognizer, Pattern
from presidio_analyzer.nlp_engine import NoOpNlpEngine
from presidio_analyzer.predefined_recognizers import InAadhaarRecognizer, InPanRecognizer

def build_analyzer() -> AnalyzerEngine:
    reg = RecognizerRegistry(supported_languages=["en"])
    reg.add_recognizer(InAadhaarRecognizer(supported_language="en"))   # checksum, score 1.0
    reg.add_recognizer(InPanRecognizer(supported_language="en"))       # base score only 0.1
    reg.add_recognizer(PatternRecognizer(                               # checksum-free belt and braces
        supported_entity="IN_AADHAAR", supported_language="en",
        patterns=[Pattern("any12", r"(?<!\d)[2-9]\d{3}[\s-]?\d{4}[\s-]?\d{4}(?!\d)", 0.5)]))
    reg.add_recognizer(PatternRecognizer(
        supported_entity="IN_ABHA", supported_language="en",
        patterns=[Pattern("abha14", r"\b\d{2}-?\d{4}-?\d{4}-?\d{4}\b", 0.85),
                  Pattern("abha_addr", r"\b[\w.]+@(?:abdm|sbx)\b", 0.8)],
        context=["abha", "health id", "ayushman"]))
    reg.add_recognizer(PatternRecognizer(
        supported_entity="IN_MOBILE", supported_language="en",
        patterns=[Pattern("in_mobile", r"(?<!\d)(?:\+?91[\s-]?|0)?[6-9]\d{4}[\s-]?\d{5}(?!\d)", 0.6)]))
    ne = NoOpNlpEngine(models=[{"lang_code": "en", "model_name": "none"}])
    ne.load()
    return AnalyzerEngine(registry=reg, nlp_engine=ne, supported_languages=["en"])
# analyze(..., score_threshold=0.05) so the 0.1 PAN score is kept.
```

Probe results: `+91 98765 43210` -> `IN_MOBILE 0.6`; `9876543210` and `98765 43210` -> `IN_MOBILE 0.6`; `ABCDE1234F` -> `IN_PAN 0.1`; `12-3456-7890-1234` -> `IN_ABHA 0.85`; a **checksum-valid** `2345 6789 0124` -> `IN_AADHAAR 1.0` while the made-up `2345 6789 0123` was **not** flagged by the built-in recognizer (only by the extra 12-digit pattern at 0.5); `Dolo 650 not 500 for 5 days` and `take 1500 1000 2000 units` -> nothing. Each analyze call took about 0.1-1 ms; analyzer construction took about 0 s with no model. Hence **tests must use a Verhoeff-valid Aadhaar** (generated in the probe; `234567890124` is valid) plus a checksum-invalid one.

Order inside `scrub(text, *, names)`: (1) NFKC + Devanagari digits to ASCII (a Hindi-digit Aadhaar must not slip through), (2) Presidio entities replaced by `<AADHAAR>`, `<PAN>`, `<ABHA>`, `<MOBILE>`, (3) direct case-insensitive substitution of the patient name, caregiver name and both stored phone numbers (substring replace for Devanagari names, since `\b` is unreliable around combining marks; also replace each name token of 3+ characters), (4) **fail closed:** if any run of 8+ digits remains, refuse to call the LLM and treat the utterance as `unclear`. `ScrubbedLLM(inner, scrubber)` is the only thing `build_providers` returns for the live LLM. Known limit to state honestly: IDs spoken as number *words* are not detected; mitigated by the closed schema, the fail-closed digit rule, and by sending only the correction utterance.

### Pattern 6: Schedule engine (pure, lazy)

Verified prototype (identical results under system TZ `UTC`, `Asia/Kolkata`, `Pacific/Kiritimati`, `America/Los_Angeles`):

```python
# Source: probe in the nadi image (sched_probe.py); mirrors app/calls/slots.py construction
POS = {"1-0-0": ("breakfast",), "0-1-0": ("lunch",), "0-0-1": ("dinner",),
       "1-0-1": ("breakfast", "dinner"), "1-1-1": ("breakfast", "lunch", "dinner")}
LET = {"OD": ("breakfast",), "BD": ("breakfast", "dinner"), "TDS": ("breakfast", "lunch", "dinner"),
       "QID": ("breakfast", "lunch", "dinner", "bedtime"), "HS": ("bedtime",)}
OFFSET = timedelta(minutes=30)

def rings_for(pattern, food, day, meals):            # day = the meal's IST date
    for meal in slots_for(pattern):
        base = datetime.combine(day, hhmm(meals[meal]), tzinfo=IST)   # never time arithmetic
        if meal == "bedtime":  yield Ring(day, meal, "at", base)      # food relation ignored at bedtime
        elif food == "AC":     yield Ring(day, meal, "before", base - OFFSET)
        else:                  yield Ring(day, meal, "after", base + OFFSET)  # PC and no-food share meal+30
```

Design points:
- **Ring** = `(day, meal, phase in {before, after, at}, at: aware IST datetime)` where `day` is the meal's date (a ring may spill into the next calendar day: dinner 23:45 PC rings 00:15 next day but belongs to the dinner of `day`). Group rings by `(day, meal, phase)`; each group lists `(medicine_id, dose_count)`. This is the D-07 model: `before` group holds AC medicines (meal-30), `after` group holds PC plus food-independent medicines (meal+30), bedtime is its own `at` group. It also satisfies SCHED-02 per slot while keeping the locked two-ring behaviour; Phase 3 chooses how to voice it.
- **Dates:** "today" is `now.astimezone(IST).date()`, never `now.date()`. Verified: `2026-11-28 18:45 UTC` is IST `2026-11-29`.
- **Start/end (D-08, SCHED-04):** per medicine, `start_date` = the `day` of its first ring with `at > now` (looking at IST today then tomorrow), `end_date = start_date + duration_days - 1` inclusive, `None` for ongoing and SOS. A ring is emitted only if `start_date <= day <= end_date` (compare the meal date, not the ring instant). Per-medicine rather than one global start, so a once-daily breakfast medicine confirmed after breakfast does not lose a day (Open Question 5).
- **Lazy:** store pattern code, food, count, `start_date`, `end_date` on the `medicines` row. `rings_between(medicines, meals, t0, t1)` and `upcoming(medicines, meals, now, limit)` are pure. No future rows to go stale if meal times change, no horizon for "ongoing", no duplicate rows after restart (Phase 3's `UNIQUE(patient_id, kind, slot_at)` on `calls` stays the call-level guard).
- Positional parse: 3 positions, each `[0-3]` (also half: `½`, `1/2`, `0.5` if half-tablet support is kept); 4 positions map to breakfast, lunch, dinner, bedtime ([ASSUMED]); at least one non-zero. Separators `-`, en/em dash, `/`, spaces. Positional digits are the per-slot dose count and are authoritative; the separate `dose_count` is used only for letter codes.
- **Unsupported (SCHED-05), derived on every change by pure `classify()`**: `form` not in {tablet, capsule}; pattern text non-empty but unparseable; weekly/alternate-day/taper/stat/q-hourly keywords; brand or ingredient `insulin`. A **missing** pattern is a question (doubtful), not unsupported. Reasons are enumerated (`form`, `pattern_unreadable`, `weekly`, `taper`, `insulin`, `injection`, `drops`, `syrup`). Recommended lock: only `pattern_unreadable` is correctable by a caregiver edit; the clinical reasons allow Remove only, so a "weekly" medicine can never be turned into a daily schedule by a hurried "OD".
- SOS: pattern aliases `SOS/s.o.s./as needed/prn`; no rings, no duration question, explained once (`sos_explained`).
- Schedule rules the table below pins; any ambiguity (bedtime food rule, 4-position) is flagged in the Assumptions Log.

### Pattern 7: Extraction job and photo lifecycle

- `POST /api/rx/upload`: require `Content-Length` (411) and cap (recommend 12 MB, 413) before parsing the form, as `reply_voice` does; `request.form(max_files=1, max_fields=5)`; in **demo mode** run `RecordedVisionProvider.extract(image_bytes=original_bytes)` first and, on `NotASampleError`, return the D-11 message without storing anything (the hash check must see the original bytes, before Pillow re-encodes them).
- Photo prep (verified): `Image.MAX_IMAGE_PIXELS = 50_000_000`; `Image.open` + `load()` inside try (catch `UnidentifiedImageError`, `OSError`, `Image.DecompressionBombError` -> 415 "Please use a JPEG or PNG photo"); `ImageOps.exif_transpose(im).convert("RGB")`; `thumbnail((2000, 2000))`; `save(..., "JPEG", quality=85)` with **no** `exif=` argument, which drops EXIF/GPS. A 3000x2000 image with orientation 6 came out 1333x2000 with no EXIF; GIF, empty, null and `ftypheic` bytes were rejected. [VERIFIED: probe in nadi image]
- Storage: `settings.nadi_runtime_dir / "uploads" / "<uuid4 hex>.jpg"`; the id is server-generated; every route validates ids with a fixed regex before any path is built (as `app/api/audio.py` does). For samples, **copy** `data/samples/{id}.jpg` into `uploads/` so deletion can never touch repo assets (ARCHITECTURE "Where Presidio Sits, and Photo Deletion").
- `prescriptions.status`: `extracting | confirming | failed | confirmed | abandoned | superseded`. Background task via `asyncio.create_task` with a strong-reference set (pattern already in `app/calls/orchestrator.py` `_prefetch_tasks`). Wrap the whole job in `asyncio.wait_for(..., 100)`. The browser **polls** `GET /api/rx/{id}` every 2 s (SSE is global and unnecessary here). On startup a janitor marks any `extracting` row as `failed` (the in-process task died with the process) and deletes uploads older than 24 h belonging to unconfirmed prescriptions.
- Retry policy (resolves D-09 vs D-10): retry once only for a fast transport/5xx/`failed` job; a 90 s timeout and a "completed with zero usable medicines" result go straight to the failure choices ("Retake photo" / "Type the medicines"). Two 90 s waits would be a three-minute spinner and each retry is a billable job (WR-06). [ASSUMED interpretation; Open Question 3]
- Finalise (`POST /api/rx/{id}/confirm`): in one `BEGIN IMMEDIATE` transaction assert invariants (no medicine pending, no unresolved doubtful field, at least one scheduled or explicitly unscheduled medicine), insert `medicines` rows with start/end dates from `clock.now()`, mark the prescription `confirmed` and any earlier one `superseded`; **COMMIT first, unlink second**, then set `photo_deleted_at`. `GET /api/rx/{id}/photo` returns 404 once deleted. Test: after confirm `uploads/` is empty, `data/samples/` is byte-identical, the photo route is 404.
- `Reset` (`/api/demo/reset`) is unchanged: it deletes calls only, so the prescription and schedule survive (the CONTEXT default). Add a visible "Start over" that abandons the current prescription and deletes its photo.

### Pattern 8: API shape (new router `app/api/rx.py`, auto-discovered)

| Route | Purpose |
|-------|---------|
| `POST /api/rx/sample/{sample_id}` | Allowlisted id only; copies the photo, builds the session from the fixture via `RecordedVisionProvider`, returns the first `RxTurn` |
| `POST /api/rx/upload` | Multipart image; returns `{id, status: "extracting"}` or the demo-mode message |
| `GET /api/rx/{id}` | Session `view` plus `extraction: {state: running|done|failed, elapsed_s}` for polling |
| `POST /api/rx/{id}/answer` | `{type: "choice"|"text"|"edit", value, expected_version}` -> `RxTurn` |
| `POST /api/rx/{id}/answer-voice` | Multipart `audio`; STT -> text -> same reducer; `NoSTT` in demo returns a "type or tap" turn, never a fake transcript |
| `POST /api/rx/{id}/medicines` / `DELETE .../medicines/{mid}` / `POST .../medicines/{mid}/reopen` | Add (D-04), remove, reopen |
| `POST /api/rx/{id}/confirm` | Finalise (CONF-08) |
| `GET /api/rx/{id}/photo` | 404 after deletion |
| `GET /api/schedule/upcoming?limit=` | Next rings with times via `format_ist`, SOS and unsupported lists (DASH-02) |

`RxTurn = {version, view, say[], awaiting, options[], quick_replies[], extraction?}`. `view.medicines[]` carries `title`, per-field `{value, display, level, doubtful}`, `status`, `source` (`extracted` or `caregiver`), `ingredients[]`, `unsupported_reason`, and `highlight` for the cursor. Fill `say[].audio_url` with `asyncio.gather` over `providers.tts.audio_url` (live synthesis is about 0.7-1.8 s per clip per the Bulbul probe, so a multi-line turn must not run serially). The patient profile is a prerequisite (language, meal times, names for scrubbing): without one the UI says "Save the patient profile first".

Upcoming doses are **not** consent-gated (they are the caregiver's own setup data, unlike adherence in DASH-01). [ASSUMED]

### Anti-Patterns to Avoid
- **Speaking a guess as fact:** never put a doubtful field's value into the sentence that ends "Is that correct?".
- **`WRatio`/`partial_ratio` for brand matching:** subsets score ~100 ("Pan" matches "Pan-D").
- **`\w` regex normalisation on Devanagari:** silently deletes vowel signs.
- **Defaulting an unparseable pattern to daily:** SCHED-05.
- **`if DEMO_MODE:` inside the reducer or engine:** demo fakes only the provider output (fixture, no STT); everything above runs for real (ARCHITECTURE Anti-Pattern 2).
- **Silent fallback to a canned extraction for an unknown image** (PITFALLS P20, D-11).
- **Holding a SQLite write transaction across the LLM or TTS `await`.**
- **`str.format` with OCR text as the format string** or as a key; render templates with explicit slot replacement and a test that every slot used in a template is in the allowed set and identical across `en`/`hi`.
- **Refactoring `phone.js`** (tests pin its source).

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Fuzzy string similarity | Own edit distance | `rapidfuzz.fuzz.ratio`, `process.extract` | Correct, fast, already pinned |
| Phonetic codes | Own metaphone | `jellyfish.metaphone` | Maintained; used only as a candidate generator |
| PII detection | Own Aadhaar/PAN regex + checksum | Presidio `InAadhaarRecognizer` (Verhoeff) + `InPanRecognizer`, plus thin custom ABHA/mobile patterns | Checksum logic is fiddly; custom patterns are the only hand-written part |
| Image EXIF/rotation | Manual EXIF parsing | `ImageOps.exif_transpose` + re-encode without `exif=` | Verified to strip GPS |
| Document AI polling | New poller | Existing `run_extract` / `SarvamVisionProvider` | Retry rules, 90 s timeout, fallbacks already reviewed (WR-06) |
| Fixture-to-cards normalisation | Second parser | `app.samples` normaliser (promote `_cards`) | Already handles four confidence shapes (D-12) |
| Audio recording | New recorder | `recorder.js` | 15 s cap, WR-07 mic-release guards |
| Speech audio lookup | New cache | `resolve_audio_url` + `speech_key` | Committed, cached, live, else caption |
| Timezone math | `time` arithmetic, `datetime.now()` | `datetime.combine(day, t, tzinfo=IST)` + `Clock.now()` | P6; verified TZ-independent |
| Strict LLM output | Regex over free text | `response_format: json_schema` + pydantic | Closed schema, invalid = unclear |

**Key insight:** the dangerous parts of this phase (matching, dose timing, "never guess") are small, closed-world and deterministic. Wrap them in pure functions and table tests; spend the day on wiring and on content (drugs.csv, phrases, lexicon, eval set), not on cleverness.

## Hand-Written Schedule Expectation Table (SCHED-01..06)

Written from D-05..D-08 before any engine code, with default meal times `breakfast 08:00, lunch 13:30, dinner 20:30, bedtime 22:00`. Ring `(+1d)`/`(-1d)` means the instant falls on the next/previous calendar day of the meal date. The prototype reproduces rows 1-11 exactly under four system timezones. [VERIFIED: probe in nadi image]

**A. Pattern x food -> rings**

| # | Pattern | Food | Expected rings (IST) |
|---|---------|------|----------------------|
| 1 | 1-0-0 | AC | 07:30 |
| 2 | 1-0-0 | PC | 08:30 |
| 3 | 1-0-0 | none | 08:30 (joins the after-food check-in, D-07) |
| 4 | 0-1-0 | AC / PC | 13:00 / 14:00 |
| 5 | 0-0-1 | AC / PC | 20:00 / 21:00 |
| 6 | 1-0-1 | PC | 08:30, 21:00 |
| 7 | 1-0-1 | AC | 07:30, 20:00 |
| 8 | 1-1-1 | AC | 07:30, 13:00, 20:00 |
| 9 | 1-1-1 | PC | 08:30, 14:00, 21:00 |
| 10 | OD / BD / TDS | PC | 08:30 / 08:30, 21:00 / 08:30, 14:00, 21:00 |
| 11 | QID | PC | 08:30, 14:00, 21:00, 22:00 (bedtime ignores food) |
| 12 | HS | AC / PC / none | 22:00 |
| 13 | BD | none | 08:30, 21:00 |

**B. Custom meal times and midnight**

| # | Setup | Expected |
|---|-------|----------|
| 14 | breakfast 07:15, 1-0-0 AC | 06:45 |
| 15 | dinner 23:45, bedtime 23:59, BD PC | 08:30, then 00:15 (+1d) belonging to the dinner of `day` |
| 16 | breakfast 00:10, OD AC | 23:40 (-1d) |
| 17 | meal time on a half hour (13:30) PC | 14:00 (catches whole-hour-only bugs) |

**C. Grouping (SCHED-02)**

| # | Medicines (same day) | Expected groups |
|---|----------------------|-----------------|
| 18 | Pan-D 1-0-0 AC; Dolo 1-0-1 PC; Telma OD none | `breakfast/before 07:30 {Pan-D}`, `breakfast/after 08:30 {Dolo, Telma}`, `dinner/after 21:00 {Dolo}` |
| 19 | Two PC medicines both 0-1-0 | one group `lunch/after 14:00` with both |

**D. Start and end dates (D-08, SCHED-04), "now" given in IST**

| # | Now | Medicine | Expected start / end |
|---|-----|----------|----------------------|
| 20 | Sat 28 Nov 15:00 | BD PC, 5 days | start 28 Nov (first ring 21:00 tonight), end 2 Dec (inclusive; 9 rings, not 10, a known consequence of D-08) |
| 21 | Sat 28 Nov 22:30 | OD PC, 3 days | start 29 Nov 08:30, end 1 Dec |
| 22 | Sat 28 Nov 08:10 | 1-0-0 AC, 14 days | AC ring 07:30 already passed, start 29 Nov 07:30, end 12 Dec |
| 23 | any | ongoing | end `None`, rings keep coming |
| 24 | any | duration 1 day | start == end; no ring emitted on the day after |
| 25 | Sat 28 Nov 18:45 UTC (= 00:15 IST Sun 29 Nov) | OD PC, 2 days | "today" is 29 Nov; start 29 Nov 08:30 (UTC-date bug would give 28 Nov) |

**E. SOS and unsupported**

| # | Input | Expected |
|---|-------|----------|
| 26 | pattern `SOS` (also `as needed`) | no rings, no duration question, one explanation |
| 27 | `once weekly`, `alternate days`, `1-0-1 x 3d then 0-0-1` | unsupported (weekly / taper), never daily |
| 28 | form `syrup`, `drops`, `injection`; ingredient or brand `insulin` | unsupported with that reason |
| 29 | pattern missing (null) | **not** unsupported; becomes a question |
| 30 | pattern `1-0-l` (OCR letter) | unparseable -> `pattern_unreadable` (correctable), not daily |

**F. Container clock (SCHED-06):** run rows 1-25 with `monkeypatch.setenv("TZ", ...)` + `time.tzset()` for `UTC`, `Asia/Kolkata`, `Pacific/Kiritimati`, `America/Los_Angeles`; assert identical output. The Docker image runs UTC by default, so the suite also exercises the real container condition.

## Data Content Scope (what the phase must author)

| File | Needs | Notes |
|------|-------|-------|
| `data/drugs.csv` | Grow from 10 rows to about 45-60, **one row per commonly sold strength** (`Dolo 500` and `Dolo 650`, `Atorva 10`/`20`, `Glycomet 500`/`850`...), FDCs with every ingredient (`"ibuprofen 400 mg + paracetamol 325 mg"` style already in use), `patient_purpose`, `sensitivity` (`none` unless clearly multi-use) | Brand names plus factual composition are publishable; do not copy any commercial database (PITFALLS M1). Compositions come from [ASSUMED] training knowledge: keep the existing `source` wording ("pack labelling as commonly sold in India (team-entered; not clinically reviewed)") and spot-check each row |
| ingredient names | One canonical INN per ingredient in lowercase, no `acetaminophen`, no salt suffix variants | `ingredients.py` splits `generic_ingredients` on ` + `, strips the dose, and keys on the name; add a test that every key is in an allow-list so a typo cannot create a false negative (PITFALLS P4) |
| `data/sound_alike.csv` | Add every pair that arises from the final list (family variants: `Zerodol P`/`Zerodol SP`, `Telma 40`/`Telma H`, `Ecosprin 75`/`Ecosprin AV`, `Glycomet`/`Glycomet GP`) | Loader requires both brands to exist in `drugs.csv` |
| `data/shorthand.json` | Confirm it covers the positional and letter codes (it does) and add SOS/PRN aliases, `BBF/ABF`, `empty stomach` | Currently has `SOS`, `AC`, `PC`, forms |
| `data/lexicon.json` (new) | Number words EN 0-100 and HI 0-100 (both scripts, spelling variants), `sau`/`hundred`, slot words, food phrases, duration units, `also`/`only` words, negation and yes tokens | Hindi is not native-reviewed; say so |
| `data/phrases_{en,hi}.json` | About 70-80 ids: read-back pieces (`rb_*`), per-field questions, doubt prompts, acks, SOS line, duplicate caution, unsupported line, unmatched line, failure and progress lines (D-09/D-10), summary lines | Ids must match across languages (loader). Fixed lines (no `{slot}`) are covered by `scripts/pregen_audio.py` `fixed_phrases`; slotted ones are not |
| `data/intents_{en,hi}.json` | Setup intents: yes, no, repeat, remove, ongoing, add_medicine, back | Existing keys (`yes`, `no`, `repeat`...) are Phase 1 stubs; names must match across languages |
| `data/samples/fixtures/*.json` | Three fixtures matching `SAMPLE_SCRIPTS.md` | See Open Question 1; provenance `hand_written` renders "Hand-written fixture (not recorded output)" |
| `data/eval/setup_utterances.json` | See Pattern 4 | Shared with Phase 4 |

**Audio for demo mode.** Slotted read-back sentences have no committed mp3, so a no-key judge hears audio only for fixed lines and (after the dev runs it) the rendered sample read-backs. Extend `scripts/pregen_audio.py` to also render the read-back, closed-choice and summary sentences for the three samples in both languages (about 60-80 clips); corrected sentences and typed medicines will fall back to the browser voice or the caption, which must stay visible (the Phase 1 "No Hindi voice on this device" hint pattern). This needs the developer's key and listening to the Hindi (human checkpoint).

## Common Pitfalls

### Pitfall 1: Devanagari yes/no silently dies
**What goes wrong:** "नहीं", "हाँ", "ठीक नहीं है" normalise to fragments and every Hindi answer is `unclear`, or worse, "नहीं" vanishes and a deny becomes a yes.
**Why:** `\w` excludes combining marks (vowel signs, virama, chandrabindu).
**Avoid:** Unicode-category normaliser (`L`, `M`, `N`); unify `ँ`/`ं`; test with Devanagari strings in the eval set.
**Warning signs:** Hindi eval accuracy far below English; Devanagari cases all `unclear`. [VERIFIED: probe]

### Pitfall 2: The confirmation gets rubber-stamped
**What goes wrong:** "haan" to everything carries an OCR error into the schedule.
**Avoid:** closed-choice rejects bare yes (CONF-04); doubtful values never appear in the "correct?" sentence; corrections are pending edits needing a yes; record `confirmed_via`. Test: inject a wrong strength into a fixture and assert it cannot be confirmed with "yes" alone. [CITED: .planning/research/PITFALLS.md P1]

### Pitfall 3: Subset names match confidently
**What goes wrong:** `Pan` -> `Pan-D`, `Zerodol` -> wrong variant.
**Avoid:** plain `fuzz.ratio` on base keys, 100 + margin >= 8 for auto, sound-alike always confirms, negative test set. [VERIFIED: probe; PITFALLS P3]

### Pitfall 4: Unsupported pattern silently becomes daily
**What goes wrong:** `once weekly` read as OD (methotrexate-class harm).
**Avoid:** pattern must fully parse; classify on every change; clinical reasons lock the medicine to Remove-only; table rows 27-30.

### Pitfall 5: IST date bug between 18:30 and 00:00 IST
**What goes wrong:** "today" derived from the UTC date; first dose wrong day.
**Avoid:** `now.astimezone(IST).date()`; row 25; TZ-parametrised test.

### Pitfall 6: End date off by one and the D-08 consequence
**What goes wrong:** inclusive/exclusive confusion; users read "5 days" as 10 doses.
**Avoid:** one definition (inclusive, per medicine), shown on the summary as "from DD Mon to DD Mon"; the 9-rings-not-10 case is expected and documented (row 20).

### Pitfall 7: `WIRED` and test pins
**What goes wrong:** flipping `WIRED["vision"]`/`["llm"]` breaks `test_capabilities`, `test_pages`, `test_providers`; or the badge says Live while only some paths work.
**Avoid:** flip in the same plan that wires each path and update the pinned tests; the pill stays "Partly live" until all four are live (existing rule in `header.js`).

### Pitfall 8: Refactoring `phone.js` breaks pinned tests
**Avoid:** leave it; add `voice_io.js` and extend the parametrised guard test to the new module.

### Pitfall 9: Orphaned photos and stuck "extracting"
**What goes wrong:** a restart mid-job leaves a spinner forever and a photo on the volume.
**Avoid:** startup janitor (mark `extracting` -> `failed`, delete stale uploads); commit before unlink; test both.

### Pitfall 10: Demo mode has nothing to show
**What goes wrong:** no fixtures -> three empty tiles (Phase 1 verification gap), so the core flow cannot be demonstrated or tested end to end.
**Avoid:** Wave 0 hand-written labelled fixtures with deliberately injected doubt (a low-confidence strength, the Glycomet/Glucobay sound-alike, Pan vs Pan-D, a missing duration, an SOS); labelled everywhere it shows. If the user later runs the probe, recorded fixtures replace them (and `D-14` language stays true).

### Pitfall 11: Brand tokens with digits
**What goes wrong:** `Glimestar M1`, `Glycomet GP 1`, `Ecosprin AV 75` split oddly at letter/digit boundaries.
**Avoid:** prefer rows whose digits are the strength; if a digit-bearing brand is included, add a normalisation test for it. [VERIFIED: probe split behaviour]

### Pitfall 12: Template injection and mixed-script rendering
**Avoid:** explicit slot replacement, slot-set equality test across languages; `textContent` only in the UI; Latin brand names inside Devanagari sentences are expected (Bulbul pronunciation is unverified, audition in the human checkpoint).

### Pitfall 13: Voice in demo mode is a lie waiting to happen
**Avoid:** `NoSTT` returns `None`; the endpoint must answer "Voice isn't available in demo mode, please type or tap", never invent a transcript. The mic button stays visible with that hint. Insecure origins (LAN IP) cannot record at all: reuse the Phase 1 hint "Voice needs localhost or HTTPS".

### Pitfall 14: Doing the LLM first
**Avoid:** deterministic parse first always (D-13); LLM called only after no phrase matched, only with a key, behind the scrubber, result validated and read back.

## Code Examples

### Normaliser (fixes the Devanagari bug) and number/negation handling
```python
# Source: probe in nadi image (parse_probe2.py); verified on 6 Devanagari cases
import re, unicodedata
DEV = str.maketrans("०१२३४५६७८९", "0123456789")

def norm(text: str) -> str:
    t = unicodedata.normalize("NFKC", text).casefold().translate(DEV).replace("ँ", "ं")
    t = "".join(ch if (unicodedata.category(ch)[0] in "LMN" or ch in "-./" or ch.isspace()) else " " for ch in t)
    return re.sub(r"\s+", " ", t).strip()

def correct_strength(text: str, current: float):
    toks = norm(text).split()
    nums = [v for v, _ in numbers(toks)]            # digits, EN/HI words, "sau" composition
    neg = any(t in NEG for t in toks)
    if len(nums) == 2 and neg:
        a, b = nums
        if a == current and b != current: return ("set", b)
        if b == current and a != current: return ("set", a)
        return ("ambiguous", (a, b))                # ask the closed choice
    if len(nums) == 1:
        return ("deny", None) if (neg and nums[0] == current) else ("set", nums[0])
    return ("none", nums)
```
Probe results: `"500, not 650"` (current 650) -> set 500; `"650 nahi 500 chahiye"` -> set 500; `"not 650"` -> deny; `"paanch sau nahi chhe sau pachaas"` -> ambiguous until `pachaas` is in the lexicon (spelling variant), after which the fuzzy token match resolves it.

### Matcher key and tiers
```python
# Source: probe in nadi image (match_probe.py)
def split(s):  # "Tab. Dolo650" -> ("dolo", ["650"])
    s = re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", s.lower())
    s = re.sub(r"[^a-z0-9ऀ-ॿ. ]", " ", s).replace(".", " ")
    toks = [t for t in s.split() if t not in UNITS and t not in NUMBER_WORDS]
    return " ".join(t for t in toks if not re.fullmatch(r"\d+(\.\d+)?", t)), [t for t in toks if re.fullmatch(r"\d+(\.\d+)?", t)]

def tier(base, keys):
    top = process.extract(base, keys, scorer=fuzz.ratio, limit=3)   # plain ratio, not WRatio
    best, runner = top[0][1], (top[1][1] if len(top) > 1 else 0)
    if best == 100 and best - runner >= 8: return "exact"
    if best >= 80 or phonetic_equal_and_ratio_ge_70(base, top): return "near"
    return "none"
```

### Reducer signature and the bare-yes rule
```python
# Source: recommended design (ARCHITECTURE Pattern 2/4 adapted); not yet implemented
def apply_input(session: Session, inp: Input, ctx: Ctx) -> tuple[Session, RxTurn]:
    aw = session.awaiting
    if aw.kind == "field" and inp.intent == "yes":
        return session, ask_again(session, reason="yes_not_allowed")   # CONF-04
    ...
```

### Sarvam chat body
```python
# Source: docs.sarvam.ai/api-reference/chat/chat-completions-v1.md (field names); values per STACK.md
body = {"model": "sarvam-105b", "temperature": 0.1, "reasoning_effort": None, "max_tokens": 512,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": clean_text}],
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": "setup_correction", "strict": True, "schema": schema}}}
headers = {"api-subscription-key": key, "Authorization": f"Bearer {key}"}   # send both
```

### Photo prep (verified)
```python
# Source: probe in nadi image (pil_probe.py)
Image.MAX_IMAGE_PIXELS = 50_000_000
def prep(raw: bytes, max_edge=2000) -> bytes:
    try:
        im = Image.open(io.BytesIO(raw)); im.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as e:
        raise ValueError("not a usable image") from e
    im = ImageOps.exif_transpose(im).convert("RGB"); im.thumbnail((max_edge, max_edge))
    out = io.BytesIO(); im.save(out, "JPEG", quality=85)   # no exif= -> EXIF/GPS dropped
    return out.getvalue()
```

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|--------------|--------|
| Presidio needs a spaCy model | `NoOpNlpEngine(models=[{"lang_code","model_name"}])` + `.load()` | present in presidio-analyzer 2.2.366 | No model download; verified |
| Presidio India recognizers on by default | Registered explicitly | - | `AnalyzerEngine()` alone detects none (STACK.md); verified Aadhaar/PAN work once added |
| Free-text LLM correction | json_schema + validate against the Rx + read back | - | LLM can classify, never author or confirm |
| Fuzzy WRatio matching | plain ratio + margin + family/sound-alike confirm | - | Avoids subset false positives |

**Deprecated/outdated:** `keyterm`/`hotwords` STT fields (use `keyterms`); `enable_preprocessing` is not sent to bulbul:v3 (existing `tts.py` note).

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | `drugs.csv` compositions/strengths for ~40 new brands from training knowledge | Data scope | Wrong ingredient -> false/missed duplicate caution; mitigated by `source` label and spot-check |
| A2 | Hindi lexicon spellings and Latin brand pronunciation inside Devanagari TTS are acceptable | Parser, Data | Hindi eval lower than hoped; garbled audio; labelled "not native-reviewed" |
| A3 | iOS Safari converts HEIC to JPEG for `<input accept="image/*">` | Photo | iPhone uploads rejected with "use JPEG or PNG"; handled by 415 message |
| A4 | 4-position pattern `1-1-1-1` = breakfast, lunch, dinner, bedtime | Schedule | Wrong slot for rare QID prescriptions; ask-by-doubt if kept |
| A5 | Bedtime slot ignores AC/PC (rings at bedtime) | Schedule | QID/HS with a food relation rings at 22:00 not 21:30/22:30 |
| A6 | 1 month = 30 days, 1 week = 7 | Parser | End date off by a few days; read-back shows the day count |
| A7 | Retry only fast failures; 90 s timeout and zero-medicine results are terminal | Photo | If user wants a literal retry on timeout, spinner doubles |
| A8 | Only `pattern_unreadable` is correctable; clinical unsupported reasons are Remove-only | Schedule | Caregiver cannot rescue a misread "syrup" without Remove + Add |
| A9 | Saaras codemix returns digits or number words for spoken numbers (unknown which) | Parser | Parser handles both; eval may expose gaps |
| A10 | sarvam-105b honours `json_schema` with `strict` and `reasoning_effort: null` | LLM | Falls back to `unclear`; only live Phase 4 numbers affected |
| A11 | Live Document AI shape matches one of the four normalised shapes | Extraction | D-12: small adapter change after the probe |
| A12 | Upcoming doses are not consent-gated | API | If the user wants consent applied, gate like `/api/calls/recent` |
| A13 | Matcher cut-offs (80 near, 100 plus margin 8 exact) and confidence 0.8 | Matcher/policy | Too strict (extra questions) or too loose; tune on the negative set and first recorded fixtures |
| A14 | Per-medicine start date rather than one global start | Schedule | A global start would shorten some courses by a day; user may prefer simplicity |
| A15 | Half-tablet doses supported (`0.5` steps) | Schedule | Extra table rows; can be cut to integers |
| A16 | The matcher scores in this document come from a probe over ~50 brands written from memory, not the final `drugs.csv` | Matcher | Re-run the negative set once `drugs.csv` is final |

## Open Questions (RESOLVED)

1. **Fixtures and photos: hand-written (labelled) or wait for the probe?** — RESOLVED: user chose hand-written, labelled fixtures (02-CONTEXT D-16).
   - Known: no photos, no fixtures exist (Phase 1 gaps); the Phase 1 D-14 allows hand-written fixtures "labelled and not claimed as recorded"; `samples.py` and `RecordedVisionProvider` already support `hand_written` provenance.
   - Unclear: whether the user will run the Document AI probe today.
   - Recommendation: Wave 0 ships three labelled hand-written fixtures built from `SAMPLE_SCRIPTS.md` with injected doubt; the viewer already shows "Hand-written fixture (not recorded output)". Photos remain a **user action** (the UI already degrades to "Photo not added yet"). Do not block the phase on the probe.

2. **SCHED-02 wording versus D-07.** — RESOLVED: user kept separate AC call; SCHED-02 reworded (02-CONTEXT D-17). REQUIREMENTS says before-, after- and no-food medicines around a meal "share one check-in"; D-07 (locked) gives AC its own meal-30 call and PC plus food-independent the meal+30 check-in. Recommendation: follow D-07 with the `before`/`after`/`at` group model; it still groups per meal slot and Phase 3 decides the spoken framing.

3. **D-09 retry versus D-10 90 s.** — RESOLVED (02-CONTEXT D-17, clarified D-18): timeout is terminal; fast failures AND no-usable-medicines / unknown-shape results get the one retry per D-09. See A7. Recommendation: retry only fast failures; timeout is terminal.

4. **Bedtime and food (A5).** — RESOLVED: bedtime ignores AC/PC (02-CONTEXT D-17). Recommendation as stated; confirm with the user while writing the summary text.

5. **Global versus per-medicine start (A14).** — RESOLVED: per-medicine start (02-CONTEXT D-17). Recommendation: per medicine; the summary shows each medicine's own dates.

6. **Hindi duplicate-caution and SOS wording.** — RESOLVED: Claude authors both, labelled "not native-reviewed" (02-CONTEXT D-17). Author in both languages, label "not native-reviewed", and include them in the audition list.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Docker + Compose | Running tests (`scripts/test.sh`), smoke | yes | Docker 28.1.1, Compose v2.35.1-desktop.1 | - |
| Phase 1 image (`nadi-fresh-nadi`) | Probes in this research; tests | yes | python 3.11 with all pins | `docker compose build` |
| Node | `scripts/check_js.mjs` module syntax check | yes | v25.2.1 | skip JS syntax gate |
| Python on host | Not used (host is 3.14 without deps) | n/a | 3.14.2 | all Python runs in the image |
| Sarvam API key | Live vision, STT, TTS, LLM, pregen audio | not read (never read `.env`) | - | Demo mode; all pure logic testable without it |
| Real photos of the 3 samples | Split-view photo, probe | **no** | - | UI shows "Photo not added yet"; user must photograph |
| HTTPS tunnel | Phone-on-LAN mic test | not checked | - | Laptop `localhost` |

**Missing with no fallback:** none blocking the code. **Missing with fallback:** photos (degrade), key (demo mode). Human steps (not agent-executable): make the three photos, run the Document AI probe, run pregen audio with the key, listen to Hindi, test mic on devices.

## Security Domain

`security_enforcement` is enabled (ASVS level 1, block on high).

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | no | Local-first single-patient app, no accounts (existing decision) |
| V3 Session Management | no | No sessions; prescription id is a server-generated uuid, validated by regex |
| V4 Access Control | partial | Existing `HostOriginGuard` (Host allow-list, same-origin writes) covers new POST routes; sample ids allowlisted; upcoming doses intentionally ungated (A12) |
| V5 Input Validation | yes | Pydantic models for every body; upload size/type cap; Pillow decode with pixel cap; LLM output pydantic-validated against a closed schema; closed option sets |
| V6 Cryptography | no | Nothing new; secrets never logged (existing `SarvamClient` rules) |
| V8 Data Protection | yes | Photo only on the volume until confirm then deleted; audio in memory only; PII scrubbed before the LLM; no transcripts or prompts logged in clear |
| V12 Files | yes | Server-chosen filenames, no user path segments, EXIF/GPS stripped, janitor for orphans |

### Known Threat Patterns

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| Prompt injection via OCR text or utterance | Tampering | LLM sees only the scrubbed caregiver utterance plus canonical matched brand; output is closed-schema, validated, and always read back |
| PII to external LLM | Information disclosure | `ScrubbedLLM` choke point, fail-closed digit rule, tests with Verhoeff-valid Aadhaar, PAN, ABHA, mobile, names |
| Oversized or malicious image (decompression bomb, polyglot) | DoS | `Content-Length` cap, `MAX_IMAGE_PIXELS`, re-encode to JPEG, reject on decode error |
| Path traversal via ids | Tampering | uuid regex before any path; allowlisted sample ids |
| XSS via OCR/brand text | Tampering | `textContent` only (repo rule); no `innerHTML` |
| Double submit / stale screen | Tampering | Optimistic `version`, 409 |
| Photo retained after confirm | Information disclosure | Commit then unlink, janitor, deletion test |
| Wrong dose from rubber-stamping | (safety) | Closed choice rejects bare yes; pending edits; explicit yes |

## Recommended Plan Decomposition (tracer-first, about one day)

Waves are dependency layers; plans inside a wave touch disjoint files so they can run in parallel.

| Wave | Plan | Content | Key tests |
|------|------|---------|-----------|
| 1 | **02-01 Data + fixtures** | Expand `drugs.csv`, `sound_alike.csv`, `shorthand.json`; `lexicon.json`; phrases/intents en+hi; hand-written labelled fixtures; loader + data tests; eval set skeleton | `test_refdata`, `test_data_stubs` updated, ingredient allow-list, fixtures render as hand-written |
| 1 | **02-02 Pure engines** | `shorthand.py`, `matcher.py`, `ingredients.py`, `classify.py`, `schedule/engine.py` | schedule expectation table (all 30 rows, 4 timezones), matcher tiers + negative set, unsupported rows |
| 1 | **02-03 PII + LLM adapter** | `privacy.py`, `ScrubbedLLM`, `SarvamLLM`, registry wiring, `Protocol` `redact` kwarg, flip `WIRED["llm"]`, update pinned tests | scrub tests (Aadhaar valid/invalid, PAN, ABHA, mobile, names, Devanagari digits, fail-closed), fake-inner payload assertion, chat-body shape via `httpx.MockTransport` |
| 2 | **02-04 Tracer: session + API (tap only)** | `model.py`, `extraction.py`, `machine.py` (confirm/field/summary, tap `choice` only), `readback.py` (English), `store.py`, `api/rx.py` (sample start, answer, confirm, photo), finalise + deletion, `api/schedule.py` | reducer table tests (bare yes rejected, pending edit revert, auto-advance, reopen), API tests, photo lifecycle test, schedule rows after confirm |
| 2 | **02-05 UI tracer** | `confirm.js` (split view, highlighted card, options, summary), `samples.js` -> start session, `upcoming.js` on dashboard, `voice_io.js` speak only | `test_pages` pins, `check_js.mjs`; human walkthrough at 375 px and laptop |
| 3 | **02-06 Understanding answers** | `utterance.py`, text input + typed-edit form, hold-to-talk + `answer-voice`, Hindi readback, LLM fallback wiring in reducer, add/remove medicine (D-04), eval set to n >= 70 | `test_utterance_eval` with per-group floors, 100% safety group, voice endpoint tests with fake STT, demo `NoSTT` message |
| 4 | **02-07 Live upload + audio + verify** | `vision_job.py`, `POST /api/rx/upload`, progress UI, D-09/D-10/D-11 paths, flip `WIRED["vision"]`, janitor, `pregen_audio.py` extension, smoke + fresh-clone, verification checklist | job tests with `MockTransport` (timeout, error, zero medicines, retry rule), restart janitor, demo upload message; human checkpoints |

**Cut order if behind (protects core value):** (1) live photo upload and its progress UI (keep samples), (2) Hindi number-word breadth beyond the core list, (3) LLM fallback (then SAFE-02 moves to Phase 3 per the STATE decision), (4) add-medicine flow polish, (5) pregen audio for corrected sentences. **Never cut:** closed-choice enforcement, pending-edit read-back, schedule table, deletion test, scrubber tests.

**Testing approach:** tests run in the image via `bash scripts/test.sh` (demo mode, scheduler off). Pure modules get table-driven pytest with no fixtures beyond `settings`/`client` in `tests/conftest.py`; the API tests use `TestClient` with a temp data dir as `tests/test_samples.py` does. Phase 1 baseline: 330 passed, 6 skipped (the 6 skips are the missing sample assets) [VERIFIED: .planning/phases/01-skeleton-demo-mode/01-REVIEW-FIX.md].

## Sources

### Primary (HIGH confidence)
- Repository files read this session: `app/config.py`, `app/samples.py`, `app/providers/{base,registry,demo,demo_vision}.py`, `app/providers/sarvam/{docai,client,stt,tts,adapters}.py`, `app/refdata/loader.py`, `app/api/{calls,demo,samples,patient,probe,audio,pages,system}.py`, `app/calls/{orchestrator,slots,turns}.py`, `app/{clock,speech,voice,security,patients,main}.py`, `app/db/*`, `app/web/js/*`, `tests/conftest.py`, `tests/test_pages.py`, `data/*`, `scripts/pregen_audio.py`, Dockerfile, requirements
- Probes run inside the Phase 1 image (no Sarvam calls): Presidio registry, brand matching, parser/normaliser, schedule engine under four TZs, Pillow prep
- https://docs.sarvam.ai/api-reference/chat/chat-completions-v1.md (fetched this session): auth headers, `reasoning_effort` values, `response_format` types, `choices[0].message.content`

### Secondary (MEDIUM confidence)
- `.planning/research/{ARCHITECTURE,PITFALLS,STACK}.md` and `.claude/CLAUDE.md` (project research; Sarvam contracts verified there against docs, not live)

### Tertiary (LOW confidence)
- Anything tagged `[ASSUMED]` (drug compositions, Hindi lexicon, iOS HEIC behaviour, Document AI live shape)

## Project Constraints (from CLAUDE.md)

- Python 3.11, FastAPI + plain HTML/JS on port 8000; one uvicorn worker; APScheduler in-process; SQLite on the Docker volume; no new heavy dependencies.
- `docker compose up` must work on a fresh clone with **no API keys** (demo mode); `.env` never read into the conversation or committed; public repo, no secrets.
- Honesty: only claim what is built; Hindi lists labelled "not native-reviewed"; `config.WIRED` gates any "live" label; recorded vs hand-written provenance never blurred.
- PII: Presidio (IN_AADHAAR, IN_PAN, custom IN_ABHA, IN_MOBILE) before any text reaches an external LLM; prescription photo stored only until confirmation, then deleted.
- AI: Sarvam Document AI behind `VisionProvider`; Saaras v4 `keyterms` = patient's brand names (max 50 x 64); sarvam-105b strict JSON with `reasoning_effort: null`, send both auth headers; no free-form LLM text to patients (templated phrases only).
- Matching: rapidfuzz + metaphone against `drugs.csv`; `sound_alike.csv` pairs always confirmed.
- Data in `/data` must be publishable; English + Hindi only (Tamil/Kannada not claimed).
- No wall-clock reads outside `app/clock.py`; `textContent` only in the UI; per-request SQLite connections.
- Edits go through a GSD workflow (executor plans), not direct repo edits.

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH, no new packages, all pins already in the image
- Architecture: MEDIUM-HIGH, patterns follow the project's own ARCHITECTURE/PITFALLS and were prototyped where risky; the session/reducer design is a recommendation
- Pitfalls: HIGH for the verified ones (Devanagari normalisation, subset matching, Presidio Aadhaar checksum, UTC/IST), MEDIUM for UX-flow ones
- Live Sarvam behaviour (Document AI shape, json_schema strictness, Saaras number rendering): LOW until probes run

**Research date:** 2026-11-28
**Valid until:** 2026-11-30 (hackathon freeze); re-check only if the Document AI probe changes the response shape
