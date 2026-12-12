"""The emergency redirect (SIMULATED telephony): when the patient says an EMERGENCY word, Nadi stays with her, alerts the
caregiver at once and rings the caregiver's simulated phone; no real call is placed and no real audio is bridged.

Modules: phrases (the fixed lines, data/emergency_phrases_*.json), model (constants, rows, contacts), ladder (ring the
contacts one by one), machine (start, answer, decline, hangup, acknowledge), followups (the tick: ring timeouts, the 5 minute
check-back calls). Every function takes an open connection, never commits, and returns the events to publish after the commit.
"""

from app.emergency.machine import (  # noqa: F401
    acknowledge,
    answer,
    call_turn,
    decline,
    hangup,
    start,
    warning_line,
)
from app.emergency.followups import run_tick  # noqa: F401
from app.emergency.model import EMERGENCY_KIND  # noqa: F401
