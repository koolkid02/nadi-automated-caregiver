"""SQLite connection helpers. One connection per request/job; WAL + busy timeout."""

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1

_SCHEMA_FILE = Path(__file__).with_name("schema.sql")


def connect(db_path: Path | str) -> sqlite3.Connection:
    # Per-request connection; FastAPI may open it in one worker thread and use it in another.
    conn = sqlite3.connect(str(db_path), timeout=5.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _dedupe_call_turns(conn: sqlite3.Connection) -> None:
    """Make the (call_id, seq) unique index safe on a database written before it existed.

    An older build could store a duplicate turn when a reply was submitted twice. Keep the
    first row of each pair so creating the index never aborts startup.
    """
    has_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'call_turns'"
    ).fetchone()
    if has_table:
        conn.execute(
            "DELETE FROM call_turns WHERE id NOT IN (SELECT MIN(id) FROM call_turns GROUP BY call_id, seq)"
        )


_ALERT_COLUMNS = (
    ("type", "TEXT NOT NULL DEFAULT 'urgent'"),
    ("severity", "TEXT NOT NULL DEFAULT 'warning'"),
    ("title", "TEXT NOT NULL DEFAULT ''"),
    ("body", "TEXT NOT NULL DEFAULT ''"),
    ("quote", "TEXT"),
    ("quote_lang", "TEXT"),
    ("quote_en", "TEXT"),
    ("dedup_key", "TEXT"),
    ("count", "INTEGER NOT NULL DEFAULT 1"),
    ("status", "TEXT NOT NULL DEFAULT 'open'"),
)
_MEDICINE_COLUMNS = (
    ("stock_left", "REAL"),
    ("daily_qty", "REAL"),
    ("source_rx_id", "TEXT"),
    ("confirmed_by_voice", "INTEGER NOT NULL DEFAULT 0"),
)
# old alerts.kind -> (new type, title)
_KIND_TO_TYPE = {
    "missed_doses": ("missed_dose", "Missed doses"),
    "warning": ("urgent", "Warning sign"),
    "stop_calls": ("urgent", "Calls stopped"),
    "setup_refused": ("urgent", "Setup call declined"),
}


def _columns(conn: sqlite3.Connection, table: str) -> set[str] | None:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {r["name"] for r in rows} if rows else None


def _migrate(conn: sqlite3.Connection) -> None:
    """Upgrade an existing volume in place (no data loss). Runs before schema.sql so its new indexes find their columns."""
    cols = _columns(conn, "medicines")
    if cols is not None:
        for name, decl in _MEDICINE_COLUMNS:
            if name not in cols:
                conn.execute(f"ALTER TABLE medicines ADD COLUMN {name} {decl}")
    cols = _columns(conn, "prescriptions")
    if cols is not None and "doctor" not in cols:
        conn.execute("ALTER TABLE prescriptions ADD COLUMN doctor TEXT")
    cols = _columns(conn, "activity_events")
    if cols is not None and "label" not in cols:
        conn.execute("ALTER TABLE activity_events ADD COLUMN label TEXT")
    if cols is not None and "quote_en" not in cols:
        conn.execute("ALTER TABLE activity_events ADD COLUMN quote_en TEXT")
    cols = _columns(conn, "patient_profile")
    if cols is not None and "quiet_enabled" not in cols:
        conn.execute("ALTER TABLE patient_profile ADD COLUMN quiet_enabled INTEGER NOT NULL DEFAULT 0")  # older saves: off
    # emergency_events / caregiver_calls are new tables: schema.sql (CREATE IF NOT EXISTS) creates them on an old volume, no ALTER.
    cols = _columns(conn, "orders")
    if cols is not None and "alert_id" not in cols:
        conn.execute("ALTER TABLE orders ADD COLUMN alert_id INTEGER")
    cols = _columns(conn, "alerts")
    if cols is not None:
        for name in ("title_hi", "body_hi"):
            if name not in cols:
                conn.execute(f"ALTER TABLE alerts ADD COLUMN {name} TEXT")
    if cols is not None and "type" not in cols:
        for name, decl in _ALERT_COLUMNS:
            if name not in cols:
                conn.execute(f"ALTER TABLE alerts ADD COLUMN {name} {decl}")
        for row in conn.execute("SELECT id, kind, message, acknowledged_at FROM alerts").fetchall():
            typ, title = _KIND_TO_TYPE.get(row["kind"], ("urgent", "Alert"))
            conn.execute(
                "UPDATE alerts SET type = ?, severity = 'warning', title = ?, body = ?, status = ?, count = 1 WHERE id = ?",
                (typ, title, row["message"], "handled" if row["acknowledged_at"] else "open", row["id"]),
            )


def init_db(db_path: Path | str) -> None:
    """Create the parent dir and apply schema.sql idempotently."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        _dedupe_call_turns(conn)
        _migrate(conn)
        conn.executescript(_SCHEMA_FILE.read_text(encoding="utf-8"))
        conn.execute(
            "INSERT OR IGNORE INTO app_state (key, value) VALUES ('schema_version', ?)",
            (str(SCHEMA_VERSION),),
        )
        conn.commit()
    finally:
        conn.close()
