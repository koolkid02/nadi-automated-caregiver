"""The app clock.

This is the ONLY module allowed to read the wall clock. Everything else asks
`Clock.now()`, so time travel (a persisted offset) and restart safety come from
one place.

The offset (app time minus real time) is stored in app_state under
`clock_offset_seconds` when the clock has a database, so a container restart keeps
the demo where it was. Times are aware UTC; display in Asia/Kolkata via IST.
"""

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

OFFSET_KEY = "clock_offset_seconds"
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


class Clock:
    def __init__(self, offset_seconds: float = 0.0, db_path: Path | str | None = None) -> None:
        self.db_path = str(db_path) if db_path is not None else None
        self.offset_seconds = offset_seconds
        if self.db_path is not None:
            stored = self._load()
            if stored is not None:
                self.offset_seconds = stored

    def now(self) -> datetime:
        return datetime.now(timezone.utc) + timedelta(seconds=self.offset_seconds)

    def now_iso(self) -> str:
        return self.now().isoformat()

    def jump_to(self, target_utc: datetime) -> None:
        """Make now() equal target_utc (from this moment on) and persist the offset."""
        real_now = datetime.now(timezone.utc)
        self._set((target_utc - real_now).total_seconds())

    def reset(self) -> None:
        self._set(0.0)

    # -- persistence -------------------------------------------------------

    def _set(self, offset_seconds: float) -> None:
        self.offset_seconds = offset_seconds
        if self.db_path is None:
            return
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        try:
            conn.execute(
                "INSERT INTO app_state (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (OFFSET_KEY, repr(float(offset_seconds))),
            )
            conn.commit()
        finally:
            conn.close()

    def _load(self) -> float | None:
        try:
            conn = sqlite3.connect(self.db_path, timeout=5.0)
        except sqlite3.Error:
            return None
        try:
            row = conn.execute("SELECT value FROM app_state WHERE key = ?", (OFFSET_KEY,)).fetchone()
        except sqlite3.OperationalError:
            return None  # table not created yet
        finally:
            conn.close()
        if row is None:
            return None
        try:
            return float(row[0])
        except ValueError:
            return None


def format_ist(dt: datetime) -> str:
    """'Fri 13:29 IST' for any aware datetime."""
    local = dt.astimezone(IST)
    return f"{_WEEKDAYS[local.weekday()]} {local:%H:%M} IST"


def format_offset(seconds: float) -> str:
    """'+3h 12m' for a shifted clock, '' when the clock is not shifted."""
    if seconds == 0:
        return ""
    sign = "+" if seconds > 0 else "-"
    minutes = round(abs(seconds) / 60)
    if minutes == 0:
        return f"{sign}<1m"
    days, rest = divmod(minutes, 24 * 60)
    hours, mins = divmod(rest, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if mins or not parts:
        parts.append(f"{mins}m")
    return sign + " ".join(parts)
