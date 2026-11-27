# Project Research Summary

**Project:** Nadi (voice-first medication adherence companion for elderly Indian patients and their caregivers)
**Domain:** Voice-first medication reminder and Q&A companion; single FastAPI service, demo-mode-first, Docker Compose delivery
**Researched:** 2026-11-27
**Confidence:** MEDIUM (stack and architecture well grounded; Sarvam Document AI behaviour, Indic speech and elderly-UX evidence need live probes or native review)

**Scope decision (locked by user after research started):** v1 languages are **English and Hindi only**. Tamil is stretch; Kannada comes after it (v2). Tamil-specific findings are reference for v2, not v1 requirements.

---

## Executive Summary

Nadi sits in a known category: plain-phone-call medication companions (Callie Care, Joy Calls, ElderVoice) and Indian hospital voice-AI platforms (Edesy, Iksha Labs). Every serious product shares a skeleton: durable schedule, outbound reminder, spoken "taken" confirmation, missed-dose notice to a second person, and a history view. The category is crowded on reminders, but nobody starts from the prescription itself or speaks Indian prescription notation (1-0-1, OD/BD/TDS/HS, AC/PC, brand-only prescriptions, fixed-dose combinations). That is Nadi's niche: photo of the prescription, voice read-back and correction, a deterministic schedule, then grounded answers about this prescription only.

The recommended build is a single Python 3.11 FastAPI process with plain HTML/JS pages, SQLite (WAL) on a Docker volume, and an in-process APScheduler used only as a 5-second heartbeat that asks "what is due at `clock.now()`?". The database is the source of truth. A virtual clock makes time travel exercise the real scheduler path. Provider adapters (Vision, STT, TTS, LLM, Telephony) sit behind small interfaces; demo mode fakes only raw provider output, so matching, confirmation, schedule, dialog and dashboard run the same code in demo and live. Dialog is a deterministic state machine with closed intents; the LLM may classify into a fixed enum but never writes patient-facing text.

The main risks are safety and credibility. (1) A caregiver who rubber-stamps "haan" lets an OCR error into the schedule, so the confirmation loop must force restatement on risky fields. (2) Dose timing, grouping and end-date bugs are the highest-harm failure, so the schedule engine is pure, IST-aware and table-tested first. (3) Sarvam Document AI is unproven on handwritten prescriptions and its per-field confidence is contradictory across sources, so Day 1 probes the live API with the real key and records real outputs. The demo must run with no keys from a fresh clone, and the deck may claim only what code and tests show.

---

## Key Findings

### Recommended Stack

- **Python 3.11, `python:3.11-slim`** (not Alpine): all dependencies ship cp311 wheels for amd64 and arm64.
- **FastAPI 0.165.0 + Uvicorn 0.54.0, exactly one worker**: APScheduler and the SSE bus are in-process; two workers double-fire every call.
- **Pydantic 2.14.4 + pydantic-settings 2.16.3**: validates every provider JSON; empty env string means "no key".
- **httpx 0.29.0 for all Sarvam calls** (not the `sarvamai` SDK): explicit timeouts, easy fakes, SDK WebSocket helpers do not expose `keyterms`.
- **APScheduler 3.11.3** (stay on 3.x; 4.x not stable). MemoryJobStore; the DB drives everything.
- **SQLite via stdlib sqlite3**, WAL, busy_timeout 5000. No SQLAlchemy for about six tables.
- **rapidfuzz 3.14.6 + jellyfish 1.3.0** for matching (jellyfish, not the stale 2016 PyPI `metaphone`).
- **presidio-analyzer 2.2.366 with a `no_op` NLP engine** for PII scrubbing before any external LLM call.
- **Pillow 13.0.0** for EXIF transpose, resize and recompress of phone photos.
- **Sarvam endpoints:** Document AI `extract` (async job: submit, poll, fetch) for prescriptions; `saaras:v4` `POST /speech-to-text` with `mode=codemix`; `bulbul` `POST /text-to-speech` (pin model and speaker per language); `sarvam-105b` `POST /v1/chat/completions` with json_schema and reasoning off, for strict-JSON classification only.

**Critical notes:**
- Presidio India recognizers (`IN_AADHAAR`, `IN_PAN`, `IN_VOTER`, `IN_PASSPORT`, `IN_GSTIN`, `IN_VEHICLE_REGISTRATION`) are **disabled by default**; register explicitly. `IN_ABHA` and bare 10-digit `IN_MOBILE` need custom `PatternRecognizer`s. `IN_PAN` base score is 0.1; use `score_threshold` about 0.05 plus a stricter pattern.
- `keyterms`: JSON-encoded array in one form field (`saaras:v4` only; max 50 terms, 64 chars). Not `keyterm` or `hotwords`.
- Document AI: `language` (not `language_code`), `output_format="md"`, `json.dumps(schema)` as a string.
- Browser MediaRecorder blobs (webm/opus, mp4 on older Safari) are on Saaras' accepted list; send as-is with matching extension.
- Telephony: real outbound calls are **not feasible in 4 days** (account, ExoPhone, org/workspace setup; Exotel outbound doc is an unfinished TODO; TRAI NDNC and A2P). v1 ships `SimulatedBrowserPhone` only, behind `TelephonyProvider`.

**DEVIATION (flag):** Drop `en_core_web_sm`. The four required entities are regex or checksum; `no_op` removes a build-time GitHub download and startup load. Cost: no PERSON or LOCATION detection in any script (already true for Devanagari and Tamil). The architecture plan assumed the model; PROJECT.md does not name it.

### Expected Features

**Table stakes:** scheduled reminder call (simulated phone in v1); spoken taken/not-yet confirmation, recorded, **silence never recorded as taken**; one re-call at 15 min; caregiver missed-dose notice after two consecutive missed groups (one alert per incident); grouping of medicines due together; deterministic schedule, unit-tested; patient language (en/hi) across TTS, STT and phrases; caregiver dashboard labelled "confirmed by patient on call"; consent capture; automated-assistant disclosure; "repeat" intent; safe deferral to doctor or pharmacist; warning-symptom escalation; photo setup with voice read-back and correction; typed fallback for every voice step.

**Differentiators (all P1 for demo):** voice read-back and correction loop (centrepiece; low-confidence and sound-alike fields always asked); Indian notation (1-0-1, OD/BD/TDS/QID/HS/SOS, AC/PC; brand-to-generic and FDC matching); duplicate-ingredient caution (caution only); Ask Nadi grounded in this prescription (which tablet now, before/after food, what for (safe wording), "I took it", out-of-scope deferral); strip check (strict match, echo-back); demo mode with time travel.

**Defer (v2+):** real telephony with consent and calling-hours rules; Tamil (stretch), then Kannada, Telugu, Marathi, Bengali; caregiver voice query (cut candidate); days-left (first Ask Nadi item to cut); 7-day trend; push/SMS; WhatsApp or IVR; ABDM; multi-patient accounts; refills or tapering.

**Anti-features (do not build):** open-ended companionship chat; free-form LLM answers; missed-dose, side-effect or stop-medicine advice; interaction engine; mood or distress inference; silence-as-taken; pill-image recognition; configurable per-medicine reminder rules; impersonating family or doctor; gamified scores; alert on every missed dose; storing prescriptions or recordings.

### Architecture Approach

Durable schedule store, tick that turns due items into calls, transport-agnostic deterministic dialog engine, thin provider adapters. The telephony transport is replaced by a browser page.

**Major components:**
1. **config / mode resolver** — per-capability live or demo (key present = live, empty = demo); `/api/capabilities` for the badge.
2. **clock** — only source of "now". `OffsetClock` = real time + persisted offset. Store UTC ISO-8601 with offset; display Asia/Kolkata.
3. **domain/ (pure)** — pattern parser, schedule generation, grouping, AC/PC offsets, end dates, matcher, duplicate check, correction application, adherence. Table-driven tests; eval imports it.
4. **providers/** — Vision, STT, TTS, LLM, Telephony Protocols; demo returns recorded real outputs for three samples, typed input, committed MP3. Registry picks implementations at boot.
5. **pii/** — Presidio scrubbing inside `ScrubbedLLM` so callers cannot get an unscrubbed LLM.
6. **pipeline/** — extraction (photo to matched medicines with field-level status), confirmation state machine (persisted `awaiting`; read-back after every change), corrections (closed `Correction` schema), finalize (one transaction, then delete photo).
7. **intents/** — fixed order: warning words; out-of-scope denylist; per-language phrase match within scope; LLM classify (live only); else UNKNOWN. Replies are DB-filled templates.
8. **calls/** — dose group lifecycle (PENDING, CALLING, TAKEN, DEFERRED, MISSED) via `tick()`; per-call dialog state machine; escalation computed from data.
9. **api/ + web/** — thin routers; three static pages plus `sse.js`. SSE is the doorbell; DB row is truth; pages refetch on (re)connect.

**Patterns:** DB-driven tick with virtual clock (one 5 s interval job, `max_instances=1`, `coalesce=True`; time travel sets offset then ticks immediately; no per-dose jobs). Server-driven dialog (`{state, say[], expects, quick_replies, ended}` per turn). Closed-world intents (LLM output is a `Literal` enum; invalid = UNKNOWN). Field-level provenance (`{value, confidence, source, status}`; no `confirmed` medicine with unresolved fields). Short write transactions; projection and log in same transaction; no transaction held across `await`.

**Build order:** config, clock, DB, provider protocols and demo, `domain/schedule` with tests, extraction and matching, confirmation, finalize, intents, dialog and tick, escalation, dashboard, Ask Nadi, eval.

### Critical Pitfalls

1. **Confirmation rubber-stamped ("haan" to everything).** Prevent: one medicine per turn in fixed slot order, shown next to photo; closed-choice restatement for risky fields (sound-alike, strength outside allowed set, low confidence, unmatched brand, unusual pattern, non-tablet); read back after every correction; record restated vs bare-yes; summary before "Confirm".
2. **Strength, unit and notation misreads.** (500 vs 650; mg vs mcg; suffixes -D, -SP, -MR, -XR; OD = right eye on drops; durations; syrup/insulin/drops; weekly or tapering.) Prevent: deterministic shorthand parser is source of truth; vision transcribes raw text only; confidence from checks (brand in list, strength allowed, pattern parsed, form, duration); explicit "unsupported, ask doctor or pharmacist"; never default to daily; speak units in full.
3. **Fuzzy matching picks the wrong drug.** `WRatio`/`partial_ratio` return ~100 on subset names (Pan vs Pan-D). Prevent: plain `ratio` on normalised names; exact normalised match with strength agreeing is the only auto-accept; near match to restatement; below band to "I can't find that name"; strip check strictest tier with echo-back; 15-name negative set asserted in CI; `sound_alike.csv` from ISMP lists, sources marked.
4. **Schedule engine bugs.** Container TZ is UTC; IST half-hour offset; naive datetimes; time arithmetic on `time`; AC/PC rolling past midnight. Prevent: `clock.py` first; `datetime.combine` with tzinfo; expectation table written from spec before code, run under `TZ=UTC` and fixed clock, half-hour case; on restart mark long-overdue groups missed without calling.
5. **Scheduler duplicates and time travel.** Prevent: single worker; one heartbeat; atomic claim `UPDATE ... WHERE status=...`; unique (patient, due_at); persisted offset with visible banner; test two instances against one DB produce one call per slot.
6. **Silent canned fallback and demo drift.** Prevent: canned output only when demo and image hash matches one of three samples; other uploads say so; fixtures are recorded real Sarvam output validated by same schema; live path runs each phase.
7. **`docker compose up` fails on fresh clone.** Missing `.env`; curl healthcheck (absent in slim); binding 127.0.0.1; volume masking data; `.gitignore` excluding samples/CSVs; Compose older than 2.24. Prevent: `${VAR:-}` defaults plus `env_file required: false`; Python healthcheck; volume only at `/code/data/runtime`; `--host 0.0.0.0`; clean clone from GitHub, no `.env`, before final day.
8. **Warning symptoms checked in one path only.** Prevent: warning screen first on every transcript in every state; native review of Hindi warning words including colloquial and STT-mangled forms; spoken reply always plays even if caregiver alert fails; "call 108 or 112 if serious" is a decision to confirm.
9. **Consent and regulatory overclaims.** Prevent: two booleans (`patient_agreed_calls`, `caregiver_may_view`); welcome call asks patient and honours "no" before disclosing medicines; automated-assistant line on every call; opt-out intent per language; "designed around DPDP principles", not "compliant".
10. **Deck claims exceed code.** Prevent: claims table with proving test per claim, frozen at code freeze; n stated on all accuracy figures; 30 utterances written independently (ideally Hindi speaker) before reading phrase files.

---

## Implications for Roadmap

Four phases in the 4-day window (Fri 27 to Mon 30 Nov; freeze Mon 2 PM; deadline 11:59 PM IST).

### Phase 1: Foundations, Live Probes, Demo Shell (Fri 27)
**Rationale:** Everything depends on clock, provider seams, ticker and no-key demo. Day-1 spikes are cheap and high-value: Document AI single-image and array shape, Saaras browser formats, Bulbul Hindi voice, Docker build size and arm64.
**Delivers:** config and capability resolver, `/health`, `/api/capabilities`, mode badge; `clock.py`, full `schema.sql`, EventBus, single-worker ticker; Protocols and demo implementations and registry; SSE ping-pong (ring, Answer unlocks audio, reconnect recovery); Dockerfile (slim, deps first, non-root, one worker), compose with `${VAR:-}` defaults, Python healthcheck, volume at `/code/data/runtime`; `.gitignore`/`.dockerignore` in first commit; spike outputs recorded in `.planning/`.
**Avoids:** P6, P7, P9, P14, P16, P17, P19, P20, M5.
**Uses:** FastAPI, Uvicorn, pydantic, httpx, APScheduler, tzdata, SQLite WAL, Compose.

### Phase 2: Setup Flow (Sat 28)
**Rationale:** Core value (photo to voice confirmation to schedule) depends on pure engine and matcher being right before UI.
**Delivers:** `domain/patterns` and `domain/schedule` with expectation tables (IST, UTC container, half-hour, midnight); unsupported patterns return "cannot schedule"; `drug_matcher` tiers with negative set and sound-alike rules; duplicate caution on curated list; Document AI adapter (poll with timeout, progress UI, 429 backoff) plus fixtures; `pipeline/extraction` with derived confidence; confirmation state machine (one medicine per turn; restatement for risky fields; read-back after each correction; typed and clicked take same path); deterministic correction grammar plus closed schema; finalize (one transaction, slots and groups, delete photo, janitor); consent booleans; profile with meal times as visible confirmation; English and Hindi through live path with cached MP3; Presidio and LLM correction last (optional).
**Avoids:** P1, P2, P3, P4, P5, P6, P13.

### Phase 3: Calls, Ask Nadi, Dashboard (Sun 29)
**Rationale:** Calls act only on confirmed data; intents and warning path must exist before dose replies and Ask Nadi.
**Delivers:** deterministic intents (warning first, out-of-scope denylist, per-language phrases with negative twins and question-bound polarity, opt-out); welcome and dose dialogs; `tick()` with atomic claims; one re-call at 15 min; time travel and end-to-end path; two-consecutive-missed escalation to alert row (dedupe key per incident) and SSE; warning alert on every transcript; dashboard read models (confirmed, pending, missed, no response; upcoming; alerts with acknowledge); Ask Nadi handlers (which tablet now, food, purpose via template, "I took it", deferral); strip check typed in demo; silence guard; echo-back before recording taken; half-duplex.
**Avoids:** P7, P8, P9, P11, P12, P15.
**Cut order if behind:** real telephony (not built), caregiver voice query, days-left, live LLM fallback (keep behind interface), secondary-language depth.

### Phase 4: Ship (Mon 30)
**Rationale:** Deck is checked against code; eval and packaging are a phase.
**Delivers:** eval script importing `domain`, `pipeline`, `intents`: schedule tests; extraction accuracy per field before and after confirmation (recorded outputs); injected-wrong-strength test; intent accuracy on 30 utterances (deterministic vs LLM reported separately, n stated); negative matching set; latency p50/p95 live path; native review of Hindi phrases or explicit "not native-reviewed" label; README; `.env.example` with every variable empty; positioning line; claims table reconciled; deck wording review; gitleaks; `docker history`; `git ls-files` check; fresh clone from GitHub, `docker compose up --build` with no `.env`; end-to-end demo; image size measured.
**Avoids:** P16, P17, P19, P21, P22.

### Phase Ordering Rationale
- Foundations and spikes first: clock, scheduler and demo transport are cheap and everything depends on them; Document AI, audio and voice unknowns can invalidate design.
- Pure schedule and matching before UI: highest harm and testable without keys.
- Confirmation before calls: calls must act only on confirmed data.
- Intents before dialog and Ask Nadi: shared router and warning path.
- Eval and claims last: they measure what was built.

### Research Flags
**Live probing during Phase 1:** Document AI `extract` (single-image upload, array `annotations`, per-field confidence, latency, quality on three samples); Saaras acceptance end to end from Chrome desktop, Android Chrome, iPhone Safari; Bulbul speaker choice for en-IN and hi-IN, `enable_preprocessing` support on chosen model, Latin brand pronunciation in Hindi.
**Requirements decisions before Phase 2 code:** definition of missed and consecutive (per patient, across medicines); grouping rule (exact `due_at` recommended); AC and PC = 30 min; BD/TDS/QID/HS mapping; end-date inclusivity; default duration for open-ended courses.
**Standard patterns (skip research-phase):** Phase 1 ticker, SSE, Compose, FastAPI wiring; Phase 3 dialog and alert dedupe; Phase 4 eval scripting.

---

## Conflicts and Deviations

| # | Topic | Source A | Source B | Resolution |
|---|---|---|---|---|
| 1 | Sarvam Document AI per-field confidence | STACK: `extract` returns per-field `confidence` and bbox in `annotations` (HIGH, docs reading) | ARCHITECTURE: none documented; design derives (MEDIUM) | **UNRESOLVED.** Day-1 spike with real key. Always derive confidence from deterministic checks; use vendor confidence only as additional signal. Demo fixtures use same shape. |
| 2 | Audio before Saaras | PITFALLS: ffmpeg to 16 kHz mono WAV in image (~100 MB) | STACK: send blobs as-is; client-side WAV fallback (~40 lines JS) | Recommend STACK default; spike on Chrome, Android, iPhone; fallback client-side WAV; ffmpeg only dev-side for test audio. |
| 3 | Bulbul `enable_preprocessing` | STACK: set true for numbers and Latin brands in Hindi | PITFALLS (verified): not supported on v3 | Do not rely on it; own `speak_*` layer renders numbers and units; pin model; `dict_id` only for failing brands; verify in spike. |
| 4 | Document AI limits | STACK: 500 pages per request; 300 rpm | PITFALLS/ARCHITECTURE: 10 pages; 10 rpm | Backoff, caching by image hash; no rate claims in deck. |
| 5 | Presidio model | STACK: `no_op`, drop spaCy model | ARCHITECTURE/PITFALLS: small spaCy model | **DEVIATION: use `no_op`.** State limitation in README. |
| 6 | Tick interval | ARCHITECTURE: 5 s | PITFALLS: 30-60 s | Use 5 s. |
| 7 | Warning scope | PROJECT.md: under Ask Nadi | FEATURES/ARCH/PITFALLS: every transcript, first | Expansion: every transcript, first. |
| 8 | Consent | PROJECT.md: one checkbox | PITFALLS P13: two permissions | **DEVIATION recommended:** two booleans plus patient agreement on welcome call. |
| 9 | Recording cap | STACK: 15 s | PITFALLS: 25 s | Use 15 s. |
| 10 | Languages | PROJECT.md data constraint: `phrases_{ta,hi,en}` | User decision: en/hi v1 | Update PROJECT.md to `phrases_{hi,en}`; Tamil stretch. |
| 11 | Real telephony | PROJECT.md: optional | STACK/PITFALLS: not feasible | Simulated only; no real-call claims. |
| 12 | Sarvam LLM reasoning | STACK: `reasoning_effort: null` | PITFALLS: effort levels inconsistent | Reasoning off; read `content`; verify once in Phase 3. |

---

## Confidence Assessment

| Area | Confidence | Notes |
|---|---|---|
| Stack | MEDIUM-HIGH | Versions and wheels verified (HIGH); Presidio India recognizers verified locally (HIGH); Sarvam STT/TTS from docs (HIGH); Document AI and chat MEDIUM; image size unmeasured. |
| Features | MEDIUM | Competitor data from vendor and press; 99DOTS peer-reviewed (HIGH); elderly UX small studies (MEDIUM); Hindi phrases need native review. |
| Architecture | MEDIUM-HIGH | Patterns established (HIGH fit); Sarvam specifics UNVERIFIED in places. |
| Pitfalls | MEDIUM | Provider and Compose facts verified (HIGH); Indic speech and regulation domain reasoning (MEDIUM-LOW); TRAI details LOW. |

**Overall: MEDIUM.** Uncertainty concentrated in Sarvam Document AI on real prescriptions, browser audio acceptance, and Hindi speech and phrase quality. All three can be probed Day 1 with the real key.

### Gaps to Address
- Vendor per-field confidence: Day-1 spike; design supports derived confidence.
- Document AI array shape and single-image upload: Day-1 spike. Fallbacks: one-image ZIP; flat six-slot schema.
- Handwriting quality: vendor claims only; report n=3 honestly; fallback vision model behind interface, require per-field confidence and `null`.
- Browser audio acceptance: Day-1 device matrix; client-side WAV fallback.
- Bulbul voice and Hindi brand pronunciation: audition 2-3 speakers; pin in config; pre-generate demo audio from self-made content only.
- Hindi phrases and warning words: not native-reviewed; label in README unless reviewed; include negation twins ("nahi", "nahin", "abhi nahi") and English loanwords.
- Requirements decisions: missed and consecutive; grouping; AC/PC; BD/TDS/QID/HS; end-date rule; default duration.
- Emergency route wording (108/112): product decision; scripted line, not advice.
- Consent model: two booleans if adopted; update PROJECT.md.
- Problem statistics (1.8%, 75.2%, 40%, ~3 medicines): source file `claude/nadi_opd_research.md` is not in repo; label "from project brief, unverified" or remove.
- Competitor claims (99DOTS decline, Edesy 35-45%): vendor or unsourced; do not cite as Nadi benefit.
- Regulatory posture: "designed around DPDP principles"; "reminder and information tool, no medical advice". Do not claim CDSCO or TRAI compliance.
- Image size and build time: measure at first Compose build.
- STT, TTS and chat rate limits: not retrievable; 429 backoff and caching.

---

## Sources

**Primary (HIGH):** docs.sarvam.ai STT transcribe and keyterms; TTS convert; Document Intelligence parse and extract (schema, annotations). presidio.dataprivacystack.org supported entities; local presidio-analyzer 2.2.366 test. PyPI JSON API and dry-run resolution (2026-11-27). docs.docker.com Compose container-spec and file-watch. APScheduler 3.x FAQ.

**Secondary (MEDIUM):** docs.sarvam.ai models, Sarvam Vision and job lifecycle, languages-formats-limits (conflicting), chat-completions and reasoning-effort, Exotel and Instant Outbound (incomplete). MDN and WebKit notes on MediaRecorder and Safari 18.4. Competitor pages (Callie Care, Joy Calls, ElderVoice, CLOVA CareCall, Edesy, Iksha Labs, Khyaal, Emoha, Medisafe). Elderly voice-UX studies (Edinburgh, CMU GetGoing, speech-rate study, arXiv 2403.02421). McMaster dashboard study; arXiv 2512.03878. Telemedicine Practice Guidelines 2020 (summaries). Lancet Regional Health SE Asia 2024 LASA (news summary). DPDP Rules 2025 timeline (secondary). MIRAGE arXiv 2410.09729.

**Tertiary (LOW, validate):** TRAI TCCCPR third amendment (secondary, partly garbled). CDSCO MDSW guidance (medication reminders not addressed). Browser speechSynthesis Hindi/Tamil voice availability (community reports). Indic STT negation and number behaviour (domain reasoning).

---
*Research completed: 2026-11-27*
*Ready for roadmap: yes, with the conflicts table resolved or carried into the roadmap as spikes*
