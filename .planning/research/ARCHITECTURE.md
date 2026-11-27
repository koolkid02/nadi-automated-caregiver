# Architecture Research

**Domain:** Voice-first medication adherence companion (proactive calls + reactive Q&A + caregiver dashboard), single FastAPI service, demo-mode-first
**Researched:** 2026-11-27
**Confidence:** MEDIUM-HIGH (patterns and structure are HIGH; Sarvam-specific API behaviour is MEDIUM, items marked UNVERIFIED must be probed before code is written)

## Standard Architecture

Systems like this (reminder-call platforms, IVR adherence tools, voice assistants) share one shape: a **durable schedule store**, a **tick/dispatcher** that turns due items into outbound interactions, a **transport-agnostic dialog engine** that is a deterministic state machine (never a free-form LLM), and **thin provider adapters** for speech and telephony. Nadi is the same shape, shrunk into one process, with the telephony transport replaced by an in-browser phone.

The three decisions that matter most:

1. **The DB is the source of truth; APScheduler is only a heartbeat.** One 5-second tick job asks "what is due at `clock.now()`?". This makes time travel, restart safety and idempotency fall out for free (see Pattern 1).
2. **The server owns the dialog; the browser is a dumb terminal.** Every call turn is `POST utterance -> server returns {say[], expects, quick_replies}`. Real telephony later is just another transport for the same engine.
3. **Fixtures live at the provider-output boundary, not above it.** Demo mode fakes only the raw provider output (vision JSON, typed text instead of STT, no-audio TTS). Matching, correction parsing, schedule engine, dialog and escalation always run for real, so "demo" and "live" exercise the same code.

### System Overview

```
┌──────────────────────────────────────────────────────────────────────────┐
│                     BROWSER (plain HTML/JS, 3 pages)                     │
│  ┌────────────┐   ┌──────────────────────┐   ┌────────────────────────┐  │
│  │ setup.html │   │ phone.html           │   │ dashboard.html         │  │
│  │ upload,    │   │ patient + caregiver  │   │ adherence, upcoming,   │  │
│  │ read-back  │   │ device frames, ring/ │   │ alerts, time-travel    │  │
│  │ loop UI    │   │ answer, Ask Nadi     │   │ control, mode badge    │  │
│  └─────┬──────┘   └───┬──────────▲───────┘   └──────┬──────────▲──────┘  │
│        │ POST         │ POST     │ SSE              │ GET      │ SSE     │
└────────┼──────────────┼──────────┼──────────────────┼──────────┼─────────┘
         │              │          │                  │          │
┌────────▼──────────────▼──────────┴──────────────────▼──────────┴─────────┐
│  API LAYER (FastAPI routers, thin: validate -> call service -> serialize) │
│  setup │ confirm │ calls/turns │ ask │ dashboard │ demo(clock,reset) │ events(SSE) │ health │
└───────┬──────────────┬─────────────────┬───────────────────┬──────────────┘
        │              │                 │                   │
┌───────▼──────┐ ┌─────▼──────────┐ ┌────▼─────────────┐ ┌───▼─────────────┐
│ pipeline/    │ │ calls/         │ │ intents/         │ │ dashboard/      │
│ extraction   │ │ dialog engine  │ │ router: warning  │ │ read models     │
│ confirmation │ │ (welcome,dose, │ │ words > phrase   │ │ (adherence,     │
│ corrections  │ │  ask scopes)   │ │ match > LLM enum │ │  upcoming)      │
│ finalize     │ │ orchestrator   │ │ handlers+answers │ │                 │
│              │ │ (tick) escal.  │ │ (templated only) │ │                 │
└───────┬──────┘ └───────┬────────┘ └────┬─────────────┘ └───┬─────────────┘
        │                │               │                   │
┌───────▼────────────────▼───────────────▼───────────────────▼─────────────┐
│  DOMAIN (pure Python, no I/O, no FastAPI imports -> unit-test + eval)     │
│  schedule engine │ pattern parser │ drug matcher │ duplicate check │      │
│  correction apply │ adherence/streak calc │ field-confidence policy       │
└───────┬───────────────────────────────────────────────┬──────────────────┘
        │                                               │
┌───────▼───────────────────────────────┐   ┌───────────▼──────────────────┐
│ PROVIDERS (Protocols + registry)      │   │ PERSISTENCE                  │
│ Vision  STT  TTS  LLM  Telephony      │   │ SQLite (WAL) on /code/data/  │
│  ├ demo/   (fixtures, typed, browser) │   │ runtime; ReferenceData       │
│  ├ sarvam/ (live)                     │   │ (CSV/JSON in memory, loaded  │
│  └ exotel/ (optional)                 │   │ once at boot)                │
│ LLM is wrapped: ScrubbedLLM(pii)      │   │ uploads/ (temp photos only)  │
└───────────────────────────────────────┘   └──────────────────────────────┘

Cross-cutting: Clock (system | offset)   EventBus (in-process asyncio fan-out)   Settings/mode resolver   PII scrubber
Background (APScheduler AsyncIOScheduler, 1 worker): tick() every 5 s, janitor() hourly
```

### Component Responsibilities

| Component | Responsibility | Typical Implementation |
|-----------|----------------|------------------------|
| `config` / mode resolver | Reads env; decides per-capability live vs demo (key present -> live, else demo); exposes `/api/capabilities` for the badge | pydantic-settings; `NADI_MODE=auto|demo` |
| `clock` | Single source of "now". `SystemClock`, `OffsetClock` (real time + persisted offset). Nothing else in the codebase calls `datetime.now()` | tiny class, offset in `app_state` |
| `domain/schedule` | Pattern string -> slot counts -> concrete datetimes; AC/PC offsets; end dates; grouping | Pure functions, table-driven tests |
| `matching` | rapidfuzz + metaphone against `drugs.csv`; restricted-vocab mode (patient's own brands first); sound-alike flag | Pure; used by setup AND strip-check |
| `providers/*` | Protocols + demo + sarvam (+ optional exotel). Registry builds the set at boot | `typing.Protocol`, async methods |
| `pii` | Scrub text before any external LLM call; structurally enforced via `ScrubbedLLM` decorator | Presidio `AnalyzerEngine` + India recognizers |
| `pipeline/extraction` | photo -> OCR/structured JSON -> match -> enrich -> per-field status flags | Orchestrates Vision + matching |
| `pipeline/confirmation` | Voice confirmation loop state machine; `next_prompt()` is a function of DB state | Pure transition fn + persisted `awaiting` |
| `pipeline/corrections` | Utterance -> closed-schema `Correction` ops -> `apply_correction()` | Deterministic grammar first, LLM fallback |
| `pipeline/finalize` | Confirm: freeze medicines, generate slots+groups, delete photo, enqueue welcome call | One transaction + post-commit unlink |
| `intents/` | Utterance -> intent enum (+slots). Warning words first, then phrases, then LLM classifier; handlers fill templates from DB | Per-language JSON, closed enum |
| `calls/dialog` | Call state machines per scope (welcome, dose, ask, escalation) | Explicit state enum + `step(state, intent) -> (state, say, effects)` |
| `calls/orchestrator` | `tick(now)`: claims due groups, places calls, handles no-answer/recall/miss, triggers escalation | Idempotent SQL claims |
| `calls/bus` | Fan-out of server events to SSE subscribers | `dict[subscriber -> asyncio.Queue]` |
| `api/*` | HTTP surface only | FastAPI routers |
| `web/` | Three static pages + small shared JS (`phone.js`, `tts.js`, `sse.js`) | No build step |
| `db` | Connection helper, `schema.sql`, tiny repo functions | stdlib `sqlite3`, WAL |

## Recommended Project Structure

```
nadi/                            # repo root (WisprFlow Challenge/)
├── app/
│   ├── main.py                  # create_app(); lifespan: init db, load ReferenceData, build providers, start scheduler
│   ├── config.py                # Settings + resolve_capabilities()
│   ├── clock.py                 # Clock protocol, SystemClock, OffsetClock
│   ├── db/
│   │   ├── connection.py        # get_conn(), PRAGMAs (WAL, foreign_keys, busy_timeout)
│   │   ├── schema.sql           # CREATE TABLE IF NOT EXISTS ... + schema_version
│   │   └── repo.py              # small functions: get_patient, claim_due_groups, record_event ...
│   ├── refdata/
│   │   └── loader.py            # drugs.csv, shorthand.json, sound_alike.csv, phrases_*.json, warning_words.json, intents_*.json -> frozen ReferenceData
│   ├── domain/                  # PURE. No fastapi/httpx/sqlite imports.
│   │   ├── models.py            # pydantic: Medicine, FieldValue, Correction, Slot, Turn, Say
│   │   ├── patterns.py          # parse_pattern("1-0-1"|"BD"|"HS") -> {breakfast:1,...}
│   │   ├── schedule.py          # generate_slots(), group_slots(), end_date()
│   │   ├── duplicates.py        # duplicate-ingredient check across FDCs
│   │   ├── confidence.py        # needs_question(field) policy
│   │   ├── adherence.py         # missed_streak(groups), day_summary()
│   │   └── drug_matcher.py      # rapidfuzz+metaphone, sound-alike
│   ├── providers/
│   │   ├── base.py              # Protocols: VisionProvider, STTProvider, TTSProvider, LLMProvider, TelephonyProvider
│   │   ├── registry.py          # build_providers(settings) -> Providers
│   │   ├── timed.py             # TimedProvider wrapper (latency numbers for eval)
│   │   ├── demo/                # fixture_vision.py, text_stt.py, browser_tts.py, null_llm.py, browser_phone.py
│   │   ├── sarvam/              # client.py, vision.py, stt.py, tts.py, llm.py
│   │   └── exotel/              # optional telephony adapter
│   ├── pii/
│   │   ├── scrubber.py          # Presidio analyzer, India recognizers, numeral normalisation
│   │   └── scrubbed_llm.py      # ScrubbedLLM(LLMProvider) decorator
│   ├── pipeline/
│   │   ├── extraction.py
│   │   ├── confirmation.py
│   │   ├── corrections.py
│   │   └── finalize.py
│   ├── intents/
│   │   ├── router.py            # route(text, lang, scope, ctx) -> IntentResult
│   │   ├── deterministic.py     # warning words + phrase matching
│   │   ├── llm_fallback.py      # fixed enum, strict JSON, pydantic-validated
│   │   ├── handlers.py          # intent -> answer facts from DB + schedule
│   │   └── answers.py           # template rendering from phrases_{lang}.json
│   ├── calls/
│   │   ├── dialog.py            # state machines (welcome, dose, ask, escalation)
│   │   ├── orchestrator.py      # tick(), place_call(), on_no_answer()
│   │   ├── escalation.py        # streak -> alert + caregiver notify
│   │   └── bus.py               # EventBus
│   ├── api/                     # setup.py confirm.py calls.py ask.py dashboard.py demo.py events.py health.py
│   └── web/                     # setup.html phone.html dashboard.html, js/, css/
├── data/                        # publishable reference data + samples/ (3 images + 3 precomputed vision JSONs)
├── tests/                       # test_schedule.py, test_patterns.py, test_confirmation.py, test_dialog.py, test_intents.py, test_escalation.py
├── eval/                        # run_eval.py (imports pipeline/intents directly, no HTTP)
├── Dockerfile  docker-compose.yml  .env.example  README.md
```

### Structure Rationale

- **`domain/` is pure and import-restricted:** schedule engine is the highest-harm failure; pure code gets table-driven unit tests with no mocks, and the Phase 4 eval script can call it directly.
- **`providers/` with `demo/` as a sibling of `sarvam/`:** demo is a first-class implementation, not an `if DEMO:` scattered through code. One place picks implementations (`registry.py`); no other module ever reads an API key.
- **`pipeline/` vs `calls/` vs `intents/`:** setup-time (caregiver, long-lived session), call-time (patient, turn-based), and understanding (shared by both). `intents/` is shared by dose calls, Ask Nadi, and the strip check.
- **Flat enough for a vibe-coder:** no DI framework, no repository classes; plain functions taking a connection.
- **Async everywhere at the edge, sync sqlite inside:** endpoints and providers are `async`; SQLite calls are sub-millisecond local I/O and are called directly. Presidio init and image decode go through `asyncio.to_thread`. This avoids the classic bug of publishing to an `asyncio.Queue` from a threadpool thread.

## Architectural Patterns

### Pattern 1: DB-driven tick with a virtual clock (answers the time-travel question)

**What:** Do NOT create one APScheduler job per dose. APScheduler 3.x computes fire times from the real wall clock and cannot be time-travelled. Instead register exactly one `IntervalTrigger(seconds=5)` job (`max_instances=1`, `coalesce=True`) that calls `orchestrator.tick(clock.now())`. All "when" knowledge lives in table columns (`dose_groups.due_at`, `recall_at`). `Clock.now()` = real time + a persisted offset. Time travel = set offset so that `now` lands just past the next event, then call `tick()` immediately (do not wait for the 5 s heartbeat).

**When to use:** Always for Nadi. It also gives restart safety (SQLite volume survives; no jobstore needed) and makes the escalation/re-call logic testable by calling `tick(fake_now)` in unit tests with no scheduler running.

**Trade-offs:** Up to 5 s latency on real due times (irrelevant for a reminder call). Needs idempotent claiming. APScheduler is reduced to a metronome, which is fine. Pin `apscheduler>=3.11,<4`; 4.x is still alpha as of the latest sources found (MEDIUM, confirm on PyPI).

**Example:**
```python
# clock.py
class OffsetClock:
    def __init__(self, store): self.store = store            # app_state table
    def now(self) -> datetime:                               # always tz-aware UTC
        return datetime.now(timezone.utc) + timedelta(seconds=self.store.get_offset())
    def jump_to(self, target: datetime):
        self.store.set_offset((target - datetime.now(timezone.utc)).total_seconds())

# demo router
async def time_travel(deps):
    ev = next_event_after(conn, deps.clock.now())            # min(due_at, recall_at) of open groups
    deps.clock.jump_to(ev.at + timedelta(seconds=1))
    await deps.orchestrator.tick(deps.clock.now())           # fire right now
    deps.bus.publish("clock.changed", {"now": deps.clock.now().isoformat()})

# orchestrator.tick -- idempotent claim, no await while a write txn is open
async def tick(now):
    for g in repo.claim_due_groups(now):    # UPDATE ... SET status='calling' WHERE status IN ('pending','deferred') AND due/recall<=now RETURNING *
        await place_call(g)
    repo.expire_stale(now)                  # unanswered/overdue beyond grace -> missed -> escalation check
```

"Next event" must include re-call times, ringing timeouts, and stale-expiry, so one button advances through the whole 15-minute re-call story. Offer also "+15 min" and "Reset clock".

### Pattern 2: Server-driven dialog with a uniform Turn contract

**What:** The client never decides what to say. Every interaction returns the same shape:

```python
class Say(BaseModel):  text: str; lang: str; audio_url: str | None = None
class TurnOut(BaseModel):
    state: str
    say: list[Say]                 # client plays in order: audio_url if present else speechSynthesis(text, lang)
    expects: Literal["reply", "none"]
    quick_replies: list[str] = []  # demo-mode buttons: "Taken", "Not yet", "Which one?", "Repeat"
    ended: bool = False
```
Input is `{type: "text"|"audio"|"choice", value|blob}`. In live mode `audio` is transcribed by `STTProvider`; in demo mode the UI sends `text`/`choice`. The dialog engine only ever sees text.

**When to use:** Setup read-back, welcome/dose calls, Ask Nadi (all four are the same loop with different state machines).

**Trade-offs:** One extra round trip per turn (fine: turns are seconds apart). Gains: demo and live identical, real telephony can reuse the engine, and `TurnOut` is trivially snapshot-testable.

### Pattern 3: Closed-world intents; LLM may classify, never author

**What:** The LLM output type is `Literal[...]` intent enum + optional slot (e.g. a brand mention), validated with pydantic. Patient-facing text is always rendered from `phrases_{lang}.json` templates with slots filled from the DB. Router order is fixed and safety-first:

```
normalise (unicode digits -> ascii, casefold)
  -> warning_words match      (deterministic ONLY, always wins, any scope)
  -> out_of_scope denylist     (missed dose / side effect / stop / other medicine -> canned "ask doctor or pharmacist")
  -> phrase match for scope    (per-language JSON; scope restricts allowed intents)
  -> LLM classify (only if provider live; text passes through ScrubbedLLM)  -> else UNKNOWN
UNKNOWN -> "Please ask your doctor or pharmacist."
```

**Trade-offs:** More phrase-file authoring for ta/hi/en; much higher predictability. In demo mode `NullLLM` raises `Unavailable` so UNKNOWN is the fallback, which is honest and safe. The 30-utterance eval measures deterministic vs LLM-fallback hit rates separately (useful for the deck).

### Pattern 4: Field-level provenance instead of "confidence" alone

**What:** Each medicine field is `{value, confidence, source: vision|match|caregiver, status: ok|needs_confirm|unresolved}`. `needs_question(field)` is a pure function (value is None, confidence < 0.8, drug unmatched, or sound-alike match -> ask). A medicine cannot reach `confirmed` while any field is `unresolved`. "Never guess" becomes an invariant the finalize step asserts, not a UI nicety.

**Important (MEDIUM, from Sarvam docs):** Sarvam's current `doc_ai` flow is an asynchronous job (`POST /doc-ai/v1/job/digitise` -> poll `/job/{id}/status` -> download markdown/HTML), plus a schema-based `extract` mode returning JSON. Neither is documented as returning per-field confidence. Do not design around vision-provided confidence. `VisionProvider.extract()` should return `{raw_text, medicines:[{field: value}], field_confidence?: optional}`, and `pipeline/extraction` should DERIVE confidence from independent signals: drug-match score, whether the strength is valid for that brand in `drugs.csv`, whether the pattern parses via `shorthand.json`, and agreement between two passes if affordable. The pre-computed demo fixtures should carry the same derived-confidence shape so the loop is exercised.

### Pattern 5: Single choke point for PII (structural, not by convention)

**What:** The real Sarvam LLM client is constructed only inside `providers/sarvam/llm.py` and the registry always returns `ScrubbedLLM(inner)`. Callers cannot get an unscrubbed LLM.

```python
class ScrubbedLLM:
    def __init__(self, inner, scrubber): ...
    async def classify_json(self, prompt: str, schema: type[BaseModel], text: str):
        clean, _ = await asyncio.to_thread(self.scrubber.scrub, text)   # numerals normalised first
        return await self.inner.classify_json(prompt, schema, clean)
```
Presidio config: `AnalyzerEngine` with explicit registry: built-in `InAadhaarRecognizer`, `InPanRecognizer` (India recognizers are disabled by default and must be registered explicitly), custom `PatternRecognizer` for `IN_ABHA` (14 digits, `\d{2}-\d{4}-\d{4}-\d{4}`) and `IN_MOBILE` (`(?:\+91|0)?[6-9]\d{9}`), and a small spaCy model (`en_core_web_sm`; NER only drives PERSON-type entities, the India regex recognizers are unaffected). Normalise Devanagari/Tamil digits to ASCII BEFORE scrubbing or Aadhaar-in-Hindi slips through.

**Trade-offs:** Presidio NER is English-only; regex entities are language-independent, so coverage of numeric identifiers is good and coverage of names in Tamil/Hindi is not. State that precisely in the deck. Lazy-load Presidio (thread) so demo boot stays fast; in demo mode the LLM is null so nothing flows anyway, but unit-test the scrubber regardless.

## The Voice Confirmation Loop (setup state machine)

Owned by `pipeline/confirmation.py`. State is **derived from data plus one persisted `awaiting` field** on the prescription, so a page refresh or a crash resumes correctly and the machine is debuggable by reading rows.

```
                         ┌────────────────────────────────────────┐
 extraction done         │                                        │
      │                  ▼                                        │
      ▼            ┌───────────┐  all meds confirmed   ┌───────────────────┐
  INTRO ─────────▶ │ PICK_NEXT │ ────────────────────▶ │ DUPLICATE_CHECK   │
 "I read N         └─────┬─────┘                       │ (spoken caution   │
  medicines…"            │ first med not confirmed     │  only, if any)    │
                         ▼                             └─────────┬─────────┘
              any field status != ok ?                           ▼
               yes │              │ no                    ┌────────────┐ yes ┌──────────┐
                   ▼              ▼                       │  SUMMARY   │────▶│ FINALIZE │
            ┌────────────┐  ┌────────────┐                │ "N meds,   │     └────┬─────┘
            │ ASK_FIELD  │  │  READBACK  │◀───────────────│  confirm?" │          ▼
            │ (med, f)   │  │ (med)      │  re-read after └────────────┘     CONFIRMED
            └─────┬──────┘  └─────┬──────┘  correction          │ no/correct   (schedule, photo
        answer    │               │ reply                       └──▶ PICK_NEXT   deleted, welcome call)
  ┌───────────────┤      ┌────────┴─────────┬───────────────┐
  ▼               ▼      ▼ confirm          ▼ correction     ▼ unclear
parse value   unclear  mark med.status   apply_correction()  REPROMPT (max 2) -> typed-edit form
 -> set field  (max 2) = confirmed       -> re-run needs_    (always available as a button)
 -> status=ok  -> typed -> PICK_NEXT      question -> READBACK
              edit
```

Rules:

1. **Order:** unresolved/low-confidence fields are asked BEFORE the read-back of that medicine ("I couldn't read the strength of the second medicine, please say it"), so the read-back never speaks a guess as fact.
2. **Read-back template** (from `phrases_{lang}.json`): brand + generic + strength + "{n} tablet {timing in plain words} {food}". Tamil/Hindi sentences contain Latin-script brand names; verify Bulbul pronounces them acceptably (UNVERIFIED), since TTS mispronunciation here undermines the core value.
3. **Reply handling order:** yes/no phrases (`phrases_*.json`) -> correction grammar (number regex "500 not 650", slot words "afternoon also" mapped via `shorthand.json`, "N days") -> LLM correction parse (scrubbed, closed schema) -> else unclear.
4. **Closed correction schema:** `Correction{op: set|add_slot|remove_slot|delete_medicine, field, value}`. `apply_correction(medicine, correction) -> medicine` is pure and unit-tested. LLM output that fails pydantic validation counts as unclear, never applied.
5. **Typed edit and clicked answers are the same path** (they produce the same `Correction`s), which is what makes demo mode honest.
6. **Sound-alike pairs** (`sound_alike.csv`) force `needs_confirm` even at high score.
7. **Duplicate-ingredient caution** is spoken once, caution text only, and recorded as an informational flag (not an alert).
8. **Finalize** (transactional): assert no unresolved fields -> insert groups/slots -> mark prescription confirmed -> commit -> delete photo -> publish `call.incoming` welcome. Commit first, unlink second.

## The Dose-Call State Machine and Escalation

Owned by `calls/dialog.py` (per-turn) and `calls/orchestrator.py` (per-tick). Two layers:

**Group lifecycle (persistent, driven by tick):**

```
 PENDING ──due_at<=now──▶ CALLING(attempt 1) ──taken──▶ TAKEN
                              │ not_yet / no answer / hang-up
                              ▼
                          DEFERRED (recall_at = now+15m) ──recall_at<=now──▶ CALLING(attempt 2)
                                                                                 │ taken ─▶ TAKEN
                                                                                 │ not_yet / no answer
                                                                                 ▼
                                                                              MISSED ──▶ escalation check
 any non-terminal ──due_at older than grace (e.g. 60 min), no call made──▶ MISSED (stale, e.g. after downtime)
 TAKEN can also be set by: Ask Nadi "I took it", caregiver mark (resolution_source recorded)
```

**Call dialog (turn-level):**

```
RINGING ──Answer──▶ GREETING  (identify as automated assistant; medicines due, count, food relation)
   │ ring timeout (30 s)         │
   ▼                             ▼
NO_ANSWER (counts as         AWAIT_REPLY ◀────────────────────────────────┐
 non-confirmation)               │ intent                                  │
   ┌────────┬───────────┬────────┼───────────┬──────────────┐             │
   ▼        ▼           ▼        ▼           ▼              ▼             │
 taken   not_yet    which_one  repeat    warning_symptom   other/unknown   │
 record  attempt==1:  describe   re-say   emergency script  "Please ask    │
 +thanks  say "I'll   brand+     greeting + caregiver alert  your doctor   │
 ENDED    call in 15  generic    ────────────────────────▶  + dashboard    │
 (taken)  min"; set   ──────────▶ AWAIT_REPLY  ENDED(flag)   flag         │
          DEFERRED    (turn cap)                             or pharmacist"│
          ENDED                                              then re-ask once ┘
          attempt==2: mark MISSED, ENDED (turn cap 4 -> ENDED as non-confirmation)
```

Rules:

- **Warning words are checked on every utterance in every scope, before anything else.** They create an alert (`warning_symptom`, severity high, deduped per call) and end with "Please see a doctor right now".
- **"Missed" is defined once:** a group whose second attempt ended without `taken` (not_yet, no answer, or hang-up), or a stale group. Put this definition in the requirements; it is the hinge of escalation.
- **Consecutive missed:** computed from data, not a counter column. `missed_streak(groups_ordered_by_due_at_desc_where_due_at<=now)` counts leading MISSED groups until a TAKEN. When it reaches 2, insert alert `missed_streak` with `dedupe_key = f"{patient}:{first_missed_group_id_of_streak}"` (UNIQUE), then publish `alert.created` and a caregiver notification. This is idempotent across ticks and trivially unit-testable.
- **Caregiver channel:** minimum is alert row + dashboard live update + toast. Optional (cut order): the caregiver device frame in the phone page also rings with a scripted `escalation` call (`expects: none`).
- **Welcome call** reuses the dose engine with scope `welcome`: identity line, medicine list with plain timing and safe purpose (sensitivity flag -> "as advised by your doctor"), "I will call at dose times; you can call me any time", no reply required beyond acknowledgment.
- **Dose grouping:** one call per `dose_groups` row (unique `(patient_id, due_at)`). AC/PC offsets can split one meal into two calls (07:30 and 08:30). DECISION NEEDED in requirements: group on exact `due_at` (simple, predictable, recommended) vs merge items within a window. Document the AC = -30 min / PC = +30 min offsets as explicit assumptions.
- **Ask Nadi "I took it"** resolves the nearest open group within a window (e.g. due within the last 90 minutes or next 30) via the schedule engine's `due_window(now)`, and writes `resolution_source='ask_nadi'`.

## How the Browser Phone Receives Server-Initiated Calls

**Recommendation: Server-Sent Events (SSE) for server -> browser, plain POST for browser -> server. Not WebSocket, not polling as primary.**

| Option | Verdict | Why |
|--------|---------|-----|
| **SSE** | **Use** | Traffic is one-way (ring, alert, clock changed). Native `EventSource` auto-reconnects, supports `Last-Event-ID`, is plain HTTP so it works through Docker port mapping with zero config, no client library. Single uvicorn worker means an in-process `asyncio.Queue` fan-out is enough |
| WebSocket | Skip | Bidirectional is not needed: caller turns are short POSTs. Audio is not streamed in the demo (record an utterance blob, POST it). More lifecycle code (ping/pong, close handling) for no gain |
| Polling | Fallback only | Keep `GET /api/phone/{patient_id}/state` (returns the current ringing call, if any). The phone page calls it on SSE (re)connect and on `visibilitychange`, so a missed event can never lose a call |

Design details:

- **Ring is a DB row, SSE is a doorbell.** `place_call()` inserts `calls(state='ringing')` then publishes `call.incoming {call_id, kind, patient_id}`. On any (re)connect the client fetches `/state` and recovers. Never rely on the event alone.
- **One endpoint:** `GET /api/events?patient_id=..&role=patient|caregiver|dashboard`. Event types: `call.incoming`, `call.ended`, `alert.created`, `dose.updated`, `clock.changed`. Send a `: keepalive` comment every 15 s.
- **Autoplay policy:** browsers block audio/speechSynthesis until a user gesture. The ringing screen's **Answer** button is the gesture, so first speech is allowed. Do not start speaking on SSE arrival.
- **Browser limits:** HTTP/1.1 allows ~6 connections per origin; phone + dashboard + setup tabs is fine, but do not open a second EventSource per component. One shared `sse.js`.
- **Server constraints:** must run `uvicorn --workers 1` (in-process scheduler AND in-process bus; two workers would double-fire calls and split SSE subscribers). Put this in the Dockerfile CMD and a comment.
- **Voice input in browser:** `MediaRecorder` blob -> `POST /api/calls/{id}/turn` (multipart). The mic requires a secure context: `localhost` works, `http://<LAN-IP>:8000` does NOT. Judges on another device get typed/clicked fallback automatically; detect `navigator.mediaDevices` and hide the mic button. Browser blobs are webm/opus; confirm Sarvam STT accepted formats (UNVERIFIED) and keep any transcoding inside `providers/sarvam/stt.py` (ffmpeg in the image only if required).
- **Real telephony (optional):** `ExotelTelephony.place_call()` replaces `BrowserPhone` behind the same `TelephonyProvider` protocol; the dialog engine is unchanged. It needs a publicly reachable webhook URL (tunnel), which is why it is first on the cut list. `BrowserPhone` stays registered even in live mode because it is the core demo.

## Data Flow

### Setup flow (caregiver, setup.html)

```
Profile form --POST--> patients (consent required)
Upload / pick sample --POST--> prescriptions(status=extracting), photo -> uploads/<uuid> (samples are COPIED, never referenced)
   -> VisionProvider.extract()      live: Sarvam doc_ai job (async poll)    demo: fixture JSON keyed by sample id
   -> pipeline/extraction: schema-validate -> drug_matcher (rapidfuzz+metaphone) -> enrich (generic, FDC, purpose, sensitivity)
      -> derive field confidence/status -> insert medicines rows
   -> confirmation loop (turn endpoint, TurnOut contract):
        TTSProvider (live: Bulbul audio, in-memory LRU cache keyed by hash(text,lang,voice) | demo: no audio, browser speechSynthesis)
        reply: STTProvider (live) | typed/clicked (demo) -> corrections -> [ScrubbedLLM fallback] -> apply_correction -> DB
   -> finalize: domain.schedule.generate_slots() -> dose_groups + dose_slots (full course, materialised up front)
              -> commit -> delete photo -> welcome call rings on phone.html
```

### Dose-call flow (patient, phone.html)

```
APScheduler heartbeat (5 s) -> tick(clock.now()) -> claim due group (atomic UPDATE..RETURNING)
  -> calls row (ringing) -> EventBus -> SSE call.incoming -> phone.html rings
  -> [Answer] POST /api/calls/{id}/answer -> dialog.step -> TurnOut (say[] from templates; TTS audio or browser TTS)
  -> user speaks/clicks -> POST /turn -> STT? -> intents.router (warning > out-of-scope > phrases > [LLM]) -> dialog.step
  -> effects: record taken (group+slots+adherence_events, one txn) | set recall_at | mark missed -> escalation.check -> alerts -> SSE alert.created
  -> dashboard.html receives dose.updated/alert.created and refetches /api/dashboard/{patient}
```

### Ask Nadi flow (reactive)

```
Phone "Call Nadi" button (or caregiver device) -> POST /api/calls {direction: inbound, kind: ask}
  -> utterance -> intents.router (scope=ask, role=patient|caregiver) -> handler reads DB/schedule -> answers.render(template, facts)
  strip check: spoken/typed brand -> drug_matcher restricted to patient's medicines first, then global drugs.csv
     -> {on_prescription & due_now | on_prescription not due | not on prescription -> "please show your chemist"}
  caregiver "Did Amma take her medicines today?" -> adherence.day_summary(today) -> template
```

### Time-travel flow (demo)

```
Dashboard/phone "Next dose" -> POST /api/demo/time-travel -> next_event_after() -> clock.jump_to() -> tick() immediately
  -> normal dose-call flow runs unchanged (it cannot tell it is virtual) -> SSE clock.changed updates the on-screen virtual time
Rule: every datetime written to the DB comes from clock.now(); all stored UTC ISO strings; display Asia/Kolkata.
```

### State Management (client)

```
Server is authoritative. Each page = fetch initial state + subscribe SSE + POST actions.
No client-side state machine; the page renders TurnOut and nothing else.
```

## SQLite Schema Sketch

Reference data (drugs, phrases, intents, warning words) stays in memory, loaded once; the DB holds only per-patient state. Open with `PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000;`. All timestamps UTC ISO-8601 TEXT.

```sql
CREATE TABLE patients (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, phone TEXT, language TEXT NOT NULL CHECK (language IN ('ta','hi','en')),
  caregiver_name TEXT, caregiver_phone TEXT,
  breakfast TEXT DEFAULT '08:00', lunch TEXT DEFAULT '13:30', dinner TEXT DEFAULT '20:30', bedtime TEXT DEFAULT '22:00',
  consent_calls INTEGER NOT NULL, consent_caregiver_view INTEGER NOT NULL, created_at TEXT NOT NULL);

CREATE TABLE prescriptions (
  id INTEGER PRIMARY KEY, patient_id INTEGER NOT NULL REFERENCES patients(id),
  status TEXT NOT NULL,                -- extracting | confirming | confirmed | abandoned
  source TEXT NOT NULL,                -- upload | sample:<id>
  photo_path TEXT, photo_deleted_at TEXT,
  awaiting TEXT,                       -- JSON: {"kind":"confirm|field|summary","med_id":..,"field":..}
  extraction_json TEXT,                -- raw provider output kept ONLY until confirmation; null it at finalize
  start_date TEXT, created_at TEXT NOT NULL, confirmed_at TEXT);

CREATE TABLE medicines (
  id INTEGER PRIMARY KEY, prescription_id INTEGER NOT NULL REFERENCES prescriptions(id), position INTEGER NOT NULL,
  brand TEXT, drug_key TEXT,           -- key into drugs.csv (NULL = unmatched)
  strength TEXT, form TEXT, dose_count REAL, pattern_raw TEXT, pattern_slots TEXT,  -- JSON {"breakfast":1,"dinner":1}
  food TEXT CHECK (food IN ('AC','PC','none')), duration_days INTEGER, is_sos INTEGER DEFAULT 0, end_date TEXT,
  field_meta TEXT NOT NULL,            -- JSON per field: {confidence, source, status}
  match_meta TEXT,                     -- JSON: score, candidates, sound_alike
  status TEXT NOT NULL DEFAULT 'pending');   -- pending | confirmed | removed

CREATE TABLE dose_groups (            -- one call's worth of doses
  id INTEGER PRIMARY KEY, patient_id INTEGER NOT NULL REFERENCES patients(id),
  due_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',   -- pending|calling|deferred|taken|missed
  attempts INTEGER NOT NULL DEFAULT 0, recall_at TEXT, last_call_id INTEGER,
  resolved_at TEXT, resolution_source TEXT,                       -- call | ask_nadi | caregiver | stale
  UNIQUE (patient_id, due_at));
CREATE INDEX ix_groups_status_due ON dose_groups(status, due_at);

CREATE TABLE dose_slots (             -- one medicine within a group; dashboard counts these
  id INTEGER PRIMARY KEY, group_id INTEGER NOT NULL REFERENCES dose_groups(id),
  medicine_id INTEGER NOT NULL REFERENCES medicines(id), meal_label TEXT NOT NULL,  -- breakfast|lunch|dinner|bedtime
  dose_count REAL NOT NULL, food TEXT, status TEXT NOT NULL DEFAULT 'pending',
  UNIQUE (group_id, medicine_id));

CREATE TABLE calls (
  id INTEGER PRIMARY KEY, patient_id INTEGER NOT NULL REFERENCES patients(id),
  direction TEXT NOT NULL,            -- outbound | inbound
  kind TEXT NOT NULL,                 -- welcome | dose | ask | escalation
  group_id INTEGER REFERENCES dose_groups(id), attempt_no INTEGER, language TEXT NOT NULL,
  transport TEXT NOT NULL DEFAULT 'browser',
  state TEXT NOT NULL, outcome TEXT,  -- ringing|active|ended ; taken|deferred|missed|no_answer|flagged
  created_at TEXT NOT NULL, answered_at TEXT, ended_at TEXT);

CREATE TABLE call_turns (             -- minimal retention: intent + source; raw text optional, off by default
  id INTEGER PRIMARY KEY, call_id INTEGER NOT NULL REFERENCES calls(id), seq INTEGER NOT NULL,
  speaker TEXT NOT NULL, intent TEXT, intent_source TEXT,   -- deterministic | llm | none
  text TEXT, created_at TEXT NOT NULL);

CREATE TABLE adherence_events (       -- append-only audit log; projection lives on dose_groups/slots
  id INTEGER PRIMARY KEY, patient_id INTEGER NOT NULL, group_id INTEGER, slot_id INTEGER,
  type TEXT NOT NULL,                 -- call_placed|no_answer|reply_taken|reply_not_yet|recall_scheduled|marked_taken|missed|escalated
  source TEXT, meta TEXT, at TEXT NOT NULL);

CREATE TABLE alerts (
  id INTEGER PRIMARY KEY, patient_id INTEGER NOT NULL, type TEXT NOT NULL,  -- missed_streak | warning_symptom
  severity TEXT NOT NULL, payload TEXT, created_at TEXT NOT NULL, acknowledged_at TEXT,
  dedupe_key TEXT UNIQUE);

CREATE TABLE app_state (key TEXT PRIMARY KEY, value TEXT);   -- clock_offset_seconds, schema_version
```

Notes: write `dose_groups`/`dose_slots` status and `adherence_events` in the SAME transaction through one `record_*` function so projection and log cannot diverge. `extraction_json` and `photo_path` are nulled at finalize. Never hold a write transaction across an `await`.

## Where Presidio Sits, and Photo Deletion

```
caregiver/patient utterance (text) --> intents / corrections
                                         │ deterministic path: no external call, no scrubbing needed
                                         └ fallback path: ScrubbedLLM -> [normalise numerals -> Presidio scrub] -> Sarvam LLM -> pydantic-validated enum/closed schema

prescription photo --> VisionProvider (Sarvam) -- NOT covered by Presidio (text-only) -- see Pitfalls
photo lifecycle: uploads/<uuid> written at upload -> used for extraction + preview during loop
                 -> finalize commit -> unlink + photo_deleted_at set
                 -> janitor() hourly: delete uploads older than 24 h for abandoned/unconfirmed prescriptions
```

- Samples: demo "upload" copies `data/samples/x.jpg` into `uploads/` so the deletion code can never touch repo assets. Test: after finalize, `uploads/` is empty and `data/samples/` untouched.
- Preview route `/api/prescriptions/{id}/photo` returns 404 once deleted.
- Never log request bodies, transcripts or LLM payloads in the clear. TTS audio cache is in-memory only (prompts contain patient names).

## Scaling Considerations

| Scale | Architecture Adjustments |
|-------|--------------------------|
| Hackathon / 1-10 patients | The design as written. One process, SQLite, in-process bus and scheduler |
| ~1k patients | Still one process is workable if the tick query is indexed (`status, due_at`) and provider calls are async; move TTS cache to disk; Sarvam rate limits (Vision lists 10 req/min) become the first wall |
| 10k+ | Out of scope. Would need Postgres, an external queue/worker for calls, a real telephony provider, and Redis/pubsub for SSE. Do not build any of this; just keep `tick()` and `EventBus` behind small interfaces so they can be swapped |

### Scaling Priorities

1. **First bottleneck:** provider latency/rate limits on the voice turn (STT + intent + TTS), not the DB. Cache template TTS; pre-synthesise the next likely prompt.
2. **Second bottleneck:** single-process scheduler/bus. Fix by splitting a worker, which is explicitly not needed now.

## Anti-Patterns

### Anti-Pattern 1: One APScheduler job per dose

**What people do:** `scheduler.add_job(call, 'date', run_date=slot)` for every slot, then try to fake time travel by mocking `datetime`.
**Why it's wrong:** APScheduler uses real time; jobs don't move when the virtual clock does; MemoryJobStore loses everything on restart; re-call and escalation become fragile.
**Do this instead:** Pattern 1 (DB rows + heartbeat tick + `Clock`).

### Anti-Pattern 2: `if DEMO_MODE:` branches through business logic

**What people do:** skip steps in demo ("fake the schedule", "hardcode the call").
**Why it's wrong:** the deck is checked against code; the demo stops proving the product, and live mode breaks untested.
**Do this instead:** fake only provider outputs; badge lists exactly which capabilities are demo (`/api/capabilities`).

### Anti-Pattern 3: Free-form LLM text to the patient (or LLM deciding dose logic)

**What people do:** "let the model answer questions about the prescription".
**Why it's wrong:** medical-advice risk; unpredictable; explicitly out of scope.
**Do this instead:** Pattern 3, templates + closed enum.

### Anti-Pattern 4: Silent fixture return in demo for arbitrary uploads

**What people do:** user uploads any photo in demo mode and gets the fixture back.
**Why it's wrong:** looks like OCR works on anything; dishonest to judges.
**Do this instead:** in demo mode the setup page offers the 3 samples (and clearly says "Demo mode: sample prescriptions only"); arbitrary upload is enabled only when the vision capability is live.

### Anti-Pattern 5: Client-side dialog logic / client-chosen speech

**What people do:** put "if taken then say thanks" in JS.
**Why it's wrong:** duplicates logic; real telephony cannot reuse it; untestable.
**Do this instead:** Pattern 2.

### Anti-Pattern 6: Publishing events from threads / holding transactions across awaits

**What people do:** `def` endpoints in the threadpool calling `queue.put_nowait`; open a write txn, `await` a provider, commit.
**Why it's wrong:** non-thread-safe asyncio queue misses events silently; SQLite "database is locked" under the tick.
**Do this instead:** async endpoints, short sync transactions, provider call outside the transaction.

## Integration Points

### External Services

| Service | Integration Pattern | Notes |
|---------|---------------------|-------|
| Sarvam Vision (`doc_ai`) | `VisionProvider`; async job: submit -> poll status -> fetch result. Prefer `extract` with a JSON schema if available for the account, else `digitise` to markdown + LLM structuring | Job-based, not instant; show progress in UI; rate limit listed as 10 req/min; model-version docs are inconsistent (1.5 vs 2.1). No documented per-field confidence (MEDIUM) |
| Sarvam STT (Saaras) | `STTProvider.transcribe(audio, lang, hints)` | Docs list Saaras v4 as the current model. `keyterms` support is NOT confirmed in docs (UNVERIFIED, LOW). Do not depend on it: re-match transcript against the patient's own brand vocabulary after STT |
| Sarvam TTS (Bulbul) | `TTSProvider.synthesize(text, lang) -> audio bytes/URL`; `bulbul:v3` is stable, a v4 Flash is listed; `ta-IN`, `hi-IN`, `en-IN` supported | Cache by `(text, lang, voice)`; SDK param naming (`language_code` vs `target_language_code`) conflicts across docs, check SDK version |
| Sarvam LLM (`sarvam-105b`) | `LLMProvider.classify_json(...)` behind `ScrubbedLLM` | Strict JSON + pydantic validation; one retry; failure -> UNKNOWN / unclear |
| Telephony (Exotel / Samvaad) | `TelephonyProvider` adapter | Optional, needs public webhook; first thing cut |

### Internal Boundaries

| Boundary | Communication | Notes |
|----------|---------------|-------|
| `api/*` -> services | Direct async calls | Routers contain no logic |
| `pipeline`/`calls`/`intents` -> `domain` | Direct pure calls | `domain` imports nothing from the rest of `app/` |
| services -> `providers` | Via `Providers` object injected from registry (FastAPI dependency) | No module reads env/keys except `config` and `providers/sarvam` |
| `orchestrator` -> browser | `EventBus.publish()` -> SSE | DB row first, event second |
| `intents` <-> `calls/dialog` | `route()` returns `IntentResult`; dialog owns state | Scope restricts allowed intents |
| eval script -> app | Imports `pipeline`, `intents`, `domain` directly | Needs no FastAPI import side effects; latency from `TimedProvider` |

## Suggested Build Order (mapped to the 4 coarse phases)

Dependency spine: `config/Clock/db` -> `provider Protocols + demo impls` -> `domain/schedule` -> `extraction/matching` -> `confirmation` -> `finalize` -> `intents (deterministic)` -> `dialog + orchestrator` -> `escalation/alerts` -> `dashboard` -> `Ask Nadi` -> `eval`.

**Phase 1: Skeleton + demo mode (Fri 27).** Build the foundations that everything hangs on, and de-risk the two riskiest-but-cheap things:
1. `config` + capability resolver + `/health` + `/api/capabilities` + mode badge; Dockerfile (python:3.11-slim, `--workers 1`) with Presidio + spaCy small model + rapidfuzz + metaphone installed and import-smoke-tested at build time (image build time/size is a hidden risk, find it today).
2. Full `schema.sql` (the whole sketch above, even if unused), `Clock`/`OffsetClock`, `EventBus`.
3. Provider Protocols + demo implementations + registry. Stub `ReferenceData` loader with real interfaces.
4. **SSE ping-pong:** `POST /api/demo/ring` -> phone.html rings -> Answer -> browser speechSynthesis speaks a hardcoded `TurnOut`. This proves the core demo transport, autoplay gesture handling, and reconnect recovery before any domain logic exists.
5. Static pages (setup/phone/dashboard shells), 3 sample images + precomputed vision JSON.

**Phase 2: Setup flow (Sat 28).** Order inside the phase matters:
1. `domain/patterns` + `domain/schedule` + tests FIRST (pure, independent, highest harm).
2. `drug_matcher` + `duplicates` + tests against `drugs.csv`.
3. `VisionProvider`: demo fixtures first, then Sarvam `doc_ai` adapter (needs a probe against the live API before writing; see Pitfall flags).
4. `pipeline/extraction` with derived field confidence.
5. `confirmation` state machine + `corrections` (deterministic grammar and yes/no phrases first; buttons/typed path); setup page UI wired to the Turn contract.
6. TTS/STT adapters on the setup page (live mode).
7. `finalize` (slot generation, photo delete) and janitor.
8. Last: Presidio `ScrubbedLLM` + LLM correction fallback (optional path; the loop works without it).

**Phase 3: Calls (Sun 29).**
1. `intents` deterministic layer incl. warning words and out-of-scope (needed by dose replies AND Ask Nadi; build once, early).
2. `dialog` state machines + `orchestrator.tick` + welcome call, then dose call with re-call.
3. Time travel (`next_event_after`) and the end-to-end demo path: setup -> welcome -> time-travel -> dose call -> not yet -> +15 -> taken.
4. Missed/escalation (`missed_streak`, alerts, SSE) + warning-symptom alert.
5. Dashboard read models and live refresh.
6. Ask Nadi handlers incl. strip check and days left; LLM intent fallback.
7. Cut order if short (as in PROJECT.md): real telephony, then caregiver query, then days left. Keep caregiver ring-on-escalation as an additional cut candidate before the three above.

**Phase 4: Ship (Mon 30).** Eval script imports `domain`/`pipeline`/`intents` directly (extraction accuracy before/after confirmation uses the confirmation corrections as scripted inputs; 30-utterance intent accuracy split deterministic vs LLM; latency from `TimedProvider`); fresh-clone `docker compose up` with no `.env`; `.env.example` completeness check; README.

**Research flags for phases:**
- Phase 2: needs a live probe of Sarvam Vision/`doc_ai` (job flow, schema extract, any confidence output, latency) and Bulbul pronunciation of Latin brand names inside Tamil/Hindi text before committing to the read-back UX. Matches the project rule "verify live APIs before building integrations".
- Phase 2: STT `keyterms` and accepted audio formats from browser `MediaRecorder` (UNVERIFIED).
- Phase 3: standard patterns (SSE, tick loop); low research need. The product decisions (definition of "missed", grouping rule, AC/PC offsets, QID mapping, ongoing-medicine default duration) need to be settled in requirements, not discovered in code.

## Sources

- Project brief and PROJECT.md (local, authoritative for scope and constraints)
- [APScheduler version history / migration notes](https://apscheduler.readthedocs.io/en/master/versionhistory.html), [APScheduler PyPI 4.0.0 alphas](https://pypi.org/project/APScheduler/4.0.0a5), [AsyncIOScheduler docs](https://apscheduler.readthedocs.io/en/stable/modules/schedulers/asyncio.html) (MEDIUM: 3.11.x stable, 4.x pre-release as of latest found)
- [Sarvam models overview](https://docs.sarvam.ai/api/getting-started/models.md) (Saaras v4, Bulbul v3 stable / v4 Flash, `sarvam-105b`) (MEDIUM)
- [Sarvam Vision / Document AI](https://docs.sarvam.ai/api/getting-started/models/sarvam-vision.md), [Document Intelligence overview](https://docs.sarvam.ai/api/api-guides-tutorials/document-intelligence/overview.md), [job lifecycle](https://docs.sarvam.ai/api/api-guides-tutorials/document-intelligence/job-lifecycle.md) (MEDIUM: async job flow, md/HTML/JSON outputs, no documented per-field confidence)
- [Sarvam SDKs](https://docs.sarvam.ai/api/sdks), [quickstart](https://docs.sarvam.ai/api/getting-started/quickstart) (MEDIUM: SDK param naming inconsistent across pages)
- [Presidio supported entities](https://microsoft.github.io/presidio/supported_entities), [customizing the analyzer](https://microsoft.github.io/presidio/samples/python/customizing_presidio_analyzer) (MEDIUM: India recognizers disabled by default, register explicitly; check PAN regex and Aadhaar presence against installed version)
- Architectural patterns (DB-driven scheduler tick, SSE vs WebSocket, closed-intent dialog engines): established practice, author synthesis (HIGH for pattern fit, not a single citable source)

---
*Architecture research for: voice-first medication adherence companion (Nadi)*
*Researched: 2026-11-27*
