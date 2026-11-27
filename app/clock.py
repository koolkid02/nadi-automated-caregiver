"""The app clock.

This is the ONLY module allowed to read the wall clock. Everything else asks
`Clock.now()`, so time travel (a persisted offset) and restart safety come from
one place. Plan 01-04 adds offset persistence, jump and reset.

Times are aware UTC; display in Asia/Kolkata via IST.
"""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


class Clock:
    def __init__(self, offset_seconds: float = 0.0) -> None:
        self.offset_seconds = offset_seconds

    def now(self) -> datetime:
        return datetime.now(timezone.utc) + timedelta(seconds=self.offset_seconds)

    def now_iso(self) -> str:
        return self.now().isoformat()
