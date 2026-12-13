"""What the word-list readers make of one utterance, for the dev trace (NADI_DEBUG_TRACE=1) only. Never raises."""

from pathlib import Path
from typing import Any

from app import debug_trace


def of(text: str | None, ref: Any, data_dir: Path | str | None = None) -> dict[str, Any]:
    if not debug_trace.enabled() or not text:
        return {}
    out: dict[str, Any] = {}
    try:
        from app import symptoms
        from app.ask import health, router, scope
        from app.calls import events

        found = symptoms.find(text, data_dir)
        out["symptom_ids"] = [m.id for m in found]
        out["symptom_tier"] = symptoms.tier(text, data_dir)
        out["call_events"] = events.classify(text, ref, data_dir)
        routed = router.route(text, ref, data_dir)
        out["ask_intent"] = routed.intent
        out["out_of_scope"] = scope.classify(text, data_dir)
        out["health_related"] = health.is_health(text, data_dir)
    except Exception as exc:  # noqa: BLE001
        out["reading_error"] = type(exc).__name__
    return out
