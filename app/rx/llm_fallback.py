"""The LLM fallback for a correction the phrase lists did not understand (CONF-02, D-13, D-15, threats T-02-23, T-02-24).

The deterministic parser in app.rx.utterance always runs first; this module is only reached with a live key, after
that parser said `unclear`. The model only CLASSIFIES one caregiver utterance into a closed schema. What comes back
is untrusted: it is validated strictly, limited to edits and "repeat", checked against this prescription with the
same validators as a typed edit, and then returned as a `Parsed` that the reducer applies as a pending edit Nadi
reads back and the caregiver must confirm. It can never confirm, deny, remove or delete anything, and nothing it
says is ever spoken. Any problem (timeout, HTTP error, non-JSON, schema-invalid, not valid for this medicine) gives
None, which the caller turns into "Sorry, I didn't catch that".

The text sent is the one utterance plus the field being discussed and the canonical drugs.csv brand (only when it
matched). Never the OCR brand text, never a profile field; the ScrubbedLLM wrapper removes identifiers before the
text leaves. Nothing here logs the utterance, the prompt or the model's content.
"""

import asyncio
import logging
from collections.abc import Callable, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, StrictFloat, StrictInt, ValidationError

from app.providers.base import LLMProvider
from app.rx.utterance import _FIELD_PREFIX, Parsed, ParseCtx, _choose
from app.schedule.patterns import POSITION_MEALS

__all__ = ["ALLOWED_OPS", "CORRECTION_SCHEMA", "LLM_TIMEOUT_SECONDS", "SYSTEM_PROMPT", "build_text", "propose"]

log = logging.getLogger("nadi")

LLM_TIMEOUT_SECONDS = 8

OPS = ("set", "add_slot", "remove_slot", "set_slots", "delete_medicine", "confirm", "deny", "repeat", "unclear")
FIELDS = ("strength", "form", "dose_count", "pattern", "slots", "food", "duration_days", "brand")
# The only operations ever acted on. confirm, deny, delete_medicine and unclear are classified but never applied.
ALLOWED_OPS = frozenset({"set", "add_slot", "remove_slot", "set_slots", "repeat"})

CORRECTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "op": {"type": "string", "enum": list(OPS)},
        "field": {"anyOf": [{"type": "string", "enum": list(FIELDS)}, {"type": "null"}]},
        "value": {
            "anyOf": [
                {"type": "string"},
                {"type": "number"},
                {"type": "array", "items": {"type": "string"}},
                {"type": "null"},
            ]
        },
    },
    "required": ["op", "field", "value"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = (
    "You classify one spoken or typed correction from a caregiver about ONE medicine on a prescription. "
    "Reply only with JSON matching the schema. "
    "op: set (change one field to a new value), add_slot (also take it at these meals), remove_slot (stop taking it "
    "at these meals), set_slots (take it only at these meals), repeat (say it again), confirm (yes, correct), "
    "deny (no), delete_medicine (remove the medicine), unclear. "
    "field: strength, form, dose_count, pattern, slots, food, duration_days or brand; null when no field applies. "
    "value: for strength a number such as 500; for dose_count a number of tablets such as 0.5, 1 or 2; "
    "for food AC (before food), PC (after food) or none; for duration_days a number of days or ongoing; "
    "for the slot operations an array of meals from breakfast, lunch, dinner, bedtime. "
    "Choose unclear when you are not sure. Never invent a value the caregiver did not say or clearly imply. "
    "Personal details in the text have been replaced by placeholders such as <NAME>; ignore them."
)


class _Proposal(BaseModel):
    """The model's answer, validated strictly: unknown keys, wrong types and values outside the enums are all errors."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["set", "add_slot", "remove_slot", "set_slots", "delete_medicine", "confirm", "deny", "repeat", "unclear"]
    field: Literal["strength", "form", "dose_count", "pattern", "slots", "food", "duration_days", "brand"] | None
    value: str | StrictInt | StrictFloat | list[str] | None


def build_text(utterance: str, awaiting: ParseCtx, medicine: str | None) -> str:
    """The user message: what is being discussed, the canonical medicine and the utterance. Nothing personal."""
    text = f"Field being discussed: {awaiting.field or 'any'}. Medicine: {medicine or 'unknown'}."
    current = {k: v for k, v in awaiting.current.items() if k in _CURRENT_KEYS and v not in (None, "")}
    if current:
        text += " Current values: " + ", ".join(f"{k} {v}" for k, v in current.items()) + "."
    return f"{text} Caregiver said: {utterance}"


_CURRENT_KEYS = ("strength", "form", "dose_count", "pattern", "food", "duration_days")


def _number_text(value: Any) -> str | None:
    """A number or numeric string as clean text ("650", "0.5"), else None."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        number = float(str(value).strip())
    except ValueError:
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return str(int(number)) if number.is_integer() else str(number)


def _meals(value: Any) -> tuple[str, ...] | None:
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list) or not items:
        return None
    meals = [str(item).strip().lower() for item in items]
    if any(meal not in POSITION_MEALS for meal in meals):
        return None
    return tuple(meal for meal in POSITION_MEALS if meal in meals)


def _at_read_back(awaiting: ParseCtx) -> bool:
    return awaiting.awaiting == "confirm" and awaiting.reason != "unsupported"


def _as_parsed(p: _Proposal, awaiting: ParseCtx) -> Parsed | None:
    """The proposal as a Parsed the reducer understands, or None when it asks for anything that is not allowed here."""
    if p.op not in ALLOWED_OPS:
        return None
    if p.op == "repeat":
        return Parsed("repeat", source="llm")
    if awaiting.awaiting in ("field", "duration"):
        # A closed choice: only one of its own options can be chosen, and only for the field being asked.
        if p.op != "set" or p.field is None or p.field != awaiting.field or p.field not in _FIELD_PREFIX:
            return None
        value = _number_text(p.value) if p.field != "food" else p.value
        if value is None:
            return None
        if p.field == "duration_days" and isinstance(p.value, str) and p.value.strip().lower() == "ongoing":
            value = "ongoing"
        chosen = _choose(awaiting, _FIELD_PREFIX[p.field], value)
        return Parsed(chosen.intent, chosen.field, chosen.value, chosen.option_id, source="llm") if chosen.intent == "choose" else None
    if not _at_read_back(awaiting):
        return None
    if p.op in ("add_slot", "remove_slot", "set_slots"):
        if p.field not in ("slots", None):
            return None
        meals = _meals(p.value)
        return Parsed(p.op, "slots", meals, source="llm") if meals else None
    # op == "set" at a read-back: any field of this medicine the reducer can change from words.
    if p.field in ("strength", "dose_count"):
        text = _number_text(p.value)
        if text is None:
            return None
        return Parsed("set", p.field, float(text) if p.field == "dose_count" else text, source="llm")
    if p.field == "food":
        return Parsed("set", "food", str(p.value).strip(), source="llm") if isinstance(p.value, str) and p.value.strip() else None
    if p.field == "duration_days":
        if isinstance(p.value, str) and p.value.strip().lower() == "ongoing":
            return Parsed("duration", "duration_days", "ongoing", source="llm")
        text = _number_text(p.value)
        if text is None or not float(text).is_integer():
            return None
        return Parsed("duration", "duration_days", int(float(text)), source="llm")
    return None  # form, pattern, brand and anything else: not changed from the model's words


async def propose(
    llm: LLMProvider,
    *,
    utterance: str,
    awaiting: ParseCtx,
    medicine: str | None,
    redact: Sequence[str],
    validate: Callable[[Parsed], bool],
) -> Parsed | None:
    """Ask the model what a correction means; a validated Parsed to apply as a pending edit, or None.

    Never raises for a model problem. `validate` is the reducer's own check for this prescription; a proposal it
    refuses is dropped.
    """
    if awaiting.awaiting not in ("field", "duration") and not _at_read_back(awaiting):
        return None  # nothing to apply here, so the model is not asked
    try:
        raw = await asyncio.wait_for(
            llm.classify_json(
                system=SYSTEM_PROMPT,
                text=build_text(utterance, awaiting, medicine),
                schema=CORRECTION_SCHEMA,
                redact=redact,
            ),
            LLM_TIMEOUT_SECONDS,
        )
        proposal = _Proposal.model_validate(raw)
    except ValidationError:
        log.info("llm fallback: answer did not match the schema")
        return None
    except Exception as exc:  # timeout, HTTP error, refused, non-JSON: all mean "not understood"
        log.info("llm fallback unavailable: %s", type(exc).__name__)
        return None
    parsed = _as_parsed(proposal, awaiting)
    if parsed is None or not validate(parsed):
        return None
    return parsed
