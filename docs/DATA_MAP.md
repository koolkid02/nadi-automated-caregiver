# Where Nadi keeps data, and how

For mentors. Checked against the code on 13 Dec 2026 (`app/db/schema.sql`, `app/db/repo.py`, `app/db/connection.py`, `app/rx/store.py`,
`app/config.py`, `docker-compose.yml`, `Dockerfile`, `app/speech.py`, `app/debug_trace.py`, `app/privacy.py`, `app/alerts/*`).
Where something could not be confirmed from code it says so. The voice side is in [VOICE_OVERVIEW.md](VOICE_OVERVIEW.md).

## A. Storage map

```mermaid
flowchart LR
    subgraph B["Browser"]
        B1["Nothing patient-related.<br/>localStorage: cg_lang (en/hi)<br/>sessionStorage: nadi_phone_sound<br/>Audio blobs: memory only"]
    end
    subgraph APP["FastAPI app (one worker)"]
        P["Providers:<br/>demo or Sarvam"]
    end
    subgraph VOL["Docker volume nadi-data = /code/data/runtime"]
        DB[("nadi.sqlite3<br/>WAL mode")]
        UP["uploads/<br/>photo until confirmed"]
        TC["tts_cache/<br/>mp3 by hash"]
        DT["debug_trace.log<br/>only NADI_DEBUG_TRACE=1"]
    end
    subgraph IMG["Baked into image (read-only use)"]
        RD["data/: drugs.csv, shorthand.json,<br/>phrases, symptoms.json,<br/>intents, audio/*.mp3"]
    end
    subgraph EXT["Sarvam (only with a key)"]
        S1["STT: audio + keyterms"]
        S2["TTS: line text"]
        S3["LLM: scrubbed text"]
        S4["Vision: photo"]
    end
    B <--> APP
    APP --> DB
    APP --> UP
    APP --> TC
    APP -.-> DT
    APP --> RD
    P --> S1
    P --> S2
    P --> S3
    P --> S4
```

- **SQLite file:** `data/runtime/nadi.sqlite3` (`Settings.db_path`, from `NADI_RUNTIME_DIR`, default `data/runtime`). One connection per
  request or job, `journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=5000` (`app/db/connection.py`). WAL adds `-wal` and `-shm`
  files beside it. Schema is applied idempotently at startup (`init_db`), with in-place `ALTER TABLE` migrations for old volumes.
- **Volume:** `docker-compose.yml` mounts the named volume `nadi-data` at `/code/data/runtime` only. Everything else under `/code/data`
  comes from the image, so a stale volume cannot shadow updated reference data (stated in `data/README.md`). The container runs as
  user `nadi` (uid 1000) with one worker, because the scheduler is in-process.
- **No config file is read by the app;** settings come from environment variables only (`app/config.py`). `.env` is gitignored.
- **Reference data (baked, not patient data):** `drugs.csv`, `sound_alike.csv`, `shorthand.json`, `phrases_{en,hi}.json`,
  `ask_phrases_*.json`, `emergency_phrases_*.json`, `event_phrases.json`, `symptoms.json`, `warning_words.json`, `intents_*.json`,
  `ask_intents.json`, `lexicon.json`, `profile_rules.json`, `voice.json`, `samples/`, `eval/`, and `audio/` (501 committed Bulbul mp3s
  named by a 16-hex key). `data/README.md`: only fictional, self-made content belongs there.
- **TTS audio lookup** (`app/speech.py`): committed `data/audio/<key>.mp3`, else cached `runtime/tts_cache/<key>.mp3`, else live
  Bulbul synthesis (written atomically to the cache), else none and the browser voice speaks. The key is a hash of model, speaker,
  language, pace and text (`app/voice.py`), so the cache never plays stale audio. I found no code that expires or trims the cache.
- **Browser:** the only storage found in `app/web` is `localStorage["cg_lang"]` (caregiver language) and
  `sessionStorage["nadi_phone_sound"]` (sound enabled flag). The page gets live updates from `/api/events` (server-sent events).
  Recorded audio is posted and dropped; the server also keeps it in memory only and never writes it.

### What goes to Sarvam, and what does not

| Call | Sent | Not sent |
|---|---|---|
| Speech to text (Saaras) | The audio clip, the language, and `keyterms` (the patient's matched medicine names) | Nothing is stored by Nadi afterwards |
| Text to speech (Bulbul) | The line to speak (a fixed phrase with slot values such as medicine names, times; Ask Nadi fixed answers) | Only when there is no committed or cached audio |
| LLM (sarvam-105b) | Text after the Presidio scrub (below), plus a fixed system prompt | The patient's and caregiver's names and phone numbers are redacted first; text with digits left over is refused |
| Vision (Document AI) | The prescription image, on the live path only | Not sent when `NADI_OCR_ENGINE` selects on-device OCR (`tesseract`, `rapidocr`, `pdf_text`) |
| Everything with no key | Nothing leaves the machine | Demo mode |

Whether the TTS text can contain the patient's nickname was not checked line by line; the dose lines are built from medicine names
and times.

## B. Tables (SQLite, `app/db/schema.sql`)

Declared foreign keys are drawn solid. Several tables link by a plain id column with no declared key (noted in the text), so the diagram
labels those "logical". Columns shown are the key ones only.

### Patient and setup profile

```mermaid
erDiagram
    patients ||--o| patient_profile : "profile"
    patients ||--o| patient_settings : "family rules"
    patients ||--o{ patient_contacts : "contacts"
    patients {
        int id PK "always 1"
        text name
        text language "en hi ta kn (CHECK)"
        text caregiver_name
        text breakfast "lunch dinner bedtime"
        int consent_calls
        int consent_caregiver_view
        text consent_text_version
    }
    patient_profile {
        int patient_id PK
        text nickname
        text quiet_from
        int quiet_enabled
        text allergies_json
        text doctor_name
    }
    patient_settings {
        int patient_id PK
        int reminders
        int urgent_words
        text order_mode "ask or budget"
    }
    patient_contacts {
        int id PK
        int position
        text name
        text phone
    }
```

Owner: `app/db/repo.py` writes `patients` (single row, upsert in one `BEGIN IMMEDIATE` transaction; consent timestamp and wording
version move together). `app/profile_settings.py` writes `patient_profile`, `patient_contacts`, `patient_settings`.
The language CHECK allows `ta` and `kn`, but only English and Hindi are built.

### Prescriptions, medicines, dose schedule

```mermaid
erDiagram
    patients ||--o{ prescriptions : has
    prescriptions ||--o{ medicines : lists
    medicines ||--o{ dose_events : "logical"
    dose_slots ||--o{ calls : "logical, group_id"
    prescriptions {
        text id PK
        text source "sample upload typed"
        text status "extracting confirming confirmed ..."
        text session_json "working copy while confirming"
        text photo_name
        text photo_deleted_at
        text doctor
    }
    medicines {
        int id PK
        text prescription_id FK
        text brand
        text pattern_code
        text slots_json
        text food "AC PC or null"
        int active
        real stock_left
        int confirmed_by_voice
    }
    dose_slots {
        int id PK
        text group_key UK
        text day
        text meal
        text status "calling waiting taken missed ..."
        text recall_at
        text items_json
    }
    dose_events {
        int id PK
        int medicine_id
        text scheduled_at
        text status
        int call_id
    }
```

Owners: `app/rx/store.py` (prescriptions, medicines, photo deletion, the janitor); `app/calls/dose_store.py` (dose_slots, dose_events).
`dose_slots.group_key` is UNIQUE and `calls` has a partial unique index on `(group_id, attempt_no)` for dose calls, so a slot cannot be
rung twice. `medicines.patient_id` and `dose_events.medicine_id` are plain columns, not declared keys.

### Calls, turns and events

```mermaid
erDiagram
    patients ||--o{ calls : "patient_id"
    calls ||--o{ call_turns : "turns"
    calls ||--o| setup_calls : "setup state"
    prescriptions ||--o{ setup_calls : "for"
    calls {
        int id PK
        text direction "outbound inbound"
        text kind "dose test setup inbound emergency"
        text slot_label
        int group_id
        int attempt_no
        text state "ringing active ended"
        text outcome
    }
    call_turns {
        int id PK
        int call_id FK
        int seq "unique per call"
        text speaker "nadi patient"
        text phrase_id
        text intent
        text intent_source "tap stt llm silence"
        text text "NULL for a spoken patient reply"
    }
    call_events {
        int id PK
        int call_id "logical"
        text intent
        text quote "the words, see section C"
    }
    activity_events {
        int id PK
        text kind "meal walk water feeling"
        text value
        text said_quote
        text label
        text quote_en
    }
    setup_calls {
        int call_id PK
        text state_json
        int version
    }
```

Owners: `app/api/calls.py`, `app/api/dose.py`, `app/api/talk.py`, `app/api/chat.py`, `app/calls/talk.py` write calls and call_turns;
`app/calls/events.py` writes call_events and activity_events; `app/calls/checkins.py` and `talk.py` write `checkin_asked`
(UNIQUE per day and kind, so a restart never asks twice); `app/memory.py` writes `memory_followups` (PRIMARY KEY per remembered item). `call_events.call_id` and `activity_events.call_id` have no declared key.

### Recency memory (`memory_followups`)

One tiny table, `memory_followups` (`item_key` primary key, `asked_at`, `call_id`, `symptom`, `phrase_id`, `when_key`, `answer`), written
only by `app/memory.py`. It holds ids and a meaning (`better|same|unclear|symptom`), never words. The memory itself is **not** stored:
it is read on demand from `alerts` (symptom family notes with `dedup_key` subject `symptom:<ids>`, urgent alerts and their status),
`activity_events` (kind feeling with a symptom label) and `call_turns.intent` (escalate_doctor / esc_hospital / escalate_no). Window 72 h.

```mermaid
flowchart LR
    AL["alerts<br/>(symptom family note,<br/>urgent alert, status)"] --> RC
    AE["activity_events<br/>(feeling + symptom id)"] --> RC
    CT["call_turns<br/>(doctor / hospital / no meaning)"] --> RC
    MF["memory_followups<br/>(asked once)"] --> RC
    RC["recent_context()<br/>last 72 h, fresh / aging"] --> PK["pick_followup()<br/>one item, or why none"]
    PK --> OP["Call opening<br/>after the greeting,<br/>before the first question"]
    OP --> AN["Answer: better / same / unclear"]
    AN -->|better| GL["Glad line, no alert"]
    AN -->|same or worse| SY["Existing symptom flow:<br/>alert (or 'already told')<br/>then doctor / hospital / no"]
    AN -->|unclear or silence| MV["Move on"]
    RC --> CF["call_facts()<br/>this call only"] --> CL["Closing line:<br/>'I have told your caregiver<br/>about your headache.'"]
    RC --> AK["Ask Nadi:<br/>did you tell my son?"]
```

| Remembered | From | For how long | Used for |
|---|---|---|---|
| Symptom the patient reported | `activity_events.label`, `alerts` (family_message) | 72 h (fresh 24 h) | One follow-up question; the closing line; Ask Nadi |
| Whether the caregiver was told, and whether they handled it | `alerts` row and `status` | 72 h | "I told Ravi this morning ..."; the handled variant |
| Doctor / hospital / no choice | `call_turns.intent` of that call | 72 h | Item flag only (not spoken) |
| That a follow-up was asked | `memory_followups` | Until the volume is deleted | Never asking twice |

### Alerts, family questions, orders

```mermaid
erDiagram
    alerts ||--o| orders : "alert_id, logical"
    alerts {
        int id PK
        text type "urgent missed_dose refill_request ..."
        text severity "urgent warning info"
        text title
        text body
        text title_hi
        text quote
        text quote_en
        text dedup_key
        int count
        text status "open handled approved skipped"
    }
    family_questions {
        int id PK
        int patient_id FK
        text text
        text created_at
    }
    orders {
        int id PK
        int medicine_id
        real qty
        text status
        text partner "DEMO"
        int alert_id
    }
```

Owners: `app/alerts/service.py` is the only place alerts are inserted (dedup key = patient, type, subject, IST date, so one card per
day per thing; a repeat raises `count`). `app/alerts/orders.py` writes orders (partner is `DEMO`; no real pharmacy). Family
questions are written by `app/ask/relay.py` and by the caregiver app (`app/api/caregiver_app.py`, which also deletes them).
The schema comment lists the alert types `urgent|missed_meal|missed_dose|refill|refill_request|pattern|profile_flag`; the code also
allows `family_message` (`ALERT_TYPES` in `app/alerts/service.py`).

### Emergency and app state

```mermaid
erDiagram
    emergency_events ||--o{ caregiver_calls : "ladder"
    emergency_events {
        int id PK
        int call_id "logical"
        int alert_id "logical"
        text source "dose_call chat ask demo ..."
        text status "alerting connected acknowledged unreached resolved"
        int round
        text next_followup_at
    }
    caregiver_calls {
        int id PK
        int emergency_id FK
        text contact_name
        text contact_phone
        text state "ringing answered declined no_answer ended"
    }
    app_state {
        text key PK
        text value
    }
```

Owners: `app/emergency/machine.py` (emergency_events), `app/emergency/ladder.py` (caregiver_calls). `app_state` is a key-value table:
`schema_version`, `clock_offset_seconds` (demo time travel, `app/clock.py`), `calls_stopped` (JSON, `app/db/repo.py`),
the demo seed markers (`app/demo_seed.py`), the order mode (`app/alerts/orders.py`), and a missed-dose incident marker
(`app/calls/dose_store.py`). The emergency tables store no patient words; the words ride on the linked alert's quote.

## C. One sentence becoming rows

The patient says a sentence on a dose call. Here is what is written and what is not.

```mermaid
flowchart TD
    A["Audio clip<br/>(memory only)"] --> B["Sarvam STT"]
    B --> C["Transcript string<br/>(in memory, returned once)"]
    C --> D{"Safety + readers"}
    D --> T1["call_turns<br/>patient row: intent, source,<br/>text = NULL"]
    D --> T2["call_turns<br/>Nadi rows: phrase_id + fixed text"]
    D --> E1["call_events<br/>intent + quote"]
    D --> E2["activity_events<br/>meal walk water feeling + said_quote"]
    D --> E3["alerts<br/>if a rule fires, with quote"]
    D --> E4["dose_slots / dose_events<br/>taken, not yet"]
    C -.->|"only NADI_DEBUG_TRACE=1"| X["debug_trace.log<br/>(dev file)"]
    C -.->|"unknown question"| F["family_questions<br/>Presidio-checked quote"]
    C -.->|"unclear reply, key set"| L["Presidio scrub, then LLM<br/>(not stored)"]
```

What is **not** stored, and what is:

- **Audio is never written** to disk or the database (`del audio` in `app/api/dose.py`; `app/api/*voice` routes read it into memory).
- **`call_turns.text` is NULL for a spoken patient reply.** For a tap it holds the option label; for Nadi's rows it holds the fixed line.
  The code comments (T-03-10) say the transcript is never stored.
- **However, the patient's words are stored as a quote** in `call_events.quote` (one row per recognised intent, including "other"),
  in `activity_events.said_quote` (for meal, walk, water, feeling), and in `alerts.quote` when an alert is raised (symptom,
  urgent word, skipped meal, refill request), plus the emergency alert's quote. The caregiver app shows these as "what she said". This
  differs from the older wording in `docs/VOICE_FLOWS.md` ("patient words are never stored in the database") and from the docstring
  of `app/calls/safety.py`; the statement is only true of `call_turns.text`.
- **The quote is not scrubbed in `app/calls/events.py`.** The family-question path (`app/ask/relay.py`) and the symptom alert
  (`talk._quote`) run Presidio and replace the quote with a fixed "private" line if an ID or phone number is found. I did not find
  that check on `call_events.quote` or `activity_events.said_quote`.
- **PII scrub before an external LLM:** `ScrubbedLLM` (`app/privacy.py`) wraps the only LLM the app holds. Presidio (no spaCy model)
  detects `IN_AADHAAR` (checksum), `IN_PAN`, a custom `IN_ABHA` and a custom `IN_MOBILE`; the names and phones of the patient and
  caregiver are also redacted; if digits remain, the call is refused. Presidio does not run on STT audio, TTS text or the
  prescription image.
- **Prescription photo:** saved as `runtime/uploads/<id>.jpg` only while extracting or confirming. It is deleted when the
  prescription is confirmed (`store.delete_photo`, after the status change commits; called from `app/api/rx.py`), when it is
  abandoned, and by a sweep: confirming prescriptions untouched for 24 hours and failed ones after 30 minutes are abandoned with their
  photo, and files no open prescription references are removed. `prescriptions.photo_deleted_at` records the deletion, and the chat
  only claims "deleted" if that stamp exists.
- **`prescriptions.session_json`** (the working copy while the caregiver confirms) stays in the database after confirmation; its
  contents were not audited here.

## D. Retention and privacy

| What | Where | How long | Who can see it |
|---|---|---|---|
| Prescription photo | `runtime/uploads/` | Until confirmed or abandoned; swept after 24 h (confirming) or 30 min (failed) | The app process and whoever has the volume |
| Patient profile, consent flags and timestamp | `patients`, `patient_profile`, `patient_settings`, `patient_contacts` | Until the volume is deleted | Caregiver app; the single patient |
| Medicines and schedule | `prescriptions`, `medicines`, `dose_slots`, `dose_events` | Until the volume is deleted (demo reset clears dose slots only) | Caregiver app, patient page |
| Call log (who said what by meaning) | `calls`, `call_turns` | Until the volume or a demo reset | Caregiver app (call history) |
| Patient's words as quotes | `call_events.quote`, `activity_events.said_quote`, `alerts.quote`, `family_questions.text` | No expiry job found; until the volume is deleted | Caregiver app. Alerts and quotes are shown only where the caregiver-view consent allows; not every quote path checks it, so treat this as unverified |
| Alerts and emergency rows | `alerts`, `emergency_events`, `caregiver_calls` | Until the volume or a demo reset | Caregiver app and simulated caregiver phone |
| Voice audio | Memory only | Gone when the request ends | Nobody after the request; Sarvam receives it when a key is set (its own retention policy was not checked here) |
| TTS cache | `runtime/tts_cache/` | No eviction found | Whoever has the volume |
| Dev trace (transcripts, parser decisions) | `runtime/debug_trace.log` | Only when `NADI_DEBUG_TRACE=1`; never read by the app; no rotation found | A developer with the volume. It holds the patient's words |
| Reference data, committed audio | `data/` in the image | With the image | Public repo (only fictional content) |
| Secrets | Environment only (`SARVAM_API_KEY`) | Process lifetime | Not logged or returned by any endpoint (`app/config.py`) |
| Browser | `cg_lang`, `nadi_phone_sound` | Until cleared | The browser's owner |

The app has one patient and no login in this code base (`patients.id` is fixed to 1). I did not review authentication, so do not
describe the data as access-controlled beyond "whoever can reach the page".

## E. Reset and back up

- **Back up:** stop the app (or copy while idle), then copy `nadi.sqlite3` plus its `-wal` and `-shm` files, or use
  `sqlite3 nadi.sqlite3 ".backup out.db"`. Optionally copy `uploads/` (open prescriptions only) and `tts_cache/` (regenerable).
  Example for the volume: `docker run --rm -v <project>_nadi-data:/v -v "$PWD":/o alpine tar czf /o/nadi-data.tgz -C /v .`
  (the volume name is prefixed by the Compose project name; check `docker volume ls`). These commands were not run for this document.
- **Full reset:** `docker compose down -v` removes the `nadi-data` volume (database, uploads, TTS cache, trace). The next start creates
  a new schema and, with no Sarvam key and `NADI_SEED_DEMO` not `0`, reseeds the demo caregiver data once.
- **Demo reset (button, `POST /api/demo/reset`):** puts the clock back to real time and deletes `call_turns`, `calls`, `alerts`,
  `caregiver_calls`, `emergency_events`, all `dose_slots`, the missed-dose incident marker and the "calls stopped" flag. It keeps the
  profile and saved medicines. By the code read, it does **not** clear `call_events`, `activity_events`, `family_questions`, `orders`
  or `checkin_asked`.
- **Reset the clock only:** `POST /api/demo/reset-clock` (it only moves the clock).
