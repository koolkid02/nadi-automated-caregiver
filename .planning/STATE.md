---
gsd_state_version: "1.0"
current_phase: 04
current_phase_name: Ship
status: verifying
stopped_at: Completed 04-02-PLAN.md
last_updated: "2026-11-30T06:36:13.580Z"
last_activity: 2026-11-30
last_activity_desc: Phase 04 execution started
state_head: 0eabd2593e200990d0087998b094b58f42e89037
progress:
  total_phases: 6
  completed_phases: 0
  total_plans: 39
  completed_plans: 39
  percent: 0
---

# Project State

## Project Reference

See: .planning/PROJECT.md (updated 2026-11-27)

**Core value:** Photo → voice confirmation → schedule. A caregiver photographs an Indian prescription, Nadi reads each medicine back aloud in Hindi or English, the caregiver confirms or corrects by voice, and a correct schedule comes out.
**Current focus:** Phase 04 — Ship

## Current Position

Phase: 04 (Ship) — EXECUTING
Plan: 2 of 2
Status: Phase complete — ready for verification
Last activity: 2026-11-30 — Phase 04 execution started

Progress: [░░░░░░░░░░] 0%

## Workflow Settings by Phase (from brief)

| Phase | Plan command | Research | Plan check | Mode |
|-------|--------------|----------|------------|------|
| 1 | `/gsd-plan-phase 1 --skip-research --skip-verify` | skip | off | YOLO |
| 2 | `/gsd-plan-phase 2` | on | on | interactive |
| 3 | `/gsd-plan-phase 3` | on | on | interactive |
| 4 | `/gsd-plan-phase 4 --skip-research --skip-verify` | skip | off | interactive |

- **After Phase 1 completes: switch `.planning/config.json` `"mode"` from `"yolo"` to `"interactive"`.** YOLO is for Phase 1 only.
- After Phase 3: fixes go through `/gsd-quick`.
- Deck and demo video are outside GSD.

## Performance Metrics

**Velocity:**
- Total plans completed: 0
- Average duration: -
- Total execution time: 0.0 hours

**By Phase:**

| Phase | Plans | Total | Avg/Plan |
|-------|-------|-------|----------|
| - | - | - | - |

*Updated after each plan completion*
**Per-Plan Metrics:**

| Plan | Duration | Tasks | Files |
|------|----------|-------|-------|
| Phase 01 P01 | n/a (resumed session) | 3 tasks | 31 files |
| Phase 01 P02 | 4 min | 2 tasks | 10 files |
| Phase 01 P03 | 66 min | 3 tasks | 24 files |
| Phase 01 P04 | 8min | 3 tasks | 20 files |
| Phase 01 P05 | 8 min | 3 tasks | 15 files |
| Phase 01 P06 | 5 min | 2 tasks | 8 files |
| Phase 01 P07 | n/a (two sessions) | 3 tasks | 27 files |
| Phase 02 P01 | 30min | 3 tasks | 7 files |
| Phase 02 P02 | 25min | 3 tasks | 10 files |
| Phase 02 P03 | 15min | 2 tasks | 8 files |
| Phase 02 P04 | 16min | 3 tasks | 14 files |
| Phase 02 P05 | 14min | 3 tasks | 10 files |
| Phase 02 P06 | 40min | 3 tasks | 7 files |
| Phase 02 P07 | 25min | 2 tasks | 9 files |
| Phase 02 P08 | 75min | 3 tasks | 12 files |
| Phase 02 P09 | 50min | 2 tasks | 8 files |
| Phase 02 P10 | 55min | 2 tasks | 14 files |
| Phase 02 P11 | 50min | 2 tasks | 12 files |
| Phase 02 P12 | 45min | 3 tasks | 14 files |
| Phase 02 P13 | 40min | 3 tasks | 12 files |
| Phase 02.1 P01 | 55min | 3 tasks | 9 files |
| Phase 2.1 P02 | 70min | 2 tasks | 7 files |
| Phase 02.1 P03 | 35min | 2 tasks | 11 files |
| Phase 02.1 P04 | 25min | 3 tasks | 11 files |
| Phase 02.1 P05 | ~1h | 3 tasks | 8 files |
| Phase 02.1 P06 | ~1h | 3 tasks | 14 files |
| Phase 02.1 P07 | ~25min | 3 tasks | 9 files |
| Phase 03 P01 | 11 min | 2 tasks | 13 files |
| Phase 03 P02 | 22 min | 2 tasks | 9 files |
| Phase 03 P03 | interrupted, 3 sessions | 3 tasks | 8 files |
| Phase 03 P04 | one session | 2 tasks | 10 files |
| Phase 03 P05 | one session | 3 tasks | 15 files |
| Phase 03 P06 | 1 session | 2 tasks | 4 files |
| Phase 03 P08 | n/a | 3 tasks | 11 files |
| Phase 03.1 P01 | n/a | 3 tasks | 9 files |
| Phase 03.1 P02 | n/a | 3 tasks | 12 files |
| Phase 03.1 P03 | n/a | 3 tasks | 14 files |
| Phase 04 P01 | 45min | 3 tasks | 6 files |
| Phase 04 P02 | 2 sessions | 3 tasks | 10 files |

## Accumulated Context

### Decisions

Decisions are logged in PROJECT.md Key Decisions table.
Recent decisions affecting current work:

- Roadmap: 4 coarse phases, one per day, as in the brief; every phase ends clickable end to end (vertical MVP)
- Roadmap: Patient profile + consents (PROF-01..03) built in Phase 1, so time travel has a real meal slot to jump to and Phase 2 stays focused on the core value
- Roadmap: Upcoming doses on the dashboard (DASH-02) closes Phase 2; today's adherence and alerts (DASH-01, DASH-03) are Phase 3
- Roadmap: Restart safety and no double calls (INFRA-04) are checked in Phase 3, once dose calls exist; the volume and ticker are built in Phase 1
- Roadmap: PII scrubbing (SAFE-02) lands with the first external LLM use (correction fallback, Phase 2); if that fallback is cut, SAFE-02 moves with the LLM adapter to Phase 3
- [Phase 01]: 01-01: consent_recorded_at moves only when a consent changes; upsert uses BEGIN IMMEDIATE to avoid stale reads
- [Phase 01]: 01-01: measured first clean build 57 s, image 720 MB (pip layer 404 MB)
- [Phase 01]: Static header markup stays in the HTML as the safe demo-mode default; header.js rebuilds it and the pill reads Live only if the server and all four capability rows are live
- [Phase 01]: Phase 1 ships no ring sound (D-05 discretion): browsers block audio before the Answer tap
- [Phase 01]: 01-03: a 4xx on Document AI submit picks its fallback order from the error message (schema -> flat schema first, otherwise one-image ZIP first), at most two fallbacks, variant recorded in the fixture
- [Phase 01]: 01-03: only the probe writes provenance kind 'recorded', and only after a live call in that run; hand-made fixtures must say 'hand_written'
- [Phase 01]: Persisted app clock offset; Next slot jumps to one second past the next meal slot and runs the same tick() as the 5 s scheduler job
- [Phase 01]: ACTIVE_TIMEOUT 5 min ends answered-but-abandoned calls as abandoned so they cannot block later slots
- [Phase 01]: Stale rings are expired on answer, decline, reply and phone-state reads as well as on the tick
- [Phase 01]: CALL-01 left pending: voice reply and committed Bulbul audio arrive in plan 01-07
- [Phase 01]: 01-05: pregen_audio pins voice.json only after every phrase generated, so a rejected speaker name is never pinned
- [Phase 01]: 01-05: probe endpoints all gated by NADI_ENABLE_PROBE; upload cap enforced from Content-Length before multipart parse, 60-call cap per app instance
- [Phase 01]: 01-05: audio key = sha256(model|speaker|lang_code|pace|text)[:16]; changing any part means regenerating committed mp3s
- [Phase 01]: 01-06: a recorded fixture error is shown as recorded (no cards); a confidence outside 0..1 reads as 'confidence not given'; RecordedVisionProvider answers only for the 3 sample ids or an exact image sha256
- [Phase 01]: 01-07: build_providers is the only live-vs-demo switch; tick takes optional providers+ref; TTS providers expose live for cache warm-up; voice replies are stored as intent 'voice' with no text
- [Phase 01]: 01-07: Day-1 probe steps 1-3 and 6 skipped by user; Document AI and Saaras are PENDING, RX-03 and CALL-01 stay pending; Bulbul GO (bulbul:v3, en priya, hi ritu, pace 0.9)
- [Phase 02]: Clinical keywords are checked before positional and letter parsing so a taper is never read as a daily pattern
- [Phase 02]: first_dose_day takes the earliest ring after now across yesterday, today and tomorrow in IST so a dinner ring spilling past midnight can be day 1
- [Phase 02]: resolve_slots raises for a letter pattern with no dose count and for missing or unsupported patterns; the caller asks, never defaults
- [Phase 02]: 02-02: near/unmatched matches carry family None; only exact sets family, rows and drug, so callers cannot mistake a near for a resolved brand
- [Phase 02]: 02-02: pattern doubts with fewer than two neighbours (0-1-0, SOS) fall back to all PATTERN_CHOICES so no non-brand doubt is a single option
- [Phase 02]: 02-02: canonical ingredient names are salt-free (metoprolol, levothyroxine) and the allow-list is hand-typed and pinned equal to drugs.csv output
- [Phase 02]: 02-03: hand-written fixtures labelled by provenance.kind; recorded_count counts kind recorded only; cards_from_response is the single normaliser
- [Phase 02]: Phase 2 Plan 04: a closed choice answers a bare yes, no or unclear only with a re-ask; doubt state is derived from current fields minus caregiver-settled ones
- [Phase 02]: Phase 2 Plan 04: a matched family never speaks an uncertain number; the sentence says the family name without digits while the strength is in doubt
- [Phase 02]: Phase 2 Plan 04: Keep as written reads the medicine back before confirming (interpretation of 'keep confirms it')
- [Phase 02]: Phase 2 Plan 04: Undo restores the state before the first change since the last Correct
- [Phase 02]: 02-05: a restored confirmation shows captions and Hear again but never autoplays (no tap to unlock audio)
- [Phase 02]: 02-05: conversation block sits above the photo and list so the question stays visible at phone width
- [Phase 02]: A caregiver-added card is labelled 'Added by caregiver' on the summary instead of the hand-written fixture label, because it is not fixture data
- [Phase 02]: A typed brand is settled only when it matches exactly with no sound-alike partner; otherwise it keeps source 'typed' so the normal doubt questions still run
- [Phase 02]: A caregiver-typed form other than tablet or capsule makes the medicine unsupported 'form' and it is never scheduled
- [Phase 02]: 02-07: dashboard upcoming doses reuse engine.upcoming and readback.when_label; caregiver-added medicines labelled 'Added by caregiver' rather than as hand-written fixtures; DASH-02/SCHED-02/SCHED-03 left pending until the browser check and Phase 3 calls
- [Phase 02]: 02-08: ParseCtx carries current values instead of a medicine object so the parser is pure; a negation is read before anything else and an English no or not directly before a number rejects it
- [Phase 02]: 02-08: eval set (n=181) is author-labelled by the parser's author and Hindi is not native-reviewed, so 100% is a regression guard and not an accuracy claim
- [Phase 02]: 02-09: a spoken answer enters understand_and_apply with source 'voice'; no key, an STT error, an empty or over-long transcript say voice_demo/voice_failed and change nothing
- [Phase 02]: 02-09: language switch rebuilds awaiting option labels per kind (relocalise) because stored labels are already translated and relabelling by id is ambiguous
- [Phase 02]: 02-10: the only live LLM is ScrubbedLLM(SarvamLLM) built in build_providers; the model only classifies into a closed strict schema and its answer is only ever applied as a pending edit read back for a yes; WIRED llm true
- [Phase 02]: 02-10: scrubber fails closed on any 8+ digit run, converts every Unicode decimal digit to ASCII first; CONF-02 left pending (real sarvam-105b and live voice unverified)
- [Phase 02]: 02-11: the 90 s hard timeout counts from created_at on the app clock and is shared by every attempt; run_extraction writes only while the row is still extracting, so an abandoned prescription is never revived
- [Phase 02]: 02-11: HEIC and GIF are refused with one plain message (no pillow-heif); stored photos are re-encoded JPEG with no EXIF or GPS; RX-01/RX-02 stay pending until 02-12 flips WIRED[vision] and the live response shape is verified
- [Phase 02]: 02-12: D-18 retry is one attempt over a shared monotonic deadline; only VisionTimeout/TimeoutError is terminal; second failure ends 'unreadable'
- [Phase 02]: 02-12: type-instead builds a typed session with one caregiver card via add_medicine; demo upload hashes original bytes and maps only an exact recorded image_sha256 to its sample
- [Phase 02]: 02-12: WIRED vision true (all four live with a key); RX-01/RX-02 left unchecked because the live Document AI shape (D-12) is unverified and nothing ran on a phone
- [Phase 02]: 02-13: Met XL 25 keeps canonical ingredient metoprolol; succinate and extended-release detail in parentheses; Limcee 500 form stays tablet (chewable noted only)
- [Phase 02]: 02-13: committed audio covers fixed phrases plus the scripted sample walk (124 mp3s en and hi); Hindi listening verdict, physical-pack drug check, sample photos and mic probe remain developer follow-ups
- [Phase 02.1]: 02.1-01: chat mode forces the Phase 2 read-back for Undo, Keep it and reopen so they never silently re-confirm; chat_medicine_n names a doubtful brand without a made-up value; OptionOut moved to app/calls/turns.py
- [Phase 2.1]: Phase 2.1-02: placement checks run consent, already, busy; busy ignores this prescription's own open setup call
- [Phase 2.1]: Phase 2.1-02: the Yes saves the schedule first, then the patient meal times, so a failed save leaves the profile untouched
- [Phase 2.1]: Phase 2.1-02: the chat opens its own chat-mode session and never voices a line (respond voiced=False); chat line ids are version, phrase and text hash
- [Phase 02.1]: No stops all calls via one app_state flag read by tick and placement; unreadable flag counts as stopped
- [Phase 02.1]: Refusal flag, alert, call end and abandoned prescription are one transaction; photo deleted after commit and before events
- [Phase 02.1]: Setup call card is shown without the caregiver-view consent; only demo Reset clears a No
- [Phase 02.1]: 02.1-04: typed medicines are the sender's own (caregiver_text, origin caregiver); near or sound-alike typed names are still asked; the last medicine cannot be removed through the chat; a typed prescription's agreed line says nothing about a photo
- [Phase 02.1]: 02.1-05: a read photo is converted to chat mode on the first extraction poll that sees it done; the Phase 2 upload and extraction run unchanged and the old /api/rx/{id}/confirm refuses chat prescriptions (409), so the setup call's Yes is the only save
- [Phase 02.1]: 02.1-06: yes, no and not now are read from words with Not now first and negation before any yes; silence or unclear is never a yes, tap hint from the 2nd unclear
- [Phase 02.1]: 02.1-06: spoken meal times come from a deterministic table parser keyed to the meal window and are never guessed; the live model may only propose a time that the patient confirms by yes or tap
- [Phase 02.1]: 02.1-06: Hindi purposes come from data/purposes_hi.json (not native-reviewed) for non-sensitive medicines only; else as advised by the doctor
- [Phase 02.1]: Chat lines are never voiced; only the scripted setup-call lines go through Bulbul and are committed as mp3s so a no-key judge hears the pinned voice
- [Phase 03]: 03-01: dose ring ownership is INSERT OR IGNORE on dose_slots.group_key plus partial unique ux_calls_dose (group_id, attempt_no); re-calls by guarded UPDATE; settle()/_finish() are the only status writers
- [Phase 03]: 03-01: RING_TIMEOUT/SLOT_GRACE/ACTIVE_TIMEOUT moved to app/calls/slots.py, re-exported by orchestrator (import cycle with dose_store); values unchanged
- [Phase 03]: 03-01: Next slot lands on dose ring timeout (+31 s) and then on the re-call; a declined dose call settles in its own transaction; WR-03 fixed for every call kind
- [Phase 03]: A reply with a warning word and a stop phrase has one 'stopped' call outcome with both alerts; a stop is cleared only by demo reset (D-P3)
- [Phase 03]: 03-03: warnings and stop_calls alerts always visible and acknowledgeable without caregiver-view consent; missed_doses, its toast text and old setup_refused rows need the consent (D-P1, D-P6)
- [Phase 03]: 03-03: uncalled ring groups never count toward the missed streak (miss, Not called, miss raises one alert; miss then Not called raises none)
- [Phase 03]: D-P6 applied: a setup-call No and 'stop calling me' on the setup call are Not now; calls stop only from a dose or test call, only demo reset clears the stop
- [Phase 03]: 03-05: Hindi meal question and not-eaten line use new nominative meal_plain_* phrases; the model only picks a closed-list meaning for an unclear meal or medicine reply and a model taken becomes a 'just to check' question, never a recorded dose
- [Phase 03]: 03-06: setup-call warning re-asks the same question with setup state and version unchanged; with a stop phrase it ends as Not now with the 108 line in front
- [Phase 03]: 03-06: /reply and /reply-voice refuse non-test calls with 409 (WR-04 fixed); setup-reply no_speech is the unclear path
- [Phase 03]: 03-08: dose-call Bulbul audio committed (tracked mp3s 206 -> 301); greeting 'Namaste {name}' stays browser-voice/caption only
- [Phase 03.1]: Patient thread keeps only sender and doubt lines of the 02.1 chat; all else is fixed patient-voiced app_ templates; state reads never call live TTS
- [Phase 03.1]: 03.1-02: call summaries are fixed templates rebuilt from the database, 'you took' only for outcome taken; summaries are not spoken
- [Phase 03.1]: Plan 03: ask answers go warning-first, then fixed intents (no key) or a scrubbed, token-capped, checked model reply, else the fixed line; SYSTEM_RULES avoids the word 'patient' so the scrubbed plan block is not refused
- [Phase 04]: Eval truth written from SAMPLE_SCRIPTS.md before any score; comparison rules fixed instead of truth
- [Phase 04]: CLAIMS C-23 carries live latency with n; vision accuracy stays not-claimed (n=0)

### Pending Todos

- [Resolved 29 Nov, code review CR-01, commit f405024] "pata nahi", "no problem", "I can't hear you" etc. are now unclear (re-asked, taps after 2), not a No; only a plain refusal ends the setup call. Hedged yeses ("haan lekin", "okay wait") are unclear too (WR-01). Try these phrases on a real call.

### Blockers/Concerns

- [Phase 1] User must make the 3 self-made sample prescription images (printed, neat handwriting, messy) early on Day 1; the Document AI probe and the RX-03 demo fixtures depend on them
- [Phase 1] Sarvam Document AI per-field confidence and multi-medicine output shape are unverified; probe Day 1, and derive confidence from checks either way
- [Phase 2] Decide before schedule code: BD/TDS/QID/HS slot mapping, end-date inclusivity (already decided: one check-in per meal slot; missing duration is asked, "ongoing" allowed)
- [Phase 3] Densest phase (26 requirements in one day); cut order ASK-08, then ASK-07
- [Phase 4] Hindi phrase and warning-word lists are not native-reviewed; label this in the README unless reviewed
- Code freeze Mon 30 Nov, 2 PM IST; deadline 11:59 PM IST

### Roadmap Evolution

- Phase 2.1 inserted after Phase 2: User pivot after Phase 2: setup moves from read-aloud page to a simple chat that sends back the call plan; reminders become the core value (URGENT)

## Deferred Items

Items acknowledged and deferred at milestone close, most recent first:

| Category | Item | Status | Deferred At | Milestone |
|----------|------|--------|-------------|-----------|
| *(none)* | | | | |

## Session Continuity

Last session: 2026-11-30T06:36:13.025Z
Stopped at: Completed 04-02-PLAN.md
Resume file: None
