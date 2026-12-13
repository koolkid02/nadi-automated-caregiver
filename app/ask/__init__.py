"""Ask Nadi: a deterministic question router and fixed answers (see docs/ASK_NADI.md).

For another caller (for example the dose-call turn), the one entry point is `ask`:

    from app.ask import ask
    reply = ask(conn, patient, text, now=now, ref=ref)   # does not commit
    if reply is not None:
        say(reply.text)            # fixed text in the patient's language
        conn.commit()              # the caller owns the transaction (a relayed question writes a family card)
        for event_type, data in reply.events: bus.publish(event_type, data)
    # None: urgent words (run the safety path: the fixed 108 line and the warning alert), a bare greeting, or a plan
    # question with no saved plan. `route(text, ref).intent == "urgent"` tells the urgent case apart.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from app.ask.answers import Reply, answer
from app.ask.router import Route, route
from app.refdata.loader import ReferenceData
from app.rx.store import active_medicines

__all__ = ["ask", "route", "answer", "Reply", "Route"]


def ask(
    conn: sqlite3.Connection,
    patient: dict[str, Any],
    text: str,
    *,
    now: datetime,
    ref: ReferenceData,
    due: Any = None,
    data_dir: Path | str | None = None,
    unclear: int = 0,
) -> Reply | None:
    routed = route(text, ref, data_dir)
    return answer(conn, patient, text, routed, rows=active_medicines(conn, 1), now=now, ref=ref, due=due, data_dir=data_dir, unclear=unclear)
