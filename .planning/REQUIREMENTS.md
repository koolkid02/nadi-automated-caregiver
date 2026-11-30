# Requirements: Nadi

**Defined:** 2026-11-27
**Core Value:** Photo → voice confirmation → schedule. A caregiver photographs an Indian prescription, Nadi reads each medicine back aloud in Hindi or English, the caregiver confirms or corrects by voice, and a correct schedule comes out.

## v1 Requirements

Requirements for the hackathon submission (code freeze 30 Nov 2026, 2 PM IST). Each maps to a roadmap phase. Items marked *(cut if behind)* are v1 but first to drop, in the order given in PROJECT.md.

### Infrastructure & Demo Mode

- [x] **INFRA-01**: A judge can run `docker compose up` on a fresh clone with no `.env` and the app opens at `localhost:8000` in demo mode
- [x] **INFRA-02**: User sees a mode badge showing which capabilities (vision, speech-to-text, text-to-speech, LLM) are live and which are demo
- [x] **INFRA-03**: `.env.example` and README list every environment variable; no secret is ever committed
- [x] **INFRA-04**: Patients, schedules and adherence survive a container restart (SQLite on a Docker volume), and no dose call fires twice
- [x] **INFRA-05**: Demo user can press "time travel" to jump to the next dose slot, and the real scheduler runs that slot

### Patient Profile

- [x] **PROF-01**: Caregiver can create a patient profile with name, phone, language (English or Hindi), caregiver name and caregiver phone, on a mobile browser
- [x] **PROF-02**: Caregiver can set meal times (defaults: breakfast 8:00, lunch 13:30, dinner 20:30, bedtime 22:00)
- [x] **PROF-03**: Caregiver records two separate consents: "patient agrees to calls" and "caregiver may see adherence"

### Prescription Capture

- [ ] **RX-01**: Caregiver can upload or take a photo of a prescription from a mobile browser
- [ ] **RX-02**: Nadi extracts each medicine (brand, strength, form, dose count, pattern, food relation, duration) with a confidence for every field
- [ ] **RX-03**: In demo mode, caregiver picks one of 3 self-made sample prescriptions (printed, neat handwriting, messy), each with recorded extraction output
- [ ] **RX-04**: Each brand is matched against `drugs.csv` and shown with its generic ingredients (including FDC composition); unmatched names are flagged, never guessed
- [ ] **RX-05**: The prescription photo is deleted once the schedule is confirmed

### Voice Confirmation

- [x] **CONF-01**: Nadi reads back each medicine aloud, one at a time, in the caregiver's language, with the photo shown alongside
- [ ] **CONF-02**: Caregiver confirms ("correct / haan / theek hai") or corrects by voice ("500, not 650", "afternoon also", "5 days"), and the correction updates that medicine
- [x] **CONF-03**: Nadi reads the medicine back again after every correction
- [x] **CONF-04**: Low-confidence, unmatched or sound-alike fields are asked as a closed choice ("500 or 650?") and cannot be accepted by a bare "yes"
- [ ] **CONF-05**: A missing duration is asked ("How many days should this be taken?"); "ongoing" is an allowed answer
- [x] **CONF-06**: Caregiver can type or tap any answer instead of speaking
- [ ] **CONF-07**: When two medicines share an ingredient, Nadi speaks a caution ("Two medicines contain paracetamol — please confirm with your doctor") and gives no other advice
- [x] **CONF-08**: Caregiver sees a summary of all medicines and confirms it to create the schedule

### Schedule Engine

- [x] **SCHED-01**: Patterns 1-0-0, 0-1-0, 0-0-1, 1-0-1, 1-1-1, OD, BD, TDS, QID and HS map to dose times from the patient's meal times, in IST
- [ ] **SCHED-02**: Medicines are grouped per meal slot: before-food doses share one call 30 min before the meal, and after-food plus food-independent doses share one check-in 30 min after it
- [ ] **SCHED-03**: SOS medicines get no reminder, and Nadi explains this once
- [x] **SCHED-04**: Each medicine stops on its end date ("ongoing" has no end date)
- [x] **SCHED-05**: Unsupported patterns (weekly, tapering, insulin, drops, syrups) are flagged "I can't schedule this — please ask your doctor or pharmacist", never defaulted to daily
- [x] **SCHED-06**: The schedule engine passes unit tests from a hand-written expectation table, including a UTC container clock

### Chat + Call Setup (added 2026-11-28)

- [x] **SETUP-01**: The patient or caregiver sends the prescription in a text chat on the simulated phone, as a photo or as typed medicines; demo mode can send one of the 3 samples with one tap
- [x] **SETUP-02**: Only doubtful items (low confidence, unmatched, sound-alike, missing duration, unsupported) are asked to the sender in the chat, one at a time, as one-tap quick replies a bare "yes" cannot pass; confident items are not read out
- [x] **SETUP-03**: Nadi then calls the patient for setup: it says it is an automated assistant set up by the family, asks for agreement before naming any medicine, and asks the patient's meal times (voice, or tap a suggested time)
- [x] **SETUP-04**: On the setup call Nadi explains each medicine in plain words (when, how many, before/after food, a safe purpose) and tells the call plan grouped by call time; the same plan is sent to the chat as one message
- [x] **SETUP-05**: The patient's "yes" on the setup call (or a tap) confirms the plan, saves the schedule as active and deletes the photo; "no" stops all calls and notifies the caregiver. *(2026-11-29, 03-CONTEXT D-P6: for the demo a setup "no" is treated like "Not now" — nothing saved, "Call again" offered, no stop flag or refusal alert; stopping calls is by "stop calling me" on dose calls, CALL-11.)* *(The dose calls that ring from this schedule are Phase 3, CALL-07; until then Nadi must not say reminders have started.)*
- [x] **SETUP-06**: Time travel is shown only inside a clearly labelled "Demo controls" panel, never as a product control

### Calls

- [ ] **CALL-01**: Patient receives calls on a simulated phone in the browser: it rings, patient taps Answer, Nadi speaks, patient replies by voice or tap
- [x] **CALL-02**: Welcome call: Nadi says it is an automated assistant set up by the family and asks the patient to agree before naming any medicine; "no" stops all calls and notifies the caregiver *(2026-11-29, 03-CONTEXT D-P6: for the demo a setup "no" is treated like "Not now" — nothing saved, "Call again" offered, no stop or alert)*
- [x] **CALL-03**: After the patient agrees, the welcome call lists each medicine with plain timing and a safe purpose ("as advised by your doctor" for sensitive or multi-use medicines), and explains dose calls and that the patient can ask Nadi any time *(2026-11-28: the "can ask Nadi any time" clause is deferred to v2 with ASK-01; the setup call does not mention Ask Nadi.)*
- [x] **CALL-04**: Meal check-in is conversational: "Did you have your lunch?", then "What did you have?", then a warm scripted reply (prewritten templates, never LLM-generated) *(2026-11-30 user simplification: "What did you have?" and the warm reply are dropped; the call asks "Did you have your lunch?" then "Did you take your after-lunch medicines?", free-form voice)* *(brought back into Phase 3 on 2026-11-29: scripted conversation, templates only)*
- [x] **CALL-05**: If the patient has not eaten, Nadi reads out any before-food medicines to take now, says "Have your lunch, I'll call you again in 30 minutes", and calls back once 30 minutes later *(brought back into Phase 3 on 2026-11-29: scripted conversation, templates only. Adapted to the D-05 ring times, see 03-CONTEXT D-P5: before-food medicines are read on their own meal −30 call; "not eaten yet" on the after-food call gets "Have your lunch, I'll call you again in 30 minutes" and one call-back 30 minutes later)*
- [x] **CALL-06**: If the patient has eaten, Nadi says to take the after-food medicines in 30 minutes and calls 30 minutes later to remind them and collect "taken" *(brought back into Phase 3 on 2026-11-29: scripted conversation, templates only. Adapted to the D-05 ring times, see 03-CONTEXT D-P5: the after-food call already rings at meal +30, so "eaten" leads straight to the after-food medicines and "taken")*
- [x] **CALL-07**: A dose call names each medicine due, how many to take, and the food relation; "taken" gets "Thank you" and is recorded
- [x] **CALL-08**: "Not yet" during a dose call gets one re-call after 15 minutes
- [x] **CALL-09**: "Which one?" gets a description (brand and generic); "repeat" repeats the last message *(brought back into Phase 3 on 2026-11-29: scripted conversation, templates only)*
- [x] **CALL-10**: Silence or an unclear reply is never recorded as taken; after 2 unclear replies Nadi offers tap buttons
- [x] **CALL-11**: Patient can say "stop calling me" / "band karo" to stop all calls, and the caregiver is notified *(2026-11-29, D-P6: on dose and test calls; on the setup call it means "Not now", since no schedule exists yet)*

### Escalation

- [x] **ESC-01**: A dose slot counts as missed when the dose call and its re-call both end without "taken"; a "not eaten yet" answer on the first call does not count as a miss (its 30-minute call-back is the slot's one re-call)
- [x] **ESC-02**: Two consecutive missed slots raise one caregiver alert per incident (dashboard alert plus a simulated caregiver notification)

### Safety & Privacy

- [x] **SAFE-01**: Warning words (breathing trouble, chest pain, swelling, bleeding, fainting) are checked first on every reply in every call and in Ask Nadi; they trigger "Please see a doctor right now. If it is serious, call 108.", a caregiver alert and a dashboard flag *(Phase 3 covers dose, setup and test calls; the Ask Nadi clause is deferred to v2 with ASK-01)*
- [x] **SAFE-02**: Aadhaar, PAN, ABHA, mobile numbers and the patient's name are removed from any text before it is sent to an external LLM

### Voice

- [x] **VOICE-01**: Nadi speaks English and Hindi (Sarvam Bulbul when a key is present; pre-generated audio or browser speech in demo mode)
- [ ] **VOICE-02**: Nadi understands spoken English, Hindi and Hinglish replies (Saaras v4 in codemix mode, biased toward this patient's brand names)
- [ ] **VOICE-03**: User records with hold-to-talk, capped at 15 seconds

### Caregiver Dashboard

- [x] **DASH-01**: Caregiver sees today's doses for the patient as "confirmed by patient on call", pending, missed or no response (never "verified")
- [ ] **DASH-02**: Caregiver sees upcoming doses
- [x] **DASH-03**: Caregiver sees alerts (missed doses, warning symptoms, opt-out, refused consent) and can acknowledge them *(2026-11-29, D-P6: the setup "refused consent" alert is removed; a setup No is "Not now". Opt-out = "stop calling me" on a dose or test call)*

### Simple Patient Chat UI (added 2026-11-30)

- [x] **UI-01**: Opening the patient app (`/app`) shows one chat thread whose first Nadi message greets the registered patient by name, in their language, and asks for the prescription; there is no profile form on this screen
- [x] **UI-02**: The patient sends a prescription photo (camera) or picks a sample in the chat; Nadi reads it and asks only the doubtful or missing items as chat bubbles with big tap replies; each Nadi message is spoken aloud (committed Bulbul audio, or the browser voice with captions)
- [x] **UI-03**: The setup call and every dose call ring as a full-screen WhatsApp-style incoming call inside the same app (big green Answer, big red Decline); after a call ends, a one-line summary bubble appears in the chat
- [x] **UI-04**: After the schedule is saved the chat shows a short plan summary and invites questions; Nadi answers only within the saved plan (with a key: a strongly prompted LLM behind the PII scrubber with output checks and a fixed fallback line; without a key: fixed-intent answers from the plan). *(03.1-CONTEXT D-07 overrides the "no free-form LLM text to patients" rule for this feature only; the deck must say so honestly.)*
- [x] **UI-05**: The patient screen uses large text and large buttons and works at 375 px; the caregiver dashboard stays a separate page

### Evaluation & Ship

- [x] **EVAL-01**: `scripts/eval.py` reports per-field extraction accuracy on the 3 sample prescriptions, before and after voice confirmation
- [x] **EVAL-02**: `scripts/eval.py` reports intent accuracy on 30 labelled utterances, deterministic and LLM fallback separately, with n stated
- [x] **EVAL-03**: Schedule tests and a drug-matcher negative set (sound-alike and subset names) pass in the eval run
- [x] **EVAL-04**: `scripts/eval.py` reports per-stage latency (p50/p95) on the live path
- [x] **EVAL-05**: README is written, and a claims table maps every deck claim to the code or test that proves it

## v2 Requirements

Deferred. Tracked but not in the current roadmap.

### Languages

- **LANG-01**: Tamil across TTS, STT, phrase lists and warning words (stretch: only if time allows after Hindi is solid)
- **LANG-02**: Kannada, after Tamil
- **LANG-03**: Native-speaker review of every phrase and warning-word list

### Telephony & Channels

- **TEL-01**: Real outbound and inbound phone calls (Exotel / Sarvam Samvaad) behind the existing telephony interface, with calling-hours and DND rules
- **TEL-02**: SMS or push fallback for caregiver alerts

### Calls

- **CALL-12**: Automated-assistant disclosure on every call, not only the welcome call
- **CALL-13**: Configurable number of "not eaten yet" call-backs

### Calls and Ask Nadi (deferred from v1)

- **ASK-01**: Patient or caregiver can open Ask Nadi any time and ask by voice, or by typing as a fallback *(deferred 2026-11-28: Phase 3 slimmed to calls + alerts)*
- **ASK-02**: "Which tablet now?" gets the medicines due now or next, with the food relation *(deferred 2026-11-28: Phase 3 slimmed to calls + alerts)*
- **ASK-03**: "Read me the strip": the user says or types the brand on the strip, Nadi repeats what it heard, then answers "Yes, this is your morning tablet before breakfast", "Not due now" or "This is not on your prescription — please show your chemist"; only an exact name match counts as yes *(deferred 2026-11-28: Phase 3 slimmed to calls + alerts)*
- **ASK-04**: "Before or after food?" is answered from the schedule *(deferred 2026-11-28: Phase 3 slimmed to calls + alerts)*
- **ASK-05**: "What is it for?" is answered with safe wording from `drugs.csv` ("as advised by your doctor" for sensitive medicines) *(deferred 2026-11-28: Phase 3 slimmed to calls + alerts)*
- **ASK-06**: "I took it" records the current dose as taken *(deferred 2026-11-28: Phase 3 slimmed to calls + alerts)*
- **ASK-07**: "How many days left?" is answered per medicine *(cut if behind)* *(deferred 2026-11-28: Phase 3 slimmed to calls + alerts)*
- **ASK-08**: Caregiver can ask "Did Amma take her medicines today?" and hears today's confirmed and pending doses *(cut if behind)* *(deferred 2026-11-28: Phase 3 slimmed to calls + alerts)*
- **ASK-09**: Out-of-scope questions (missed dose, side effects, stopping, other medicines) get "Please ask your doctor or pharmacist." *(deferred 2026-11-28: Phase 3 slimmed to calls + alerts)*
- **ASK-10**: Intents are matched with per-language phrase lists first, and with an LLM limited to a fixed intent list only as a live-mode fallback; every spoken answer is a template filled from the prescription and schedule *(deferred 2026-11-28: Phase 3 slimmed to calls + alerts)*

### Dashboard

- **DASH-04**: 7-day adherence trend

## Out of Scope

| Feature | Reason |
|---------|--------|
| Doctor / clinic / pharmacist entry points | v1 needs no doctor involvement; roadmap |
| Real WhatsApp messaging | Roadmap; demo uses simulated notifications |
| ABDM / ABHA integration | Roadmap |
| Refills, tapering doses | Schedule engine stays simple and deterministic; tapering is flagged unsupported |
| IVR keypad | Voice and tap only |
| Multi-patient caregiver accounts | One patient per caregiver in v1 |
| Pill-appearance recognition | Strip check uses the brand name only |
| Open-ended companionship chat / free-form LLM replies | Safety: patient-facing text is always a template; meal chat is scripted |
| Any medical advice (missed-dose guidance, side effects, stopping, interactions) | Always deferred to the doctor or pharmacist |
| Drug-interaction engine | Only the duplicate-ingredient caution is in scope |
| Mood or health inference from voice | Not validated; out of product scope |
| Counting silence as "taken" | Research: false adherence data is worse than none |
| Imitating the doctor's or anyone's voice | Design rule: Nadi always speaks as itself |
| Storing prescriptions or call recordings | Photo deleted after confirmation; audio is not kept |
| Real patient prescriptions in the repo | Only 3 self-made sample images |
| spaCy `en_core_web_sm` model | Presidio's India checks are pattern-based; the patient name is scrubbed by direct substitution |

## Traceability

Which phases cover which requirements. Updated during roadmap creation.

| Requirement | Phase | Status |
|-------------|-------|--------|
| INFRA-01 | Phase 1 | Complete |
| INFRA-02 | Phase 1 | Complete |
| INFRA-03 | Phase 4 | Complete |
| INFRA-04 | Phase 3 | Complete |
| INFRA-05 | Phase 1 | Complete |
| PROF-01 | Phase 1 | Complete |
| PROF-02 | Phase 1 | Complete |
| PROF-03 | Phase 1 | Complete |
| RX-01 | Phase 2 | Pending |
| RX-02 | Phase 2 | Pending |
| RX-03 | Phase 1 | Pending |
| RX-04 | Phase 2 | Pending |
| RX-05 | Phase 2 | Pending |
| CONF-01 | Phase 2 | Complete |
| CONF-02 | Phase 2 | Pending |
| CONF-03 | Phase 2 | Complete |
| CONF-04 | Phase 2 | Complete |
| CONF-05 | Phase 2 | Pending |
| CONF-06 | Phase 2 | Complete |
| CONF-07 | Phase 2 | Pending |
| CONF-08 | Phase 2 | Complete |
| SCHED-01 | Phase 2 | Complete |
| SCHED-02 | Phase 2 | Pending |
| SCHED-03 | Phase 2 | Pending |
| SCHED-04 | Phase 2 | Complete |
| SCHED-05 | Phase 2 | Complete |
| SCHED-06 | Phase 2 | Complete |
| SETUP-01 | Phase 2.1 | Complete |
| SETUP-02 | Phase 2.1 | Complete |
| SETUP-03 | Phase 2.1 | Complete |
| SETUP-04 | Phase 2.1 | Complete |
| SETUP-05 | Phase 2.1 | Complete |
| SETUP-06 | Phase 2.1 | Complete |
| CALL-01 | Phase 1 | Pending |
| CALL-02 | Phase 2.1 | Complete |
| CALL-03 | Phase 2.1 | Complete |
| CALL-04 | Phase 3 | Complete |
| CALL-05 | Phase 3 | Complete |
| CALL-06 | Phase 3 | Complete |
| CALL-07 | Phase 3 | Complete |
| CALL-08 | Phase 3 | Complete |
| CALL-09 | Phase 3 | Complete |
| CALL-10 | Phase 3 | Complete |
| CALL-11 | Phase 3 | Complete |
| ESC-01 | Phase 3 | Complete |
| ESC-02 | Phase 3 | Complete |
| ASK-01 | v2 (deferred) | Deferred |
| ASK-02 | v2 (deferred) | Deferred |
| ASK-03 | v2 (deferred) | Deferred |
| ASK-04 | v2 (deferred) | Deferred |
| ASK-05 | v2 (deferred) | Deferred |
| ASK-06 | v2 (deferred) | Deferred |
| ASK-07 | v2 (deferred) | Deferred |
| ASK-08 | v2 (deferred) | Deferred |
| ASK-09 | v2 (deferred) | Deferred |
| ASK-10 | v2 (deferred) | Deferred |
| SAFE-01 | Phase 3 | Complete |
| SAFE-02 | Phase 2 | Complete |
| VOICE-01 | Phase 2 | Complete |
| VOICE-02 | Phase 2 | Pending |
| VOICE-03 | Phase 2 | Pending |
| DASH-01 | Phase 3 | Complete |
| DASH-02 | Phase 2 | Pending |
| DASH-03 | Phase 3 | Complete |
| UI-01 | Phase 03.1 | Complete |
| UI-02 | Phase 03.1 | Complete |
| UI-03 | Phase 03.1 | Complete |
| UI-04 | Phase 03.1 | Complete |
| UI-05 | Phase 03.1 | Complete |
| EVAL-01 | Phase 4 | Complete |
| EVAL-02 | Phase 4 | Complete |
| EVAL-03 | Phase 4 | Complete |
| EVAL-04 | Phase 4 | Complete |
| EVAL-05 | Phase 4 | Complete |

**Coverage:**
- v1 requirements: 64 total
- Mapped to phases: 64 (Phase 1: 8, Phase 2: 23, Phase 2.1: 8, Phase 3: 14, Phase 3.1: 5, Phase 4: 6)
- Unmapped: 0 ✓

---
*Requirements defined: 2026-11-27*
*Last updated: 2026-11-30: UI-01..UI-05 added for Phase 3.1 (Simple Patient Chat UI); earlier: 2026-11-29: CALL-04, CALL-05, CALL-06, CALL-09 brought back into Phase 3*
