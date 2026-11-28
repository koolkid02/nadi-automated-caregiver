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


def init_db(db_path: Path | str) -> None:
    """Create the parent dir and apply schema.sql idempotently."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        _dedupe_call_turns(conn)
        conn.executescript(_SCHEMA_FILE.read_text(encoding="utf-8"))
        conn.execute(
            "INSERT OR IGNORE INTO app_state (key, value) VALUES ('schema_version', ?)",
            (str(SCHEMA_VERSION),),
        )
        conn.commit()
    finally:
        conn.close()
