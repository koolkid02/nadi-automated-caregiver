# Roadmap: Nadi

## Overview

Four days, four vertical slices, one per day from Fri 27 to Mon 30 Nov 2026 (code freeze Mon 2 PM IST, deadline 11:59 PM IST). Each phase ends with something you can click through in the browser. Phase 1 makes a no-keys `docker compose up` open a working shell: demo badge, patient profile, a sample prescription, and a simulated phone that rings. Phase 2 delivers the core value: photo, voice read-back and correction, then a confirmed, unit-tested schedule. Phase 3 brings the patient side to life with welcome, meal check-in and dose calls in English and Hindi, plus escalation, Ask Nadi, warning words and the caregiver dashboard. Phase 4 measures and packages what was built so every deck claim is backed by code or a test. Tamil, Kannada and real telephony are v2 and are not in this roadmap.

## Phases

**Phase Numbering:**
- Integer phases (1, 2, 3, 4): Planned milestone work
- Decimal phases (2.1, 2.2): Urgent insertions (marked with INSERTED)

Decimal phases appear between their surrounding integers in numeric order.

- [ ] **Phase 1: Skeleton + Demo Mode** - A no-keys `docker compose up` opens "Nadi — demo mode" with profile, sample prescriptions, time travel and a simulated phone that rings (Fri 27 Nov)
- [ ] **Phase 2: Setup Flow** - Photo to matched medicines to voice read-back and correction to a confirmed, unit-tested schedule (Sat 28 Nov)
- [ ] **Phase 2.1: Chat + Call Setup** (INSERTED) - Prescription photo or text in a chat, doubts answered by tap, then a setup call that asks meal times, explains each medicine and tells the call plan (Sat 28 – Sun 29 Nov)
- [ ] **Phase 3: Reminder Calls & Alerts** - Dose calls with taken / not yet and one re-call, missed-dose alert, warning words, today's doses on the dashboard (Sun 29 Nov)
- [ ] **Phase 03.1: Simple Patient Chat UI**
- [ ] **Phase 4: Ship** - Eval script, README, claims table and a fresh-clone test before the 2 PM IST code freeze (Mon 30 Nov)

## Phase Details

### Phase 1: Skeleton + Demo Mode
**Goal**: A judge with no API keys runs one command and clicks through a working Nadi shell: demo badge, patient profile, a sample prescription, and a simulated phone that rings when time-travelled to the next meal slot
**Mode:** mvp
**Depends on**: Nothing (first phase)
**Target day**: Fri 27 Nov
**Requirements**: INFRA-01, INFRA-02, INFRA-05, PROF-01, PROF-02, PROF-03, RX-03, CALL-01
**Success Criteria** (what must be TRUE):
  1. On a fresh clone with no `.env`, `docker compose up` opens `localhost:8000` showing "Nadi — demo mode", with a badge marking vision, speech-to-text, text-to-speech and LLM each as demo (each turns live when its key is present), and links to the Setup, Phone and Dashboard pages
  2. On a phone-sized browser the caregiver can save a patient profile (name, phone, English or Hindi, caregiver name and phone, meal times prefilled 8:00 / 13:30 / 20:30 / 22:00, two separate consent boxes), and it is still there after a page reload
  3. The caregiver can pick one of the 3 self-made sample prescriptions (printed, neat handwriting, messy) and see the photo next to its recorded extraction output
  4. Pressing "time travel" moves the clock to the next meal slot, the real scheduler picks it up, the simulated phone rings, the patient taps Answer, hears Nadi speak a test line, and taps a reply that the app shows as received
  5. Day-1 live probe results are saved in `.planning/` with a go or fallback decision for each: Sarvam Document AI extract on the 3 samples (output shape, per-field confidence, latency), Saaras on audio recorded in the browser (Chrome desktop, Android Chrome, iPhone Safari), and Bulbul English and Hindi speakers
**Also builds**: SQLite on the `nadi-data` volume, clock with persisted time-travel offset, single 5 s scheduler tick, provider interfaces (Vision, STT, TTS, LLM, Telephony) with demo implementations, stubbed data files (`drugs.csv`, `shorthand.json`, `sound_alike.csv`, `phrases_{hi,en}.json`, `warning_words.json`, `intents_*.json`), `.gitignore` / `.dockerignore` / `.env.example` in the first commit. Demo fixtures are the real recorded probe outputs.
**Workflow**: `/gsd-plan-phase 1 --skip-research --skip-verify`; YOLO mode for this phase only
**Plans**: 7/7 plans executed
- [x] 01-01-PLAN.md
- [x] 01-02-PLAN.md
- [x] 01-03-PLAN.md
- [x] 01-04-PLAN.md
- [x] 01-05-PLAN.md
- [x] 01-06-PLAN.md
- [x] 01-07-PLAN.md
**UI hint**: yes

### Phase 2: Setup Flow
**Goal**: A caregiver turns a prescription photo into a correct, confirmed dose schedule by listening to Nadi read each medicine back in English or Hindi and confirming or correcting it by voice or tap (the core value, end to end)
**Mode:** mvp
**Depends on**: Phase 1
**Target day**: Sat 28 Nov
**Requirements**: RX-01, RX-02, RX-04, RX-05, CONF-01, CONF-02, CONF-03, CONF-04, CONF-05, CONF-06, CONF-07, CONF-08, SCHED-01, SCHED-02, SCHED-03, SCHED-04, SCHED-05, SCHED-06, VOICE-01, VOICE-02, VOICE-03, SAFE-02, DASH-02
**Success Criteria** (what must be TRUE):
  1. The caregiver uploads or takes a prescription photo (live) or picks a sample (demo) and sees every medicine with brand, strength, form, dose count, pattern, food relation and duration, each with its confidence, plus the matched generic ingredients (including FDC composition); a name not in `drugs.csv` is flagged "I can't find that name", never guessed
  2. Nadi reads each medicine aloud, one at a time, in the caregiver's language (English or Hindi) beside the photo; the caregiver holds to talk (up to 15 s) and says "correct / haan / theek hai" or a correction like "500, not 650", "afternoon also" or "5 days" (or types or taps instead), and Nadi reads the updated medicine back
  3. Nadi never guesses: low-confidence, unmatched or sound-alike fields are asked as a closed choice ("500 or 650?") that a bare "yes" cannot pass, a missing duration is asked ("ongoing" is accepted), and unsupported patterns (weekly, tapering, insulin, drops, syrups) get "I can't schedule this — please ask your doctor or pharmacist"
  4. If two medicines share an ingredient, Nadi speaks only the caution ("Two medicines contain paracetamol — please confirm with your doctor"); the caregiver then confirms a summary whose dose times come from the patient's meal times in IST (grouped per meal slot, SOS with no reminder and a one-time explanation, end dates shown), the dashboard lists upcoming doses, and the photo is deleted
  5. Running the tests shows the schedule engine passing the hand-written expectation table (including under a UTC container clock), and shows that Aadhaar, PAN, ABHA, mobile numbers and the patient's name are removed from any text before it reaches the LLM
**Workflow**: `/gsd-plan-phase 2` (research on, plan check on); interactive mode
**Plans**: 13/13 plans executed in 9 waves (cut order if behind: 02-11 + 02-12 live upload, then Hindi breadth 02-08 Task 3 / 02-09 Task 2, then 02-10 LLM fallback, after which SC5's PII clause is amended)
**Wave 1**
- [x] 02-01-PLAN.md — Schedule engine: prescription shorthand to IST dose times, hand-written table under four timezones (wave 1)
- [x] 02-02-PLAN.md — Closed-world brand matcher, canonical ingredients, doubt policy, expanded drugs.csv (wave 1)
- [x] 02-03-PLAN.md — Hand-written labelled demo fixtures and honest capability text (wave 1)

**Wave 2** *(blocked on Wave 1 completion)*
- [x] 02-04-PLAN.md — Session core: model, extraction, reducer rules, read-back phrases, store with provenance (wave 2)

**Wave 3** *(blocked on Wave 2 completion)*
- [x] 02-05-PLAN.md — Tracer: sample to spoken read-back to tap confirm to saved schedule via API and UI, photo deleted (wave 3)

**Wave 4** *(blocked on Wave 3 completion)*
- [x] 02-06-PLAN.md — Summary dose times per meal slot, SOS once, unsupported never daily, duplicate caution, typed edits, add/remove (wave 4)
- [x] 02-07-PLAN.md — Dashboard upcoming doses with the hand-written label (wave 4)

**Wave 5** *(blocked on Wave 4 completion)*
- [x] 02-08-PLAN.md — Typed answers: EN/HI/Hinglish parser, lexicon, eval set n>=70 (wave 5)

**Wave 6** *(blocked on Wave 5 completion)*
- [x] 02-09-PLAN.md — Hold-to-talk answers (Saaras keyterms, honest demo) and read-back language switch (wave 6)
- [x] 02-10-PLAN.md — LLM fallback behind the PII scrubber (SAFE-02), WIRED llm (wave 6)

**Wave 7** *(blocked on Wave 6 completion)*
- [x] 02-11-PLAN.md — Live photo upload: Document AI job, progress, 90 s hard timeout, clean JPEG storage (wave 7)

**Wave 8** *(blocked on Wave 7 completion)*
- [x] 02-12-PLAN.md — Vision failure policy (D-18), Retake / Type the medicines, demo upload message, WIRED vision (wave 8)

**Wave 9** *(blocked on Wave 8 completion)*
- [x] 02-13-PLAN.md — Demo audio and composition spot-check (developer checkpoint), Phase 2 smoke and fresh-clone proof (wave 9)
**UI hint**: yes

### Phase 2.1: Chat + Call Setup (INSERTED)
**Goal**: Setup is easy: the patient or caregiver sends the prescription (photo or typed text) in a chat on the simulated phone, answers any doubtful item with one tap, and Nadi then calls the patient to ask their meal times, explain each medicine and why, and tell them when it will call; the patient's "yes" starts the reminders
**Why inserted**: User and doctor feedback after Phase 2 (2026-11-28): the read-aloud confirmation page made setup heavy and could make a patient wary; a call is easier for an elderly patient to take in. Doctors write and draw on paper, so the photo stays the entry point, and trust depends on good transcription, so doubtful items are still asked (to the sender, in the chat). Reuses the Phase 2 engine (extraction, matcher, doubt policy, schedule engine, utterance parser, PII scrub, photo lifecycle) and the Phase 1 simulated phone.
**Mode:** mvp
**Depends on**: Phase 2
**Target day**: Sat 28 – Sun 29 Nov
**Requirements**: SETUP-01, SETUP-02, SETUP-03, SETUP-04, SETUP-05, SETUP-06, CALL-02, CALL-03
**Success Criteria** (what must be TRUE):
  1. On the phone, a chat lets the patient or caregiver send a prescription photo or type the medicines; demo mode sends one of the 3 samples with one tap
  2. Only doubtful items are asked in the chat, one at a time, as one-tap quick replies; a bare "yes" never passes a doubt; confident items are never read out one by one
  3. Nadi then calls the patient: discloses it is an automated assistant set up by the family and asks agreement before naming any medicine ("no" stops all calls and notifies the caregiver; *2026-11-29, D-P6: now treated as "Not now"*), then asks breakfast, lunch, dinner and bedtime by voice or tap
  4. On the call Nadi explains each medicine in plain words and tells the plan grouped by call time (e.g. "I'll call you at 7:30 for Pan 40, before breakfast, and at 8:30 for Dolo 650, after breakfast"); the same plan appears in the chat as one message
  5. The patient's "yes" saves the schedule, deletes the photo and shows upcoming doses; nothing is guessed or defaulted to daily; time travel lives only in a labelled "Demo controls" panel; the no-key fresh clone runs chat → setup call → schedule end to end
**Plans**: 7/7 plans executed in 7 waves (sequential on main; every plan after 01 touches the chat)
**Wave 1**
- [x] 02.1-01-PLAN.md — Engine: chat mode in the reducer (only doubts asked), the pure setup-call script (agreement, meal times, explanations, plan by call time), phrases, setup_calls table, honest Yes line (wave 1)

**Wave 2** *(blocked on Wave 1 completion)*
- [x] 02.1-02-PLAN.md — Tracer: sample in the chat, doubt taps, setup call by tap on the phone, Yes saves the schedule, deletes the photo and posts the plan in the chat (wave 2)

**Wave 3** *(blocked on Wave 2 completion)*
- [x] 02.1-03-PLAN.md — No stops all calls and notifies the caregiver (alert, dashboard Setup call card); Not now and no answer offer Call again (wave 3)

**Wave 4** *(blocked on Wave 3 completion)*
- [x] 02.1-04-PLAN.md — Typed medicines in the chat (TDD parser table), typed answers, Change something (edit, remove, add) (wave 4)

**Wave 5** *(blocked on Wave 4 completion)*
- [x] 02.1-05-PLAN.md — Live photo in the chat, the chat as the only setup path, time travel inside a labelled Demo controls panel (wave 5)

**Wave 6** *(blocked on Wave 5 completion)*
- [x] 02.1-06-PLAN.md — Voice replies on the setup call (spoken-time table, never-a-yes rules, live-only meal-time LLM fallback) and the full Hindi call (wave 6)

**Wave 7** *(blocked on Wave 6 completion)*
- [x] 02.1-07-PLAN.md — Setup-call demo audio (developer pregen checkpoint), Phase 2.1 smoke and fresh-clone proof, every end-of-phase human check (wave 7)
**UI hint**: yes

### Phase 3: Reminder Calls & Alerts
**Goal**: After setup the patient never misses a dose: Nadi calls at each dose time, records "taken", calls back once on "not yet", and alerts the caregiver when doses are missed or a warning symptom is mentioned
**Mode:** mvp
**Depends on**: Phase 2.1
**Target day**: Sun 29 Nov
**Requirements**: CALL-04, CALL-05, CALL-06, CALL-07, CALL-08, CALL-09, CALL-10, CALL-11, ESC-01, ESC-02, SAFE-01, DASH-01, DASH-03, INFRA-04
**Success Criteria** (what must be TRUE):
  1. "Stop calling me" / "band karo" on any call stops all calls and notifies the caregiver (the consent and medicine explanation now happen on the Phase 2.1 setup call) *(2026-11-29, D-P6: on the setup call it means "Not now")*
  2. At each dose time (before-food at meal −30 min, after-food and food-independent at meal +30 min) the phone rings; Nadi names each medicine due, how many and the food relation; "taken" gets "Thank you" and is recorded
  3. "Not yet" gets one re-call after 15 minutes; silence or an unclear reply is never recorded as taken (after 2 unclear replies tap buttons appear); a dose call and its re-call both ending without "taken" is a missed slot, and two missed slots in a row raise exactly one caregiver alert
  4. Any warning word (breathing trouble, chest pain, swelling, bleeding, fainting) on any call gets "Please see a doctor right now. If it is serious, call 108." plus a caregiver alert and a dashboard flag
  5. The dashboard shows today's doses as "confirmed by patient on call", pending, missed or no response, with alerts that can be acknowledged; after a container restart nothing is lost and no call rings twice
**Deferred to v2 (2026-11-28)**: all of Ask Nadi (ASK-01..10). *(2026-11-29: the scripted meal conversation CALL-04..06 and "which one? / repeat" CALL-09 were brought back into Phase 3.)*
**Workflow**: `/gsd-plan-phase 3` (research on, plan check on); interactive mode
**Plans**: 7/7 plans executed in 4 waves (revision 1 adds D-P5 conversation, D-P6 setup No = Not now, D-P7 hands-free voice loop)
**Wave 1**
- [x] 03-01-PLAN.md — Tracer: Next slot rings a dose call that names the medicines and Taken by tap is recorded; Not yet gets one re-call; missed / no response; no double ring across restarts (wave 1)

**Wave 2** *(blocked on Wave 1 completion)*
- [x] 03-02-PLAN.md — Voice Taken / Not yet on the dose call with unclear asked again; warning words (108 line + alert) and "stop calling me" on the dose call (wave 2)
- [x] 03-03-PLAN.md — Two missed slots raise one caregiver alert per incident; Today's doses card; Alerts card with Acknowledge; warnings and stop requests never hidden by consent (wave 2)
- [x] 03-04-PLAN.md — D-P6: a No or "stop calling me" on the setup call is Not now; setup-refusal stop, alert and card removed; 02.1 tests rewritten (wave 2)

**Wave 3** *(blocked on Wave 2 completion)*
- [x] 03-05-PLAN.md — D-P5 scripted meal conversation, 30-minute call-back, repeat and which-one; D-P7 unclear-only LLM understanding, no_speech and timing header on dose calls (wave 3)
- [x] 03-06-PLAN.md — Warning words on the setup and test calls, stop on the test call, WR-04 kind guards; no_speech, keyterms and timing on the setup call (wave 3)

**Wave 4** *(blocked on Wave 3 completion)*
- ~~03-07 hands-free loop~~ — moved out 30 Nov (user decision): the new WhatsApp-style patient UI (Phase 3.1) replaces the old phone screen; plan kept in .planning/backlog/03-07-hands-free-loop-PLAN.md
- [x] 03-08-PLAN.md — Smoke across a container restart, plan-line truth (WR-08) and WR-09 pin, dose-call and conversation lines in the pregen set, developer Bulbul pregen checkpoint (wave 4)
**UI hint**: yes

### Phase 03.1: Simple Patient Chat UI (INSERTED)

**Goal:** An elderly patient uses Nadi on one WhatsApp-style screen: Nadi greets them by name and asks for the prescription, reads it, asks only what is missing, rings them for the setup call and the dose calls as full-screen incoming calls inside the same app, and answers their questions about the plan
**Mode:** mvp
**Requirements**: UI-01, UI-02, UI-03, UI-04, UI-05
**Depends on:** Phase 3
**Success Criteria** (what must be TRUE):
  1. Opening the patient app shows one chat thread; Nadi's first message greets the registered patient by name and asks for the prescription (no profile form on this screen)
  2. The patient sends a photo (or picks a sample) in the chat; Nadi reads it and asks only the doubtful or missing items, as chat bubbles with big tap replies, each Nadi message spoken aloud
  3. The setup call and every dose call ring as a full-screen WhatsApp-style incoming call in the same app; after a call, a one-line summary bubble appears in the chat
  4. After the schedule is saved, the chat shows a short plan summary, and the patient can ask questions; Nadi answers only within the saved plan (strongly prompted LLM with checks, fixed fallback line otherwise; no key: fixed answers)
  5. Large text and buttons, works at 375 px; the caregiver dashboard stays a separate page
**Plans:** 3/3 plans executed in 3 waves (sequential: every plan after 01 extends the patient screen the one before built)

**Wave 1**
- [x] 03.1-01-PLAN.md — Tracer: /app opens with Nadi's greeting by name; sample or camera photo; doubts as big taps; each Nadi bubble spoken; the setup call as a full-screen incoming call (wave 1)

**Wave 2** *(blocked on Wave 1 completion)*
- [x] 03.1-02-PLAN.md — Dose calls on the same full-screen call, one-line call summaries, plan summary and invite, collapsed Demo menu (wave 2)

**Wave 3** *(blocked on Wave 2 completion)*
- [x] 03.1-03-PLAN.md — Questions scoped to the saved plan: warning words first, no-key intents, checked model answers, chips, typed and spoken (wave 3)

### Phase 4: Ship
**Goal**: A judge can clone the public repo, run it with no keys, and check every claim in the deck against a number or test the code produces, all before the 2 PM IST code freeze on 30 Nov
**Mode:** mvp
**Depends on**: Phase 3
**Target day**: Mon 30 Nov (code freeze 2 PM IST; deadline 11:59 PM IST)
**Requirements**: INFRA-03, EVAL-01, EVAL-02, EVAL-03, EVAL-04, EVAL-05
**Success Criteria** (what must be TRUE):
  1. `python scripts/eval.py` prints per-field extraction accuracy on the 3 sample prescriptions before and after voice confirmation, intent accuracy on 30 labelled utterances (deterministic and LLM fallback reported separately, n stated), a pass for the schedule tests and the drug-matcher negative set (sound-alike and subset names), and p50/p95 latency per stage on the live path
  2. The README (written by voice) explains how to run and try the demo, both the README and `.env.example` list every environment variable, and a secret scan of the repo and its git history finds no key
  3. A claims table maps every deck claim to the code or test that proves it, and any claim without proof is dropped from the deck
  4. A fresh clone from GitHub with no `.env` runs `docker compose up --build` and the full demo path works end to end: sample prescription, voice confirmation, welcome call, dose call, Ask Nadi and caregiver adherence
**Workflow**: `/gsd-plan-phase 4 --skip-research --skip-verify`; interactive mode; fixes found after Phase 3 go through `/gsd-quick`. Deck and video are outside GSD.
**Plans**: 1/2 plans executed in 2 waves (30 Nov, no research, no plan check; about 2 hours of execution before the 2 PM IST freeze; the one live-key step is the final checkpoint of 04-02)
**Wave 1**
- [x] 04-01-PLAN.md — Eval: `scripts/eval.py` (tracer: deterministic intents; then extraction before/after, matcher negatives, schedule tests; then the live LLM-fallback and p50/p95 sections built and tested with fakes) and the committed no-key `data/eval/RESULTS.md` (wave 1)

**Wave 2** *(blocked on Wave 1 completion)*
- [ ] 04-02-PLAN.md — Ship: README, claims table (CLAIMS.md), complete `.env.example`, secret scan of repo and history, fresh-clone smoke extended to the patient app and the eval, then one developer checkpoint for the live eval run (wave 2)

## Progress

**Execution Order:**
Phases execute in numeric order: 1 → 2 → 2.1 → 3 → 4

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 1. Skeleton + Demo Mode | 7/7 | In Progress | - |
| 2. Setup Flow | 13/13 | In Progress | - |
| 2.1. Chat + Call Setup (INSERTED) | 7/7 | In Progress | - |
| 3. Reminder Calls & Alerts | 7/7 | In Progress | - |
| 4. Ship | 1/2 | In Progress | - |

**Coverage:** 63/63 v1 requirements mapped (see REQUIREMENTS.md Traceability)
