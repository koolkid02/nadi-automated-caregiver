"""Dev-only turn trace (NADI_DEBUG_TRACE=1): the raw transcript, what the parser made of it and why it was refused.

Off by default. When on, one line per setup or call turn goes to the terminal log and is appended to
<runtime dir>/debug_trace.log. It holds the patient's words, so it is a local developer file only: it is never read by
the app, never stored in the database, and the runtime directory is gitignored.
"""

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger("nadi")
ENV = "NADI_DEBUG_TRACE"
FILE_NAME = "debug_trace.log"


def enabled() -> bool:
    return os.environ.get(ENV) == "1"


def trace(kind: str, runtime_dir: Path | str | None = None, **fields: Any) -> None:
    """Log one turn. Never raises: a trace problem must not break a call."""
    if not enabled():
        return
    try:
        record = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "kind": kind, **fields}
        line = json.dumps(record, ensure_ascii=False, default=str)
        log.info("trace %s", line)
        base = Path(runtime_dir if runtime_dir is not None else os.environ.get("NADI_RUNTIME_DIR", "data/runtime"))
        base.mkdir(parents=True, exist_ok=True)
        with open(base / FILE_NAME, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except Exception:  # noqa: BLE001
        log.warning("debug trace failed")
