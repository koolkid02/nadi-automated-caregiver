"""The three sample prescriptions and their recorded Document AI output.

Fixtures are whatever the probe recorded, errors included (decision D-14).
This module only reads and presents them: it never corrects, guesses or fills
in a value, and it labels anything that is not recorded output as such.

Fixture JSON contract (fixture_version 1, written by scripts/probes/probe_docai.py):
sample_id, provenance{kind, provider, recorded_at, latency_ms, schema_variant,
image_sha256, ...}, request_schema, response, error.

Nothing here builds a filesystem path from input that has not first been
checked against SAMPLES (threat T-01-24).
"""

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from app.clock import IST

SAMPLES: tuple[tuple[str, str], ...] = (
    ("printed", "Printed"),
    ("neat", "Neat handwriting"),
    ("messy", "Messy handwriting"),
)

FIELDS: tuple[str, ...] = (
    "brand",
    "strength",
    "form",
    "dose_count",
    "pattern",
    "food",
    "duration_days",
)

NOT_READ = "not read"
RECORDED_LABEL = "Recorded Sarvam Document AI output"
HAND_WRITTEN_LABEL = "Hand-written fixture (not recorded output)"
ERROR_PREFIX = "Recorded result: extraction failed"
_SLOT_KEY = re.compile(r"^m(\d+)_")
HIGH_AT = 0.8
MEDIUM_AT = 0.5
_MAX_DISPLAY_CHARS = 200

Level = Literal["high", "medium", "low", "none"]


class UnknownSampleError(KeyError):
    """The id is not one of the three samples."""


class SampleTile(BaseModel):
    id: str
    label: str
    has_image: bool
    has_fixture: bool
    image_url: str


class ProvenanceView(BaseModel):
    kind: str
    label: str
    recorded_on: str | None
    latency: str | None
    line: str


class FieldView(BaseModel):
    value: Any
    display: str
    confidence: float | None
    level: Level


class MedicineCard(BaseModel):
    position: int
    title: str
    fields: dict[str, FieldView]
    summary: str


class SampleView(BaseModel):
    sample_id: str
    label: str
    status: Literal["ok", "missing", "error"]
    message: str | None
    provenance: ProvenanceView | None
    medicines: list[MedicineCard]


# -- allowlist, files ------------------------------------------------------


def sample_label(sample_id: str) -> str:
    for known_id, label in SAMPLES:
        if known_id == sample_id:
            return label
    raise UnknownSampleError(sample_id)


def fixture_path(data_dir: Path | str, sample_id: str) -> Path:
    sample_label(sample_id)  # allowlist check before any path is built
    return Path(data_dir) / "samples" / "fixtures" / f"{sample_id}.json"


def image_path(data_dir: Path | str, sample_id: str) -> Path:
    sample_label(sample_id)
    return Path(data_dir) / "samples" / f"{sample_id}.jpg"


def load_fixture(data_dir: Path | str, sample_id: str) -> dict[str, Any] | None:
    """The parsed fixture, or None when there is no fixture file yet.

    Raises UnknownSampleError for an id outside SAMPLES and ValueError for a
    file that is not a JSON object.
    """
    path = fixture_path(data_dir, sample_id)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"fixture for {sample_id} is not valid JSON") from exc
    if not isinstance(data, dict):
        raise ValueError(f"fixture for {sample_id} is not a JSON object")
    return data


def _usable_kinds(data_dir: Path | str) -> list[str]:
    """provenance.kind of every sample that has usable output on disk (a response and no error)."""
    kinds: list[str] = []
    for sample_id, _label in SAMPLES:
        try:
            fixture = load_fixture(data_dir, sample_id)
        except ValueError:
            continue
        if fixture and not fixture.get("error") and fixture.get("response") is not None:
            provenance = fixture.get("provenance")
            kind = provenance.get("kind") if isinstance(provenance, dict) else None
            kinds.append(kind if isinstance(kind, str) else "")
    return kinds


def recorded_count(data_dir: Path | str) -> int:
    """How many samples have usable RECORDED output on disk.

    Only provenance.kind exactly "recorded" counts: a hand-written fixture is
    never recorded output, however complete it is (D-16, threat T-02-06).
    """
    return sum(1 for kind in _usable_kinds(data_dir) if kind == "recorded")


def hand_written_count(data_dir: Path | str) -> int:
    """How many samples have a usable fixture that is not recorded output (hand-written)."""
    return sum(1 for kind in _usable_kinds(data_dir) if kind != "recorded")


def list_samples(data_dir: Path | str) -> list[SampleTile]:
    return [
        SampleTile(
            id=sample_id,
            label=label,
            has_image=image_path(data_dir, sample_id).is_file(),
            has_fixture=fixture_path(data_dir, sample_id).is_file(),
            image_url=f"/api/samples/{sample_id}/image",
        )
        for sample_id, label in SAMPLES
    ]


# -- presentation ----------------------------------------------------------


def confidence_level(confidence: float | None) -> Level:
    if confidence is None:
        return "none"
    if confidence >= HIGH_AT:
        return "high"
    if confidence >= MEDIUM_AT:
        return "medium"
    return "low"


def _as_confidence(node: Any) -> float | None:
    """A confidence in 0..1 from {"confidence": x} or a bare number, else None."""
    if isinstance(node, dict):
        node = node.get("confidence")
    if isinstance(node, bool) or not isinstance(node, (int, float)):
        return None
    if not 0 <= node <= 1:
        return None  # not a 0-1 score: never reinterpret it
    return float(node)


def _display(value: Any) -> str:
    if value is None:
        return NOT_READ
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip() if not isinstance(value, (dict, list)) else json.dumps(value, ensure_ascii=False)
    if not text:
        return NOT_READ
    return text if len(text) <= _MAX_DISPLAY_CHARS else text[: _MAX_DISPLAY_CHARS - 1] + "…"


def _result_body(response: Any) -> Any:
    if not isinstance(response, dict):
        return None
    for key in ("result", "results", "output", "data"):
        if isinstance(response.get(key), dict):
            return response[key]
    return response


def _is_flat(body: Any, schema_variant: str | None) -> bool:
    """The flat six-slot schema: recorded as schema_variant "flat", or m1_ keys in the result."""
    if not isinstance(body, dict) or isinstance(body.get("medicines"), list):
        return False
    return schema_variant == "flat" or any(f"m1_{name}" in body for name in FIELDS)


def _array_items(body: Any) -> list[tuple[int, dict[str, Any]]]:
    items = body.get("medicines") if isinstance(body, dict) else None
    if not isinstance(items, list):
        return []
    # The index is the item's place in the recorded array, which is what annotations use.
    return [(index, item) for index, item in enumerate(items) if isinstance(item, dict)]


def _flat_items(body: Any) -> list[tuple[int, dict[str, Any]]]:
    """One (slot_index, medicine) per slot that has any non-null field, in slot order."""
    if not isinstance(body, dict):
        return []
    slots = sorted({int(m.group(1)) for key in body if (m := _SLOT_KEY.match(str(key)))})
    items: list[tuple[int, dict[str, Any]]] = []
    for slot in slots:
        medicine = {name: body.get(f"m{slot}_{name}") for name in FIELDS}
        if any(value not in (None, "") for value in medicine.values()):
            items.append((slot - 1, medicine))
    return items


def _confidence_for(response: Any, index: int, name: str, flat: bool) -> float | None:
    """Per-field confidence, trying each shape Document AI might use for array items.

    Nested annotations.medicines[i][field], dotted "medicines[i].field" and
    "medicines.i.field", and for the flat schema annotations["m{slot}_{field}"].
    Each entry may be {"confidence": x} or a bare number. Never invented.
    """
    annotations = response.get("annotations") if isinstance(response, dict) else None
    if not isinstance(annotations, dict):
        return None
    if flat:
        return _as_confidence(annotations.get(f"m{index + 1}_{name}"))
    medicines = annotations.get("medicines")
    if isinstance(medicines, list) and index < len(medicines) and isinstance(medicines[index], dict):
        found = _as_confidence(medicines[index].get(name))
        if found is not None:
            return found
    for key in (f"medicines[{index}].{name}", f"medicines.{index}.{name}"):
        found = _as_confidence(annotations.get(key))
        if found is not None:
            return found
    return None


def _summary(values: dict[str, Any]) -> str:
    parts = [
        _display(values.get("pattern")) if values.get("pattern") not in (None, "") else "pattern not read",
        _display(values.get("food")) if values.get("food") not in (None, "") else "food not read",
    ]
    if values.get("duration_days") not in (None, ""):
        parts.append(f"{_display(values['duration_days'])} days")
    return " · ".join(parts)


def _title(values: dict[str, Any]) -> str:
    brand = values.get("brand")
    if brand in (None, ""):
        return "Brand not read"
    strength = values.get("strength")
    if strength in (None, ""):
        return _display(brand)
    # "Dolo 650" + strength 650 reads "Dolo 650", not "Dolo 650 650". Display only:
    # both fields stay as recorded in the card body.
    number = re.match(r"\s*(\d+(?:\.\d+)?)", str(strength))
    if number and re.search(rf"(?<![\d.]){re.escape(number.group(1))}(?![\d.])", str(brand)):
        return _display(brand)
    return f"{_display(brand)} {_display(strength)}"


def _format_recorded_on(recorded_at: Any) -> str | None:
    if not isinstance(recorded_at, str):
        return None
    try:
        moment = datetime.fromisoformat(recorded_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None  # a naive time cannot be shown in IST honestly
    ist = moment.astimezone(IST)
    return f"{ist.day} {ist:%b %Y}"


def _format_latency(latency_ms: Any) -> str | None:
    if isinstance(latency_ms, bool) or not isinstance(latency_ms, (int, float)) or latency_ms < 0:
        return None
    return f"{latency_ms / 1000:.1f} s"


def _provenance(fixture: dict[str, Any]) -> ProvenanceView:
    raw = fixture.get("provenance")
    raw = raw if isinstance(raw, dict) else {}
    kind = str(raw.get("kind") or "unknown")
    if kind != "recorded":
        # D-14: anything that is not recorded output says so, always.
        return ProvenanceView(kind=kind, label=HAND_WRITTEN_LABEL, recorded_on=None, latency=None, line=HAND_WRITTEN_LABEL)
    provider = raw.get("provider")
    label = RECORDED_LABEL if provider == "sarvam-docai" else f"Recorded output from {provider or 'an unnamed provider'}"
    recorded_on = _format_recorded_on(raw.get("recorded_at"))
    latency = _format_latency(raw.get("latency_ms"))
    line = " · ".join(part for part in (label, recorded_on, latency) if part)
    return ProvenanceView(kind=kind, label=label, recorded_on=recorded_on, latency=latency, line=line)


def cards_from_response(response: Any, *, schema_variant: str | None = None) -> list[MedicineCard]:
    """One MedicineCard per medicine in a raw extraction response (the one normaliser, D-12).

    Reads the array, flat, nested-annotation and dotted-annotation shapes, for
    recorded samples and live uploads alike. Returns [] for any shape it cannot
    read and never raises; it never invents a value or a confidence.
    """
    body = _result_body(response)
    flat = _is_flat(body, schema_variant)
    items = _flat_items(body) if flat else _array_items(body)
    cards: list[MedicineCard] = []
    for position, (index, item) in enumerate(items, start=1):
        fields: dict[str, FieldView] = {}
        for name in FIELDS:
            value = item.get(name)
            confidence = _confidence_for(response, index, name, flat)
            fields[name] = FieldView(
                value=value,
                display=_display(value),
                confidence=confidence,
                level=confidence_level(confidence),
            )
        cards.append(MedicineCard(position=position, title=_title(item), fields=fields, summary=_summary(item)))
    return cards


def _cards(fixture: dict[str, Any]) -> list[MedicineCard]:
    provenance = fixture.get("provenance")
    variant = provenance.get("schema_variant") if isinstance(provenance, dict) else None
    return cards_from_response(fixture.get("response"), schema_variant=variant if isinstance(variant, str) else None)


def _error_message(error: dict[str, Any]) -> str:
    status, message = error.get("status"), error.get("message")
    detail = ""
    if isinstance(status, int) and not isinstance(status, bool):
        detail = f"HTTP {status}"
    if message not in (None, ""):
        detail = f"{detail}: {message}" if detail else str(message)
    return f"{ERROR_PREFIX} ({detail})" if detail else ERROR_PREFIX


def normalize_fixture(fixture: dict[str, Any], sample_id: str | None = None) -> SampleView:
    """Turn a recorded fixture into the view the Setup page shows. Never alters a value.

    The route passes the id it looked the file up by; otherwise the fixture's own id is used.
    A recorded error is shown as recorded: no cards, no substitute data (D-14).
    """
    sample_id = sample_id or str(fixture.get("sample_id") or "")
    label = sample_label(sample_id)
    provenance = _provenance(fixture)
    error = fixture.get("error")
    if error:
        error = error if isinstance(error, dict) else {"message": str(error)}
        return SampleView(
            sample_id=sample_id,
            label=label,
            status="error",
            message=_error_message(error),
            provenance=provenance,
            medicines=[],
        )
    return SampleView(
        sample_id=sample_id,
        label=label,
        status="ok",
        message=None,
        provenance=provenance,
        medicines=_cards(fixture),
    )
