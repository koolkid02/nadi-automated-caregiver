"""Dev-only turn trace (NADI_DEBUG_TRACE=1). WARNING: the file holds what the patient said. Never turn it on in a real
deployment; the runtime directory is gitignored and the file is never read by the app or stored in the database.

Two kinds of line go to <runtime dir>/debug_trace.log (one JSON object per line) and to the terminal log:

  * `trace(kind, ...)`: a small ad-hoc record (setup, raw transcripts).
  * one **turn** record per patient turn of every call type (dose, welcome, inbound, test, emergency check-back) and of
    typed or spoken Ask Nadi / chat. The code that handles the turn adds notes with `note()`, `reading()`, `said()`; the
    bus adds the events and alerts written; `TraceMiddleware` writes the finished record when the request ends.

Failure-proof by construction: nothing here raises, and with the switch off every helper is one contextvar lookup.
The file is rotated at about 2 MB (the old half is kept as debug_trace.log.1).
"""

import json
import logging
import os
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger("nadi")
ENV = "NADI_DEBUG_TRACE"
FILE_NAME = "debug_trace.log"
MAX_BYTES = 2_000_000
TAIL_BYTES = 600_000

_pending: ContextVar[dict[str, Any] | None] = ContextVar("nadi_trace_pending", default=None)


def enabled() -> bool:
    return os.environ.get(ENV) == "1"


def _dir(runtime_dir: Path | str | None) -> Path:
    return Path(runtime_dir if runtime_dir is not None else os.environ.get("NADI_RUNTIME_DIR", "data/runtime"))


def _append(record: dict[str, Any], runtime_dir: Path | str | None) -> None:
    line = json.dumps(record, ensure_ascii=False, default=str)
    log.info("trace %s", line)
    base = _dir(runtime_dir)
    base.mkdir(parents=True, exist_ok=True)
    path = base / FILE_NAME
    try:
        if path.exists() and path.stat().st_size > MAX_BYTES:
            os.replace(path, base / (FILE_NAME + ".1"))
    except OSError:
        pass
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def trace(kind: str, runtime_dir: Path | str | None = None, **fields: Any) -> None:
    """Log one ad-hoc record. Never raises: a trace problem must not break a call."""
    if not enabled():
        return
    try:
        _append({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "kind": kind, **fields}, runtime_dir)
    except Exception:  # noqa: BLE001
        log.warning("debug trace failed")


# -- per-turn records ----------------------------------------------------------------------------------------------


def kind_label(row: Any) -> str:
    """'dose', 'inbound', 'test:welcome' ... from a calls row."""
    try:
        label = row["slot_label"]
        return row["kind"] if not label or label == row["kind"] else f"{row['kind']}:{label}"
    except Exception:  # noqa: BLE001
        return "call"


def begin() -> object | None:
    """Start collecting one request's turn (the middleware does this). None when tracing is off."""
    if not enabled():
        return None
    return _pending.set({"readings": {}, "said": [], "events": []})


def note(**fields: Any) -> None:
    """Add facts to the current turn (call_id, call_kind, step, heard, decision, ...). A no-op outside a traced request."""
    try:
        cur = _pending.get()
        if cur is not None:
            cur.update({k: v for k, v in fields.items() if v is not None})
            cur["turn"] = True
    except Exception:  # noqa: BLE001
        pass


def reading(**fields: Any) -> None:
    """Add what the readers made of the words (dose meaning, symptoms, intents, llm...)."""
    try:
        cur = _pending.get()
        if cur is not None:
            cur["readings"].update(fields)
    except Exception:  # noqa: BLE001
        pass


def said(lines: Any) -> None:
    """The exact lines Nadi said this turn: objects with .phrase_id/.text, or plain strings."""
    try:
        cur = _pending.get()
        if cur is None:
            return
        for line in lines or []:
            pid = getattr(line, "phrase_id", None)
            text = getattr(line, "text", line if isinstance(line, str) else None)
            cur["said"].append({"phrase_id": pid, "text": text})
        cur["turn"] = True
    except Exception:  # noqa: BLE001
        pass


def event(event_type: str, data: Any = None) -> None:
    """An event or alert written this turn (the bus calls this)."""
    try:
        cur = _pending.get()
        if cur is not None:
            cur["events"].append({"type": event_type, **({"id": data.get("id")} if isinstance(data, dict) and "id" in data else {}),
                                  **({"kind": data.get("kind")} if isinstance(data, dict) and data.get("kind") else {})})
    except Exception:  # noqa: BLE001
        pass


def finish(runtime_dir: Path | str | None = None) -> None:
    """Write the collected turn, if the request handled one. Never raises."""
    try:
        cur = _pending.get()
        _pending.set(None)
        if not cur or not cur.get("turn"):
            return
        cur.pop("turn", None)
        record = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "kind": "turn", **cur}
        _append(record, runtime_dir)
    except Exception:  # noqa: BLE001
        log.warning("debug trace failed")


class TraceMiddleware:
    """Pure ASGI (shares the request's context, so notes made in threadpool handlers land in the same dict)."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") != "http" or not enabled():
            await self.app(scope, receive, send)
            return
        shared = {"readings": {}, "said": [], "events": []}
        token = _pending.set(shared)
        try:
            await self.app(scope, receive, send)
        finally:
            try:
                settings = getattr(getattr(scope.get("app"), "state", None), "settings", None)
                runtime = getattr(settings, "nadi_runtime_dir", None)
                _pending.set(shared)
                finish(runtime)
                _pending.reset(token)
            except Exception:  # noqa: BLE001
                pass


def recent(runtime_dir: Path | str | None, limit: int = 50) -> list[dict[str, Any]]:
    """The newest records first (reads only the tail of the file). Never raises."""
    out: list[dict[str, Any]] = []
    try:
        path = _dir(runtime_dir) / FILE_NAME
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - TAIL_BYTES))
            data = handle.read().decode("utf-8", errors="replace")
        for line in reversed(data.splitlines()):
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
            if len(out) >= limit:
                break
    except Exception:  # noqa: BLE001
        pass
    return out
