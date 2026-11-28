# Nadi

## What This Is

Nadi is a proactive + reactive voice medicine companion for elderly Indian patients and their caregivers. A caregiver photographs the prescription; Nadi reads every medicine back aloud in the caregiver's language, takes voice corrections, and builds a dose schedule. Nadi then calls the patient at dose times in their language, listens for "taken", escalates missed doses to the caregiver, and answers questions about this prescription any time ("Ask Nadi").

One-liner: **"The prescription that talks: it calls you when it's time, and answers when you ask — in your language."**

Built for the Wispr Flow hackathon, by voice with Wispr Flow.

## Core Value

**Never miss a dose: a simple chat setup, then Nadi calls at the right times.** The patient or caregiver sends the prescription (photo or typed text) in a chat; Nadi replies with one plan ("These are the times I will call you"), asks only about items it is not sure of, and one tap confirms. Nadi then calls the patient at each dose time, records "taken", calls back once on "not yet", and alerts the caregiver when doses are missed. If everything else is cut, chat setup → plan → reminder call → "taken" must work end to end.

*Changed 2026-11-28 after Phase 2 (user + doctor feedback): setup must be easy; reading every medicine aloud during setup was too heavy. Explaining each medicine moves to the welcome call. The Phase 2 engine (extraction, matching, doubt rules, schedule, parser, PII scrub) is reused.*

## Business Context

- **Customer**: Caregivers (adult children) of elderly Indian outpatients; patient is the call recipient
- **Revenue model**: Not in hackathon scope (positioning: hospitals already buy reminder calls — Edesy, Iksha Labs)
- **Success metric**: Hackathon demo — one core flow end to end; deck claims must match what code does
- **Strategy notes**: `nadi_gsd_brief.md` (v3, 27 Nov 2026) is the source of truth for scope

## Requirements

### Validated

(None yet — ship to validate)

### Active

**A. Setup (caregiver, web, mobile-first)**
- [ ] Patient profile: name, phone, language (en/hi in v1; ta, kn stretch), meal times (defaults breakfast 8:00, lunch 13:30, dinner 20:30, bedtime 22:00), caregiver name + phone, consent checkbox
- [ ] Upload/take prescription photo → vision model extracts per-medicine JSON {brand, strength, form, dose_count, pattern, food, duration_days, per-field confidence}
- [ ] Match each brand against `drugs.csv` (rapidfuzz + metaphone); attach generic ingredients (incl. FDC composition), patient_purpose, sensitivity
- [ ] Voice confirmation loop: TTS read-back per medicine in caregiver's language; "correct / haan / aamaa" or spoken corrections ("500, not 650", "afternoon also", "5 days") parsed into the JSON; low-confidence/unmatched fields asked, never guessed; typed edit fallback
- [ ] Duplicate-ingredient check across FDCs → spoken caution only ("Two medicines contain paracetamol — please confirm with your doctor")
- [ ] Confirm → schedule generated → welcome call to patient

**B. Schedule engine (deterministic, unit-tested)**
- [ ] Map 1-0-0 / 0-1-0 / 0-0-1 / 1-0-1 / 1-1-1, OD/BD/TDS/QID, HS = bedtime to meal-based times; AC = 30 min before meal, PC = after meal; SOS = no reminder (explained once); per-medicine end dates; medicines due together grouped into one call

**C. Proactive calls (patient)**
- [ ] Welcome call: identifies as automated assistant set up by family; lists medicines with plain timing + safe purpose ("as advised by your doctor" for sensitive/multi-use); explains dose calls and call-any-time
- [ ] Dose call: medicines due, count, food relation; replies: taken → "Thank you" + record; not yet → one re-call after 15 min; "which one…" → brand + generic description; "repeat"; other → "Please ask your doctor or pharmacist."
- [ ] Two consecutive missed confirmations → caregiver call/notification

**D. Reactive "Ask Nadi" (patient or caregiver)**
- [ ] Patient intents answered only from this prescription + schedule + approved data: which tablet now; read me the strip (brand → match → due now / not due / not on prescription); days left; before/after food; what is it for (safe wording); "I took it"
- [ ] Caregiver intent: "Did Amma take her medicines today?" → today's confirmed/pending doses
- [ ] Out-of-scope questions (missed dose, side effects, stopping, other medicines) → "Please ask your doctor or pharmacist."
- [ ] Warning-symptom words (breathing trouble, chest pain, swelling, bleeding, fainting) → "Please see a doctor right now" + caregiver alert + dashboard flag
- [ ] Intent detection: deterministic per-language phrase matching first; LLM classifier fallback with fixed intent list + strict JSON; never free-form LLM answers to patients

**E. Caregiver dashboard**
- [ ] Per-patient adherence (confirmed / due), upcoming doses, alerts

**Demo mode (required, no keys)**
- [ ] "Demo mode" badge; 3 sample prescriptions with pre-computed vision output; confirmation loop accepts clicked/typed answers without STT; schedule engine runs for real; "time travel" control jumps to next dose slot; simulated calls via pre-generated audio or browser speechSynthesis; Ask Nadi accepts typed questions

**Ship**
- [ ] `docker compose up` on a fresh clone with no `.env` opens the app in demo mode
- [ ] Eval script: extraction accuracy on sample Rx before/after voice confirmation; schedule tests; intent accuracy on 30 utterances; latency
- [ ] README (written by voice) + `.env.example` list every variable

### Out of Scope

- Doctor / clinic / pharmacist entry points — roadmap; no doctor involvement needed for v1
- Real WhatsApp messaging — roadmap
- ABDM / ABHA integration — roadmap
- Refills, tapering doses — schedule engine kept simple and deterministic
- IVR keypad, SMS fallback — voice-only for v1
- Multi-patient caregiver accounts — one patient per caregiver in demo
- Pill-appearance recognition — strip check uses brand name only
- Medical advice of any kind (missed-dose guidance, side effects, stopping) — always deferred to doctor/pharmacist
- Free-form LLM answers to patients — safety; intents only
- Voice imitation of doctor or anyone — Nadi always identifies as an automated assistant
- Real patient prescriptions in repo — only 3 self-made sample images
- Redis / multi-container setup — one service is fewer things to break

## Context

**Problem evidence** (from brief; cited source `claude/nadi_opd_research.md` is not in this repo):
- 1.8% of 500 Delhi outpatients had complete knowledge of their medicines; 75.2% couldn't read English
- Only 40% understood dosing frequency (eastern India, 380 patients)
- ~3 medicines per OPD prescription (2.5–3.7) → 6–9 doses/day; most prescriptions handwritten

**Positioning:** Global AI phone companions (Callie Care, Joy Calls, ElderVoice, Naver Talking Buddy) prove seniors engage with AI calls; Indian voice-AI platforms (Edesy, Iksha Labs) prove hospitals buy reminder calls; Khyaal/Emoha do reminders with human staff; 99DOTS proves call-based adherence in India (engagement is its weakness). Nadi's corner: setup by photo + voice confirmation (no forms), Indian languages, understands Indian prescriptions (brands, 1-0-1, AC/PC, FDC ingredients), reactive Q&A grounded in the prescription, strip check, plain phone call, caregiver loop.

**Design rules:**
- Nadi always identifies itself as an automated assistant; never imitates any voice
- No doctor involvement needed
- Patient voice processed only in calls the patient takes part in; nothing recorded in the clinic

**Environment:** Sarvam API key is available locally in `.env` (never read into conversation, never committed), so live vision/STT/TTS/LLM can be tested from Phase 2. Built by voice with Wispr Flow; developer mostly vibe-codes, so plans should be small, explained steps.

## Constraints

- **Timeline**: Deadline 30 Nov 2026, 11:59 PM IST; code freeze target 30 Nov, 2 PM — 4 days from init (Fri 27 → Mon 30)
- **Run**: `docker compose up` must start the app on a fresh clone with NO API keys (demo mode) — judges will run it
- **Security**: Public repo, no secrets; `.env.example` + README list every variable; `.env` gitignored
- **Honesty**: Deck is checked against code — only claim what's built, only build what's claimed
- **Tech stack**: Python 3.11, FastAPI + plain HTML/JS on port 8000; APScheduler in-process; SQLite on a Docker volume
- **AI providers**: Sarvam Vision (OCR, behind interface; general vision LLM fallback), Saaras v4 STT (`keyterms` = patient's brand names), Bulbul TTS, Sarvam 105B LLM (strict JSON) for correction parsing + intent fallback
- **Matching**: rapidfuzz + metaphone vs `drugs.csv`; sound-alike pairs from `sound_alike.csv` always confirmed
- **PII**: Presidio (IN_AADHAAR, IN_PAN, custom IN_ABHA, IN_MOBILE) before any text goes to an external LLM; prescription photo stored only until confirmation, then deleted
- **Telephony**: Simulated in-browser phone (incoming + outgoing) is the core demo; real calls (Sarvam Samvaad / Exotel) optional behind provider interface when keys exist
- **Data**: `/data` holds `drugs.csv`, `shorthand.json`, `sound_alike.csv`, `phrases_{hi,en}.json` (ta/kn later), `warning_words.json`, `intents_*.json` — only publishable data
- **Languages**: English + Hindi are v1 (polished, tested). Tamil, then Kannada, only if time allows — never claimed in the deck unless built and tested

## Key Decisions

| Decision | Rationale | Outcome |
|----------|-----------|---------|
| Pivot from doctor copilot to patient/caregiver companion (brief v3) | Evidence that patients don't understand their prescriptions; no doctor dependency | — Pending |
| Docker's official Compose pattern instead of an organiser template (none exists) | Standard, well-documented; `docker compose up --watch` for fast iteration | — Pending |
| Compose uses defaults (`${APP_PORT:-8000}`) and `env_file: required: false` | Fresh clone has no `.env`; must still start in demo mode | — Pending |
| `python:3.11-slim`, not Alpine | Presidio/spaCy/audio libs install badly on Alpine | — Pending |
| One service, no Redis; SQLite on `nadi-data` volume at `/code/data/runtime`; `/health` healthcheck | Scheduler in-process; fewer moving parts | — Pending |
| Simulated browser phone as core demo; real telephony optional | Works without telephony keys; reliable for judges | — Pending |
| Deterministic phrase matching first, LLM intent classifier only as fallback; no free-form LLM answers | Patient safety; predictable behaviour | — Pending |
| Schedule engine deterministic + unit-tested | Dose timing errors are the highest-harm failure | — Pending |
| Separate git repo in `WisprFlow Challenge/` (home dir is also a git repo) | Needs its own public GitHub repo | — Pending |
| Hindi is the second language (with English); Tamil, then Kannada, are stretch | Polish two languages well rather than claim untested coverage; Hindi has the widest reach | — Pending |
| Telephony is simulated in the browser only for v1; real calls are v2 | Research: Exotel/Samvaad setup + TRAI rules don't fit 4 days | — Pending |
| Meal check-in is conversational ("Did you have lunch?" → "What did you have?" → scripted warm reply); after-food dose 30 min later | Elderly patients like the feeling of talking; replies stay templated for safety | — Pending |
| One check-in per meal slot; missed = dose call + re-call end without "taken" ("not eaten yet" call-back is not a miss) | User decision during requirements | — Pending |
| Two consent boxes + welcome-call agreement + opt-out intent | Research P13; patient's own "no" is honoured | — Pending |
| Warning reply: "Please see a doctor right now. If it is serious, call 108." | User decision | — Pending |
| Drop spaCy `en_core_web_sm`; Presidio with no NLP model | India PII checks are pattern-based; faster build and startup | — Pending |
| Cut order if short (Phase 3): real telephony → caregiver query → days left | Protect core value | — Superseded 2026-11-28 |
| Setup is a chat, not a read-aloud page; reminders are the core value (2026-11-28) | User and a practising doctor: setup must be easy; doctors write and draw on paper, so the photo stays the entry point; trust depends on good transcription, so Nadi still asks about doubtful items only | — Pending |
| Phase 3 slimmed to calls + alerts; Ask Nadi and meal small-talk deferred to v2 (2026-11-28) | Focus on taking medicines on time; keep Phase 3 small for the Mon 2 PM freeze | — Pending |

## Evolution

This document evolves at phase transitions and milestone boundaries.

**After each phase transition** (via `/gsd-transition`):
1. Requirements invalidated? → Move to Out of Scope with reason
2. Requirements validated? → Move to Validated with phase reference
3. New requirements emerged? → Add to Active
4. Decisions to log? → Add to Key Decisions
5. "What This Is" still accurate? → Update if drifted

**After each milestone** (via `/gsd-complete-milestone`):
1. Full review of all sections
2. Core Value check — still the right priority?
3. Audit Out of Scope — reasons still valid?
4. Update Context with current state

---
*Last updated: 2026-11-27 after initialization*
