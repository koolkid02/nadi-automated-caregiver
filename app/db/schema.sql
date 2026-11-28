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

-- Phone calls (plan 01-04). One row per call; Phase 3 adds dose groups and re-calls.
-- UNIQUE(patient_id, kind, slot_at) is what makes "one call per slot" hold no matter
-- how many ticks run inside the same slot.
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
