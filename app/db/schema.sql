CREATE TABLE IF NOT EXISTS app_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- One patient per install (id is always 1). The API restricts language to en/hi;
-- the wider CHECK avoids a table rebuild when Tamil/Kannada land.
CREATE TABLE IF NOT EXISTS patients (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    name TEXT NOT NULL,
    phone TEXT NOT NULL,
    language TEXT NOT NULL CHECK (language IN ('en', 'hi', 'ta', 'kn')),
    caregiver_name TEXT NOT NULL,
    caregiver_phone TEXT NOT NULL,
    breakfast TEXT NOT NULL DEFAULT '08:00',
    lunch TEXT NOT NULL DEFAULT '13:30',
    dinner TEXT NOT NULL DEFAULT '20:30',
    bedtime TEXT NOT NULL DEFAULT '22:00',
    consent_calls INTEGER NOT NULL DEFAULT 0 CHECK (consent_calls IN (0, 1)),
    consent_caregiver_view INTEGER NOT NULL DEFAULT 0 CHECK (consent_caregiver_view IN (0, 1)),
    consent_recorded_at TEXT,
    consent_text_version TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Phone calls (plan 01-04). One row per call. UNIQUE(patient_id, kind, slot_at) is what makes "one call per
-- slot" hold for the test call, no matter how many ticks run inside the same slot. Phase 3 dose calls use
-- group_id (the dose_slots row) and attempt_no (1 first call, 2 re-call) instead and always store slot_at NULL
-- (NULLs are distinct in a unique index), so two ring groups at the same instant never collide.
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    direction TEXT NOT NULL DEFAULT 'outbound',
    kind TEXT NOT NULL,
    slot_label TEXT,
    slot_at TEXT,
    group_id INTEGER,
    attempt_no INTEGER,
    language TEXT NOT NULL,
    transport TEXT NOT NULL DEFAULT 'browser',
    state TEXT NOT NULL CHECK (state IN ('ringing', 'active', 'ended')),
    outcome TEXT,
    created_at TEXT NOT NULL,
    answered_at TEXT,
    ended_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_calls_slot ON calls (patient_id, kind, slot_at);
CREATE INDEX IF NOT EXISTS ix_calls_state_created ON calls (state, created_at);
-- One dose call per (ring group, attempt): the guard against a repeated tick, time travel or a restart (INFRA-04).
CREATE UNIQUE INDEX IF NOT EXISTS ux_calls_dose ON calls (group_id, attempt_no) WHERE kind = 'dose';

CREATE TABLE IF NOT EXISTS call_turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id INTEGER NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    speaker TEXT NOT NULL CHECK (speaker IN ('nadi', 'patient')),
    phrase_id TEXT,
    intent TEXT,
    intent_source TEXT,
    text TEXT,
    created_at TEXT NOT NULL
);
-- A call has at most one turn per position; backstop for the reply endpoints (review WR-02).
CREATE UNIQUE INDEX IF NOT EXISTS ux_turn_seq ON call_turns (call_id, seq);

-- Prescriptions and medicines (plan 02-04). One prescription is one versioned confirmation
-- session (session_json). provenance_kind says where the content came from ("recorded" Document
-- AI output, a "hand_written" fixture, or a "live" photo or typed list) so every later surface
-- can label hand-written demo data honestly (D-16). The photo copy lives under data/runtime/uploads
-- only until the schedule is confirmed; photo_deleted_at records that it is gone (RX-05).
CREATE TABLE IF NOT EXISTS prescriptions (
    id TEXT PRIMARY KEY,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    source TEXT NOT NULL CHECK (source IN ('sample', 'upload', 'typed')),
    sample_id TEXT,
    provenance_kind TEXT NOT NULL CHECK (provenance_kind IN ('recorded', 'hand_written', 'live')),
    status TEXT NOT NULL CHECK (status IN ('extracting', 'confirming', 'failed', 'confirmed', 'abandoned', 'superseded')),
    session_json TEXT,
    version INTEGER NOT NULL DEFAULT 0,
    photo_name TEXT,
    photo_deleted_at TEXT,
    extraction_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    confirmed_at TEXT,
    doctor TEXT
);

-- Questions the family wants to ask the doctor; they show on the visit summary.
CREATE TABLE IF NOT EXISTS family_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- One row per confirmed medicine. slots_json is [[meal, count], ...] (empty for SOS and unsupported:
-- Nadi never rings for those). original_json keeps the extracted field values (no PII) for Phase 4
-- EVAL-01; the raw provider response is never stored.
CREATE TABLE IF NOT EXISTS medicines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prescription_id TEXT NOT NULL REFERENCES prescriptions(id) ON DELETE CASCADE,
    patient_id INTEGER NOT NULL,
    position INTEGER NOT NULL,
    brand TEXT NOT NULL,
    matched_brand TEXT,
    generic_ingredients TEXT,
    strength TEXT,
    form TEXT,
    dose_count REAL,
    pattern_code TEXT,
    slots_json TEXT NOT NULL,
    food TEXT CHECK (food IN ('AC', 'PC') OR food IS NULL),
    is_sos INTEGER NOT NULL DEFAULT 0,
    unsupported_reason TEXT,
    duration_days INTEGER,
    ongoing INTEGER NOT NULL DEFAULT 0,
    start_date TEXT,
    end_date TEXT,
    origin TEXT NOT NULL CHECK (origin IN ('extracted', 'caregiver')),
    provenance_kind TEXT NOT NULL CHECK (provenance_kind IN ('recorded', 'hand_written', 'live')),
    original_json TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    stock_left REAL,
    daily_qty REAL,
    source_rx_id TEXT,
    confirmed_by_voice INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_medicines_active ON medicines (patient_id, active);

-- Setup calls (plan 02.1-01). One row links a calls row to the prescription it sets up, with the call's state as one
-- versioned document (app.calls.setup.SetupState), like prescriptions.session_json. A new table needs no migration
-- on an existing volume. outcome is agreed, refused or not_now once the call ends.
CREATE TABLE IF NOT EXISTS setup_calls (
    call_id INTEGER PRIMARY KEY REFERENCES calls(id) ON DELETE CASCADE,
    prescription_id TEXT NOT NULL REFERENCES prescriptions(id) ON DELETE CASCADE,
    state_json TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 0,
    outcome TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_setup_calls_prescription ON setup_calls (prescription_id);

-- Caregiver alerts (plan 02.1-03). One row per thing the caregiver must be told. This plan writes only kind
-- setup_refused (the patient said no on the setup call); Phase 3 (DASH-03) adds kinds and uses acknowledged_at.
-- A new table needs no migration on an existing volume.
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT '',            -- legacy kind (warning, stop_calls, missed_doses, setup_refused), kept for old readers
    message TEXT NOT NULL DEFAULT '',         -- legacy copy of body
    created_at TEXT NOT NULL,
    acknowledged_at TEXT,                     -- legacy, stamped whenever status leaves 'open'
    type TEXT NOT NULL DEFAULT 'urgent',      -- urgent|missed_meal|missed_dose|refill|refill_request|pattern|profile_flag
    severity TEXT NOT NULL DEFAULT 'warning', -- urgent|warning|info
    title TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    quote TEXT,
    quote_lang TEXT,
    quote_en TEXT,
    dedup_key TEXT,
    count INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'open',      -- open|handled|approved|skipped
    title_hi TEXT,                            -- Hindi copy of title/body for the alerts the family reads in Hindi (profile_flag)
    body_hi TEXT
);
CREATE INDEX IF NOT EXISTS ix_alerts_patient_created ON alerts (patient_id, created_at);
CREATE INDEX IF NOT EXISTS ix_alerts_dedup ON alerts (patient_id, dedup_key, status);

-- Dose slots (plan 03-01). One row per ring group per day: the adherence record. group_key is "{meal day}|{meal}|{phase}|
-- {ring instant, UTC iso}", so INSERT OR IGNORE on it lets only one tick own a ring group. items_json snapshots what was
-- said at the first ring ([{name, count, form, food, matched_brand}]), so a schedule change mid-call never changes the
-- sentence. Final statuses: taken, missed, no_response, stopped. recall_at is set while status is 'waiting'.
-- A new table needs no migration on an existing volume.
CREATE TABLE IF NOT EXISTS dose_slots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL,
    group_key TEXT NOT NULL UNIQUE,
    day TEXT NOT NULL,
    meal TEXT NOT NULL,
    phase TEXT NOT NULL CHECK (phase IN ('before', 'after', 'at')),
    ring_at TEXT NOT NULL,
    items_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('calling', 'waiting', 'taken', 'missed', 'no_response', 'stopped')),
    recall_at TEXT,
    settled_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_dose_slots_status ON dose_slots (status, recall_at);

-- Phase 5 tables (task 1 creates them; writers arrive in task 2).
CREATE TABLE IF NOT EXISTS dose_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    medicine_id INTEGER,
    scheduled_at TEXT NOT NULL,
    status TEXT NOT NULL,
    call_id INTEGER
);
CREATE INDEX IF NOT EXISTS ix_dose_events_sched ON dose_events (scheduled_at);

CREATE TABLE IF NOT EXISTS activity_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL,
    kind TEXT NOT NULL,            -- meal|walk|water|feeling
    value TEXT,
    said_quote TEXT,
    call_id INTEGER,
    at TEXT NOT NULL,
    label TEXT,                    -- symptom label of a feeling (knee_pain, tired_morning, chest_pain, ...); NULL otherwise
    quote_en TEXT                  -- English translation stored with said_quote
);
CREATE INDEX IF NOT EXISTS ix_activity_events_at ON activity_events (patient_id, at);

CREATE TABLE IF NOT EXISTS call_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL,
    call_id INTEGER,
    intent TEXT,
    quote TEXT,
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_call_events_at ON call_events (patient_id, at);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL,
    medicine_id INTEGER,
    qty REAL,
    mode TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    partner TEXT NOT NULL DEFAULT 'DEMO',
    amount TEXT,
    alert_id INTEGER,
    created_at TEXT NOT NULL
);

-- The caregiver setup profile (the 4-step setup). One row per table for the single patient (id = 1), linked to patients.
-- patients keeps the name, phone, language, meal times and consent; these add the rest. New tables need no migration.
CREATE TABLE IF NOT EXISTS patient_profile (
    patient_id INTEGER PRIMARY KEY CHECK (patient_id = 1) REFERENCES patients(id) ON DELETE CASCADE,
    nickname TEXT NOT NULL DEFAULT '',
    phone_type TEXT NOT NULL DEFAULT 'basic' CHECK (phone_type IN ('basic', 'smartphone')),
    call_windows_json TEXT NOT NULL DEFAULT '[]',
    quiet_from TEXT NOT NULL DEFAULT '22:00',
    quiet_to TEXT NOT NULL DEFAULT '07:00',
    quiet_enabled INTEGER NOT NULL DEFAULT 0,
    allergies_json TEXT NOT NULL DEFAULT '[]',
    conditions_json TEXT NOT NULL DEFAULT '[]',
    diet_json TEXT NOT NULL DEFAULT '[]',
    doctor_name TEXT NOT NULL DEFAULT '',
    doctor_phone TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS patient_contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    name TEXT NOT NULL,
    phone TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_patient_contacts ON patient_contacts (patient_id, position);

CREATE TABLE IF NOT EXISTS patient_settings (
    patient_id INTEGER PRIMARY KEY CHECK (patient_id = 1) REFERENCES patients(id) ON DELETE CASCADE,
    reminders INTEGER NOT NULL DEFAULT 1,
    meals INTEGER NOT NULL DEFAULT 1,
    walk_water INTEGER NOT NULL DEFAULT 1,
    feeling INTEGER NOT NULL DEFAULT 1,
    missed_dose_retry INTEGER NOT NULL DEFAULT 1,
    urgent_words INTEGER NOT NULL DEFAULT 1,
    order_mode TEXT NOT NULL DEFAULT 'ask' CHECK (order_mode IN ('ask', 'budget')),
    budget INTEGER,
    pharmacy TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

-- What Nadi asked on a dose call today (a proactive check-in question), so it is never asked twice, restarts included.
CREATE TABLE IF NOT EXISTS checkin_asked (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day TEXT NOT NULL,             -- IST date
    kind TEXT NOT NULL,            -- feeling|walk|water
    call_id INTEGER NOT NULL,
    asked_at TEXT NOT NULL,
    UNIQUE (day, kind)
);

-- The emergency redirect (app/emergency, SIMULATED telephony). One row per emergency; the patient's words are NOT stored here:
-- the caregiver phone reads them from the urgent alert (alerts.quote), which is where they already live. A new table needs no
-- migration on an existing volume (CREATE IF NOT EXISTS).
CREATE TABLE IF NOT EXISTS emergency_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL DEFAULT 1,
    call_id INTEGER,                          -- the call (or NULL for chat/ask/demo) that triggered it
    alert_id INTEGER,                         -- the urgent alert card (quote lives there)
    source TEXT NOT NULL DEFAULT 'dose_call', -- dose_call|test_call|setup_call|chat|ask|demo
    status TEXT NOT NULL DEFAULT 'alerting' CHECK (status IN ('alerting', 'connected', 'acknowledged', 'unreached', 'resolved')),
    round INTEGER NOT NULL DEFAULT 1,         -- ladder rounds started so far (1 = the first, +1 per follow-up)
    followups_done INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL,
    next_followup_at TEXT,                    -- NULL once acknowledged, resolved or all follow-ups are placed
    connected_at TEXT,
    acknowledged_at TEXT,
    acknowledged_by TEXT,                     -- caregiver|alert
    unreached_at TEXT,
    unreached_noted INTEGER NOT NULL DEFAULT 0,
    resolved_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_emergency_status ON emergency_events (status);

CREATE TABLE IF NOT EXISTS caregiver_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    emergency_id INTEGER NOT NULL REFERENCES emergency_events(id) ON DELETE CASCADE,
    contact_name TEXT NOT NULL,
    contact_phone TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'caregiver' CHECK (role IN ('caregiver', 'contact')),
    position INTEGER NOT NULL DEFAULT 0,      -- index in the setup step 1 contact list
    round INTEGER NOT NULL DEFAULT 1,
    state TEXT NOT NULL DEFAULT 'ringing' CHECK (state IN ('ringing', 'answered', 'declined', 'no_answer', 'ended')),
    created_at TEXT NOT NULL,
    answered_at TEXT,
    ended_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_caregiver_calls_em ON caregiver_calls (emergency_id, state);

-- Recency memory (app/memory.py): one row per health item Nadi has already followed up, so a follow-up is asked at most once.
-- Only ids, never words: the symptom id and the fixed phrase id that was said. The answer is a meaning (better|same|unclear).
CREATE TABLE IF NOT EXISTS memory_followups (
    item_key TEXT PRIMARY KEY,     -- sym:<symptom id>:<IST date> or urgent:<alert id>
    asked_at TEXT NOT NULL,
    call_id INTEGER,
    symptom TEXT,                  -- symptom id (NULL for an urgent item)
    phrase_id TEXT,                -- the fixed phrase said, so a replayed call says the same line
    when_key TEXT,                 -- the relative-time word key (today_morning, yesterday, ...)
    answer TEXT                    -- better | same | unclear | NULL (not answered yet)
);
CREATE INDEX IF NOT EXISTS ix_memory_followups_call ON memory_followups (call_id);
