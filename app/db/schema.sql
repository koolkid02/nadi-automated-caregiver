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
