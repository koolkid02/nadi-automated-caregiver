# Phase 3: Reminder Calls & Alerts - Context

**Gathered:** 2026-11-29
**Status:** Ready for planning
**User instruction:** keep it **basic**. This phase gets the smallest build that makes the reminders real. Research is skipped.

<domain>
## Phase Boundary

Once the Phase 2.1 setup call has saved the schedule, the patient never misses a dose without someone knowing:
- At each saved dose time the simulated phone rings with a **dose call**.
- "Taken" is recorded.
- "Not yet" gets **one re-call after 15 min**.
- A dose call and its re-call both ending without "taken" is a **missed slot**.
- **Two missed slots in a row** raise **one** caregiver alert.
- Warning words on any call get the **108 line** plus an alert.
- "Stop calling me" stops all calls.
- The dashboard shows **today's doses** and the **alerts**, which the caregiver can acknowledge.
- Nothing is lost on restart, and no call rings twice.

Requirements: CALL-07, CALL-08, CALL-10, CALL-11, ESC-01, ESC-02, SAFE-01, DASH-01, DASH-03, INFRA-04.

Not in this phase:
- Meal small-talk check-in, "which one? / repeat", and all of Ask Nadi. These are deferred to v2.
- Real telephony.
- The welcome or consent call. That is the Phase 2.1 setup call.
- The deck and eval (Phase 4).

</domain>

<decisions>
## Implementation Decisions

### Dose calls
- **D-01:** **One dose call per ring group.** A ring group is the saved schedule's (day, meal, phase) group: before-food rings at meal −30, after-food and food-independent ones at meal +30, bedtime at bedtime (02-CONTEXT D-05..D-08, D-17).
  - The call names each medicine due, how many and the food relation, then asks "Have you taken them?"
  - The wording is a fixed template in `data/phrases_{en,hi}.json`. The LLM never writes what the patient hears.
- **D-02:** **Answers are kept basic.** "Taken" ("haan", "le li", "le liya", "yes", "done") is recorded as taken for every medicine in that call, and Nadi replies "Thank you."
  - "Not yet" ("abhi nahi", "later") schedules one re-call 15 min later.
  - Silence, no answer, decline or an unclear reply is **never** recorded as taken.
  - After 2 unclear replies, tap buttons are offered: Taken / Not yet.
  - Tap buttons are always available alongside the mic.
  - Reuse the existing utterance parser and phrase lists. The LLM fallback stays off for dose calls (deterministic only) to keep this basic and safe.
- **D-03:** **Missed slots and escalation.**
  - A slot is missed when its dose call and its one re-call both end without "taken". A declined or unanswered dose call counts like "not yet": it gets the single re-call.
  - Two consecutive missed slots produce exactly one alert per incident, reusing the `alerts` table from 02.1-03. The alert goes to the dashboard plus a simulated caregiver notification (the existing toast).
  - The incident resets after the next "taken".
- **D-04:** **Safety first on every reply.**
  - Warning words (`data/warning_words.json`: breathing trouble, chest pain, swelling, bleeding, fainting, in en and hi) are checked **before** any other parsing on every dose-call reply and every setup-call reply.
  - A match gets "Please see a doctor right now. If it is serious, call 108.", a caregiver alert and a dashboard flag.
  - The dose is not recorded as taken because of it.
- **D-05:** **"Stop calling me" / "band karo"** on any call stops all calls, notifies the caregiver, and ends the call. It reuses the 02.1-03 stop flag.

### Scheduler and restart safety
- **D-06:** **The existing single in-process 5 s tick places dose calls and re-calls.** Rings are computed from the saved schedule by `app/schedule/engine.py`, and nothing is persisted as an APScheduler job.
  - A UNIQUE key per (patient, ring group, slot time, attempt) makes each call ring at most once, so restarts and time travel are idempotent (INFRA-04).
  - `coalesce` and `misfire_grace_time` behave as in Phase 1.
  - One uvicorn worker only.
- **D-07:** **Time travel lands on the next dose or re-call** (Phase 1 D-10: "next event"), from the Demo controls panel built in 02.1-05.
  - Reset clears call, adherence and alert records and keeps the profile and saved schedule (Phase 1 D-11, 02-CONTEXT discretion).

### Dashboard
- **D-08:** **"Today's doses" card.** Each saved ring group for today shows "confirmed by patient on call", pending, missed or no response. It never says "verified". It refreshes over SSE.
- **D-09:** **"Alerts" card.** It lists missed-dose incidents, warning symptoms, opt-out and setup refusal (02.1-03), each with an **Acknowledge** button. An acknowledged alert stays listed as acknowledged.
  - Gated by the caregiver-view consent the same way as Phase 1 PROF-03, except that the setup-refusal card stays as 02.1-03 built it.

### Claude's Discretion
- How the dose-call state is modelled: a call row of kind `dose` versus `recall`, and an adherence table.
- Exact en and hi wording. Hindi is labelled "not native-reviewed". New fixed lines need Bulbul mp3s via `scripts/pregen_audio.py`; the developer approves this at the last plan's checkpoint.
- Whether the Phase 1 "test call" at meal slots is retired once dose calls exist. Default: retire it from the tick once a confirmed schedule exists, keep it only when none exists.

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

- `.planning/ROADMAP.md` § Phase 3: goal and 5 success criteria
- `.planning/REQUIREMENTS.md`: CALL-07, CALL-08, CALL-10, CALL-11, ESC-01, ESC-02, SAFE-01, DASH-01, DASH-03, INFRA-04
- `.planning/PROJECT.md`: core value "never miss a dose"; no free-form LLM output to patients; one worker
- `.claude/CLAUDE.md`: APScheduler and SQLite rules
- `.planning/phases/02.1-chat-setup/02.1-CONTEXT.md` and `02.1-0*-PLAN.md` / `-SUMMARY.md`: setup call, `setup_calls`, stop flag, `alerts` table, Demo controls, phone pane. Phase 3 builds on these. Plans 02.1-05..07 may still be executing, so read their PLAN files for the interfaces they will add.
- `.planning/phases/02-setup-flow/02-CONTEXT.md`, `02-01-SUMMARY.md`, `02-06/02-07-SUMMARY.md`: schedule engine rings and groups, `active_medicines`, upcoming doses
- `.planning/phases/01-skeleton-demo-mode/01-04-SUMMARY.md` and `01-07-SUMMARY.md`: tick, call orchestrator, turns, SSE bus, phone.js, provider registry

</canonical_refs>

<code_context>
## Existing Code Insights

- `app/calls/orchestrator.py` (tick, placement, `ACTIVE_TIMEOUT`, unique slot index), `turns.py`, `bus.py`; `app/calls/setup.py` (setup-call script pattern to mirror)
- `app/schedule/engine.py` (`upcoming`, `ring_at`, groups); `app/rx/store.py` (`active_medicines`, `med_specs`)
- `app/rx/utterance.py`, `data/lexicon.json`, `data/warning_words.json` (Phase 1 stub; check coverage)
- `app/web/js/phone.js` (call card; its hold-to-talk guards are pinned by tests), `dashboard.js`, `upcoming.js`
- Tests: `bash scripts/test.sh`, `scripts/smoke.sh`, `scripts/fresh_clone_smoke.sh`

</code_context>

<specifics>
## Specific Ideas

- Dose call: "It's time for your medicines: Dolo 650, one tablet, after breakfast. Have you taken them?"
- Taken: "Thank you."
- Not yet: "Okay, I'll call you again in 15 minutes."
- Warning: "Please see a doctor right now. If it is serious, call 108."

</specifics>

<deferred>
## Deferred Ideas

- Meal small-talk, "which one? / repeat", Ask Nadi (v2)
- LLM fallback on dose calls (kept deterministic for now)
- Real telephony and SMS (v2)

</deferred>

---

*Phase: 03-reminder-calls-alerts*
*Context gathered: 2026-11-29*

## Decisions added at planning (29 Nov, after research)

User answers to the research open questions (03-RESEARCH.md):

- **D-P1 Warning alerts ignore consent.** Warning-symptom alerts always show on the dashboard, even without `consent_caregiver_view` (patient safety overrides D-09 for warnings only). The stop-calls notice shows on the existing, ungated Setup call card. Other alerts (missed slots) stay gated by D-09.
- **D-P2 A warning does not close the dose.** Nadi says the 108 line and raises a separate warning alert; the dose itself follows the normal rule (one re-call after 15 min, then missed if never taken).
- **D-P3 No resume after stop.** Only demo reset clears the stop flag in this phase. README and deck must say calls stay stopped until reset. No resume button.
- **D-P4 WR-09 accepted.** The two-transaction Yes save stays as is; add a test pinning current behaviour and record it as a known limit.
- Phase 3 must make the setup call's plan line true (review WR-08): after setup, dose calls really ring at the times the plan line states.

## D-P5 Scripted conversation on dose calls (29 Nov, user: "like a proper conversation with the person")

Brings CALL-04, CALL-05, CALL-06 and CALL-09 back into Phase 3. Ask Nadi (ASK-01..10) stays v2.
Everything Nadi says is still a fixed template in `data/phrases_{en,hi}.json`; the LLM never writes patient-facing text; transcripts are never stored.

Ring times do not change (D-05). The conversation lives inside the existing dose call:

- **After-food call (meal +30) for a meal slot (breakfast, lunch, dinner):** opens with "Namaste {name}, did you have your {meal}?"
  - **Eaten** ("haan", "kha liya", "yes", "had it"): "What did you have?" → any reply (or silence/unclear after one try) → one warm scripted reply (a generic "That sounds good." is fine; optional simple food-keyword variants only if cheap) → then the CALL-07 medicine line: each medicine due by name, how many, the food relation → "Have you taken them?" → normal taken / not yet flow.
  - **Not eaten yet** ("nahi", "abhi nahi", "not yet"): "Have your {meal}, I'll call you again in 30 minutes." → one call-back 30 minutes later (reuse the re-call mechanism with a 30-minute delay instead of 15). The call-back skips the meal question and goes straight to the medicines and "Have you taken them?". A call-back ending without "taken" is a missed slot as in D-03.
  - Unclear at the meal question: ask once more, then go on to the medicines (never block the dose on the meal chat).
- **Before-food call (meal −30):** no meal question; "Before your {meal}, please take {medicines}. Have you taken them?"
- **Bedtime and food-independent-only calls:** no meal question.
- **"Repeat"** (repeat, phir se, dobara, "kya bola") at any turn repeats Nadi's last line.
- **"Which one?" / a medicine name** (kaun si, which one, "Dolo kya hai") at any turn gets brand + generic + the safe purpose from setup (sensitive / multi-use → "as advised by your doctor"), then the current question again. No tablet appearance (not in the data).
- Order of checks on every patient turn stays safety-first: warning words → stop → repeat / which one → the turn's own meaning.
- Taps: the call card shows tap buttons for the current question (Eaten / Not yet at the meal question; Taken / Not yet at the medicine question).

## D-P6 Remove the setup refusal for the demo (29 Nov, user decision)

- A plain "No" (spoken, typed or tapped) at the setup call's agreement or plan question is treated exactly like "Not now": the call ends politely, nothing is saved, the prescription stays where it was, and the chat offers "Call again". 
- Removed: the `setup_refused` stop-all-calls flag set by the setup call, the `setup_refused` caregiver alert, and the dashboard "said no" setup card / "Calls are stopped" notice coming from the setup call. This supersedes the D-09 setup-refusal carve-out (there is no setup-refusal alert left to show), and resolves plan-checker blocker 1.
- Kept: "stop calling me" / "band karo" on dose and test calls (CALL-11): stops all calls, caregiver notified; its `stop_calls` alert is always visible like warnings (D-P1 extended), so the caregiver always sees a stop.
- "Stop calling me" said on the setup call also maps to Not now (no stop flag), since the patient has no schedule yet.
- Existing 02.1 tests that pin the refusal path are rewritten to the Not-now behaviour; the CR-01 plain-refusal parsing stays (it now selects Not now instead of a stop).

## D-P7 Hands-free, low-latency voice-agent loop on calls (29 Nov, user decision)

Goal: the simulated call feels like a real voice agent for the demo — quick, hands-free turn-taking. Architecture stays STT → understand → TTS with **the LLM in an understanding role only**:

- **Auto-listen:** when Nadi's line finishes playing, the phone starts recording automatically (no hold). Applies to dose calls (incl. the D-P5 conversation) and the setup call.
- **End-of-speech detection in the browser:** stop recording after ~0.6–0.8 s of silence (Web Audio energy threshold / simple VAD), plus a hard cap (existing 15 s) and a no-speech timeout (e.g. 6–8 s → treated as silence/unclear per the existing rules, never a yes). Then upload immediately.
- **STT:** Saaras v4 REST as today (`keyterms` = the patient's brand names). No streaming websocket in this phase.
- **Understanding:** the deterministic parsers first (dose.py / setup parsers); sarvam-105b fallback only when they return unclear and a key exists, choosing from a closed enum of meanings, reasoning off, behind the PII scrubber. Never generates patient-facing text.
- **Reply:** a fixed template played from cached / pre-generated Bulbul mp3 (instant); browser voice + captions fallback when no mp3.
- **Fallbacks stay:** the hold-to-talk mic button and the tap buttons remain; a "Mic off" state if permission is denied; the typed fallback stays.
- **Latency:** measure and log per-turn timings (end-of-speech → STT done → reply start) in the browser console / a debug line in Demo controls; target ~1–2 s with a key, unverified until measured live. Do not claim a number in the deck unless measured.
- Real telephony / Sarvam Samvaad stays roadmap (behind `TelephonyProvider`); not in this phase.

## Clarifications after plan check 2 (29 Nov)

- **D-P7 on the setup call.** The setup call's share of the LLM understanding fallback is the existing meal-time fallback (02.1-06: "Did you say 8:15?", used only after a yes). Its yes / no / not-now readings stay deterministic, no model (02.1 D-10, and "unclear is never a yes"). No new setup-call LLM path is built in Phase 3. On dose calls the fallback is as 03-05 plans it.
- **D-P7 fallbacks.** "Typed fallback" means the chat, which stays typed. On the call card itself the non-voice fallbacks are the tap buttons and hold-to-talk; no typed reply box is added to the call card.
- **D-P5 food question.** "What did you have?" is asked once and never re-asked: any reply, an unclear reply or silence goes straight to the warm line (or, for silence/unclear, straight to the medicine line). The meal question itself ("Did you have your lunch?") still gets one re-ask when unclear.
- **D-02 amendment.** Dose replies are read through `normalise` plus the phrase lists (`intents_*.json`, `lexicon.json`) in `app/calls/dose.py`, not through `utterance.parse`, because `utterance.parse` counts "ok", "theek" and "ji" as yes, and a dose must never be recorded as taken from a hedge.
- **Uncalled ring groups.** A dose time that passes with no call at all (app down, or another call active past the grace window) shows as "Not called" on Today's doses and does NOT count toward the missed-dose streak or raise an alert. Escalation counts only doses that were called and not confirmed (ESC-01 as written). Recorded as a known limit for the README.

## D-P8 Simple patient UI comes next; 03-07 moved out (30 Nov, user decision)

The user wants a WhatsApp-style patient UI for elderly users (Phase 3.1, inserted after Phase 3). Phase 3 finishes its backend plans (03-04, 03-05, 03-06, 03-08) first. Plan 03-07 (hands-free loop in the old phone screen) is moved to `.planning/backlog/` and is not part of Phase 3; hands-free listening is reconsidered inside the new UI. 03-08's end-of-phase checks absorb the live-voice checks 03-07 held.
