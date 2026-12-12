"""SQLite persistence for prescriptions and medicines (RX-05, T-02-10).

One prescription is one versioned `Session` document. `save_session` writes it only when the
caller's `expected_version` still matches, under BEGIN IMMEDIATE, so a double submit or a lost
race returns False and never overwrites newer state. `finalise` turns a confirmed session's
rows into `medicines` rows in one transaction; the caller deletes the photo copy only after it
returns (commit first, unlink second).

Every id is checked against RX_ID_RE before any SQL or file path uses it. Nothing here reads a
clock: `now_iso` is always passed in.
"""

import json
import logging
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from app.config import Settings
from app.rx.model import Session
from app.samples import HAND_WRITTEN_LABEL, RECORDED_LABEL
from app.schedule.engine import MedSpec

RX_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_OPEN_STATUSES = ("extracting", "confirming", "failed")


class RxStoreError(Exception):
    """A prescription is missing or in the wrong state for the operation."""


def check_id(rx_id: str) -> str:
    """The id unchanged if it is 32 lowercase hex characters, else ValueError. Called before any SQL or path."""
    if not isinstance(rx_id, str) or RX_ID_RE.fullmatch(rx_id) is None:
        raise ValueError("invalid prescription id")
    return rx_id


def _begin(conn: sqlite3.Connection) -> None:
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")


def create_prescription(
    conn: sqlite3.Connection,
    *,
    rx_id: str,
    patient_id: int,
    source: str,
    sample_id: str | None,
    provenance_kind: str,
    session: Session | None,
    photo_name: str | None,
    now_iso: str,
) -> None:
    """Insert a prescription: 'confirming' with its session, or 'extracting' while a photo is read."""
    check_id(rx_id)
    status = "confirming" if session is not None else "extracting"
    payload = session.model_copy(update={"version": 0}).model_dump_json() if session is not None else None
    conn.execute(
        "INSERT INTO prescriptions (id, patient_id, source, sample_id, provenance_kind, status, session_json, "
        "version, photo_name, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)",
        (rx_id, patient_id, source, sample_id, provenance_kind, status, payload, photo_name, now_iso, now_iso),
    )
    conn.commit()


def create_extracting(
    conn: sqlite3.Connection, *, rx_id: str, patient_id: int, photo_name: str, now_iso: str
) -> None:
    """Insert an uploaded photo's prescription: status 'extracting', no session yet, provenance 'live'."""
    create_prescription(
        conn,
        rx_id=rx_id,
        patient_id=patient_id,
        source="upload",
        sample_id=None,
        provenance_kind="live",
        session=None,
        photo_name=photo_name,
        now_iso=now_iso,
    )


def set_extraction_result(conn: sqlite3.Connection, rx_id: str, session: Session, now_iso: str) -> bool:
    """Save the first session of a read photo and move it to 'confirming'. False if it is no longer extracting.

    A prescription the caregiver abandoned (or that a restart marked failed) while Document AI worked is left
    exactly as it is.
    """
    check_id(rx_id)
    payload = session.model_copy(update={"version": 0}).model_dump_json()
    _begin(conn)
    try:
        cursor = conn.execute(
            "UPDATE prescriptions SET session_json = ?, version = 0, status = 'confirming', extraction_error = NULL, "
            "updated_at = ? WHERE id = ? AND status = 'extracting'",
            (payload, now_iso, rx_id),
        )
        conn.commit()
        return cursor.rowcount == 1
    except Exception:
        conn.rollback()
        raise


def set_extraction_failed(conn: sqlite3.Connection, rx_id: str, code: str, now_iso: str) -> bool:
    """Mark an extracting prescription failed with a short code (never provider text). False if it moved on."""
    check_id(rx_id)
    cursor = conn.execute(
        "UPDATE prescriptions SET status = 'failed', extraction_error = ?, updated_at = ? "
        "WHERE id = ? AND status = 'extracting'",
        (code, now_iso, rx_id),
    )
    conn.commit()
    return cursor.rowcount == 1


def set_typed_session(conn: sqlite3.Connection, rx_id: str, session: Session, now_iso: str) -> bool:
    """Move a failed reading to 'confirming' with a session the caregiver will fill in by typing (D-09).

    The photo copy stays until confirm or Start over deletes it. False if the prescription is not 'failed' (so a
    double tap, or a prescription that moved on, changes nothing).
    """
    check_id(rx_id)
    payload = session.model_copy(update={"version": 0}).model_dump_json()
    _begin(conn)
    try:
        cursor = conn.execute(
            "UPDATE prescriptions SET session_json = ?, version = 0, status = 'confirming', extraction_error = NULL, "
            "updated_at = ? WHERE id = ? AND status = 'failed'",
            (payload, now_iso, rx_id),
        )
        conn.commit()
        return cursor.rowcount == 1
    except Exception:
        conn.rollback()
        raise


def load_session(conn: sqlite3.Connection, rx_id: str) -> Session | None:
    """The saved session (version taken from the column), or None when there is no such session yet."""
    check_id(rx_id)
    row = conn.execute("SELECT session_json, version FROM prescriptions WHERE id = ?", (rx_id,)).fetchone()
    if row is None or row["session_json"] is None:
        return None
    return Session.model_validate_json(row["session_json"]).model_copy(update={"version": row["version"]})


def save_session(
    conn: sqlite3.Connection,
    rx_id: str,
    session: Session,
    expected_version: int,
    now_iso: str,
    *,
    status: str | None = None,
) -> bool:
    """Save the session if the stored version is still `expected_version`; False on a lost race.

    Only an open prescription (extracting, confirming, failed) can be saved. `status`, when given,
    moves it (for example extracting to confirming) in the same write.
    """
    check_id(rx_id)
    new_version = expected_version + 1
    payload = session.model_copy(update={"version": new_version}).model_dump_json()
    _begin(conn)
    try:
        cursor = conn.execute(
            "UPDATE prescriptions SET session_json = ?, version = ?, updated_at = ?, status = COALESCE(?, status) "
            "WHERE id = ? AND version = ? AND status IN ('extracting', 'confirming', 'failed')",
            (payload, new_version, now_iso, status, rx_id, expected_version),
        )
        saved = cursor.rowcount == 1
        conn.commit()
        return saved
    except Exception:
        conn.rollback()
        raise


def _flag_profile(conn: sqlite3.Connection, now_iso: str) -> None:
    """Check the new schedule against the saved allergies and conditions (caregiver alerts, same transaction).

    A failure here must never stop a schedule from being saved, so it is logged and skipped.
    """
    try:
        from app import profile_flags

        profile_flags.medicine_flag_events(conn, now_iso)
    except Exception:  # noqa: BLE001
        logging.getLogger("nadi").exception("profile flags failed")


def finalise(conn: sqlite3.Connection, rx_id: str, rows: list[dict[str, Any]], now_iso: str) -> None:
    """Make this prescription the active schedule in one transaction.

    Earlier confirmed prescriptions become superseded and their medicines inactive; the rows
    are inserted with this prescription's provenance_kind; the prescription becomes confirmed.
    Raises RxStoreError when it is missing or no longer 'confirming' (a double submit). The
    caller deletes the photo copy only after this returns.
    """
    check_id(rx_id)
    _begin(conn)
    try:
        rx = conn.execute("SELECT patient_id, provenance_kind, status FROM prescriptions WHERE id = ?", (rx_id,)).fetchone()
        if rx is None:
            raise RxStoreError("no such prescription")
        if rx["status"] != "confirming":
            raise RxStoreError(f"prescription is {rx['status']}, not confirming")
        conn.execute(
            "UPDATE medicines SET active = 0 WHERE prescription_id IN "
            "(SELECT id FROM prescriptions WHERE patient_id = ? AND status = 'confirmed' AND id != ?)",
            (rx["patient_id"], rx_id),
        )
        conn.execute(
            "UPDATE prescriptions SET status = 'superseded', updated_at = ? "
            "WHERE patient_id = ? AND status = 'confirmed' AND id != ?",
            (now_iso, rx["patient_id"], rx_id),
        )
        for row in rows:
            conn.execute(
                "INSERT INTO medicines (prescription_id, patient_id, position, brand, matched_brand, generic_ingredients, "
                "strength, form, dose_count, pattern_code, slots_json, food, is_sos, unsupported_reason, duration_days, "
                "ongoing, start_date, end_date, origin, provenance_kind, original_json, active, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
                (
                    rx_id,
                    rx["patient_id"],
                    row["position"],
                    row["brand"],
                    row["matched_brand"],
                    row["generic_ingredients"],
                    row["strength"],
                    row["form"],
                    row["dose_count"],
                    row["pattern_code"],
                    row["slots_json"],
                    row["food"],
                    row["is_sos"],
                    row["unsupported_reason"],
                    row["duration_days"],
                    row["ongoing"],
                    row["start_date"],
                    row["end_date"],
                    row["origin"],
                    rx["provenance_kind"],
                    row["original_json"],
                    now_iso,
                ),
            )
        conn.execute(
            "UPDATE prescriptions SET status = 'confirmed', confirmed_at = ?, updated_at = ?, version = version + 1 "
            "WHERE id = ?",
            (now_iso, now_iso, rx_id),
        )
        _flag_profile(conn, now_iso)
        conn.commit()
    except Exception:
        conn.rollback()
        raise


# -- photo copy lifecycle ------------------------------------------------------------------

_STALE_AFTER = timedelta(hours=24)  # a confirmation nobody has touched for a day
_FAILED_STALE_AFTER = timedelta(minutes=30)  # a reading that failed: its photo is no longer needed once nobody acts
_ORPHAN_NAME = re.compile(r"^[0-9a-f]{32}\.jpg$")
_log = logging.getLogger("nadi.rx.store")


def _uploads_dir(settings: Settings) -> Path:
    return settings.nadi_runtime_dir / "uploads"


def photo_path(settings: Settings, rx_id: str) -> Path:
    """runtime/uploads/{rx_id}.jpg for a valid id; ValueError for anything else.

    The only way a file name is ever built: from an id that passed RX_ID_RE, never from request text.
    """
    return _uploads_dir(settings) / f"{check_id(rx_id)}.jpg"


def delete_photo(conn: sqlite3.Connection, settings: Settings, rx_id: str, now_iso: str) -> bool:
    """Delete the photo copy and stamp photo_deleted_at. True if a file was removed, False if it was already gone.

    Call this only after the status change that makes the copy unnecessary has committed. The path is
    always under runtime/uploads, so data/samples can never be reached from here.
    """
    path = photo_path(settings, rx_id)  # validates the id before any SQL or file access
    removed = False
    try:
        path.unlink()
        removed = True
    except FileNotFoundError:
        pass
    conn.execute(
        "UPDATE prescriptions SET photo_deleted_at = ? WHERE id = ? AND photo_deleted_at IS NULL",
        (now_iso, rx_id),
    )
    conn.commit()
    return removed


def _parse(moment: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(moment)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo is not None else None


def janitor(conn: sqlite3.Connection, settings: Settings, now: datetime) -> dict[str, int]:
    """Startup clean-up. `now` is passed in (the API passes clock.now()). Logs counts only.

    1. extracting rows died with the process: failed, "interrupted by a restart" (their photo stays for a retry).
    2. then `sweep`: stale prescriptions are abandoned with their photo, and orphan files are deleted.
    Never reads or writes data/samples. Returns {"failed", "abandoned", "orphans"}.

    Step 1 is for a process that has just started. A running process must call `sweep` only: an extracting row there
    is a reading in progress, not a casualty.
    """
    failed = conn.execute(
        "UPDATE prescriptions SET status = 'failed', extraction_error = 'interrupted by a restart', updated_at = ? "
        "WHERE status = 'extracting'",
        (now.isoformat(),),
    ).rowcount
    conn.commit()
    counts = sweep(conn, settings, now)
    _log.info("rx janitor: failed=%d abandoned=%d orphan photos=%d", failed, counts["abandoned"], counts["orphans"])
    return {"failed": failed, **counts}


def sweep(conn: sqlite3.Connection, settings: Settings, now: datetime) -> dict[str, int]:
    """Delete the photo copies nobody needs any more; safe to run while the app is serving (RX-05, WR-04).

    1. confirming prescriptions not touched for 24 hours, and failed ones not touched for 30 minutes: abandoned,
       photo deleted.
    2. files in runtime/uploads that no open prescription references: deleted.
    Never touches an extracting row, a fresh one, or data/samples. Returns {"abandoned", "orphans"}.
    """
    now_iso = now.isoformat()
    limits = {"confirming": _STALE_AFTER, "failed": _FAILED_STALE_AFTER}
    stale_rows = [
        r["id"]
        for r in conn.execute("SELECT id, status, updated_at FROM prescriptions WHERE status IN ('confirming', 'failed')")
        if (moment := _parse(r["updated_at"])) is not None and now - moment > limits[r["status"]]
    ]
    for rx_id in stale_rows:
        conn.execute(
            "UPDATE prescriptions SET status = 'abandoned', updated_at = ? WHERE id = ? AND status IN ('confirming', 'failed')",
            (now_iso, rx_id),
        )
        conn.commit()
        delete_photo(conn, settings, rx_id, now_iso)

    wanted = {
        f"{r['id']}.jpg"
        for r in conn.execute(
            "SELECT id FROM prescriptions WHERE status IN ('extracting', 'confirming', 'failed') AND photo_deleted_at IS NULL"
        )
    }
    orphans = 0
    uploads = _uploads_dir(settings)
    if uploads.is_dir():
        for entry in uploads.iterdir():
            if entry.is_file() and not entry.is_symlink() and _ORPHAN_NAME.fullmatch(entry.name) and entry.name not in wanted:
                entry.unlink()
                orphans += 1
    return {"abandoned": len(stale_rows), "orphans": orphans}


def active_prescription(conn: sqlite3.Connection, patient_id: int) -> dict[str, Any] | None:
    """The newest prescription still open (extracting, confirming or failed) for this patient, else None."""
    row = conn.execute(
        "SELECT * FROM prescriptions WHERE patient_id = ? AND status IN ('extracting', 'confirming', 'failed') "
        "ORDER BY rowid DESC LIMIT 1",  # insertion order, not created_at: the app clock can be moved back (Demo Reset)
        (patient_id,),
    ).fetchone()
    return dict(row) if row is not None else None


# -- the saved schedule (plan 02-07) ----------------------------------------------------------


def active_medicines(conn: sqlite3.Connection, patient_id: int) -> list[dict[str, Any]]:
    """The medicines of the current confirmed schedule, in prescription order (superseded ones are inactive)."""
    rows = conn.execute(
        "SELECT * FROM medicines WHERE patient_id = ? AND active = 1 ORDER BY position, id",
        (patient_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def med_specs(rows: list[dict[str, Any]]) -> list[MedSpec]:
    """Engine specs for the medicines Nadi rings for: an SOS or unsupported row has no spec (SCHED-03, SCHED-05).

    The id is the row's primary key as text, so a ring group's (id, count) items map back to rows.
    """
    specs = []
    for row in rows:
        if row["is_sos"] or row["unsupported_reason"] is not None or not row["start_date"]:
            continue
        slots = tuple((str(meal), float(count)) for meal, count in json.loads(row["slots_json"]))
        if not slots:
            continue
        end = date.fromisoformat(row["end_date"]) if row["end_date"] else None
        food = row["food"] if row["food"] in ("AC", "PC") else None
        specs.append(MedSpec(str(row["id"]), slots, food, date.fromisoformat(row["start_date"]), end))
    return specs


def provenance_label(kind: str | None) -> str | None:
    """The honesty label for where a medicine came from (D-16); a live photo or typed list needs none."""
    if kind == "hand_written":
        return HAND_WRITTEN_LABEL
    if kind == "recorded":
        return RECORDED_LABEL
    return None
