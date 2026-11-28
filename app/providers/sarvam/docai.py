"""Sarvam Document AI `extract` job: submit, poll, fetch.

Contract (STACK.md, verified against the docs but not yet against the live API,
which is what the Day-1 probe is for):
- POST /doc-ai/v1/job/extract, multipart: file, schema (a JSON *string*),
  language (not language_code), output_format "json", mode basic|advanced.
- Poll GET /doc-ai/v1/job/{id}/status until completed, partially_completed,
  failed or rejected, then GET /doc-ai/v1/job/{id}/results.

Failures become `ExtractOutcome(status="error", ...)`, never exceptions, so the
probe can record them as they are (decision D-14).
"""

import asyncio
import io
import json
import time
import zipfile
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from app.providers.sarvam.client import SarvamClient, SarvamError, json_body

DOCAI_EXTRACT_PATH = "/doc-ai/v1/job/extract"
DOCAI_STATUS_PATH = "/doc-ai/v1/job/{job_id}/status"
DOCAI_RESULTS_PATH = "/doc-ai/v1/job/{job_id}/results"

# A submit-time rejection that can mean "wrong file type" or "wrong schema". Anything else
# (401/403 bad key, 404, 5xx, 429) is not fixed by resubmitting a different shape.
FALLBACK_STATUSES = (400, 413, 415, 422)

TERMINAL_STATUSES = ("completed", "partially_completed", "failed", "rejected")
SUCCESS_STATUSES = ("completed", "partially_completed")

MEDICINE_FIELDS = (
    "brand",
    "strength",
    "form",
    "dose_count",
    "pattern",
    "food",
    "duration_days",
)

_BRAND_DESC = (
    "brand exactly as written, without Tab./Cap. and without the strength; "
    "do not expand to a generic name"
)
_PATTERN_DESC = "exactly as written, e.g. 1-0-1, 1-1-1, BD, OD, TDS, HS, SOS"
_DURATION_DESC = "days if written, e.g. x 5 days = 5"
_STRENGTH_DESC = "strength as written"

# One field spec per medicine field, shared by the array and the flat schema.
_FIELD_SPECS: dict[str, dict[str, Any]] = {
    "brand": {"type": "string", "description": _BRAND_DESC},
    "strength": {"type": "string", "description": _STRENGTH_DESC},
    "form": {"type": "string", "enum": ["tablet", "capsule", "syrup", "drops", "injection", "other"]},
    "dose_count": {"type": "number"},
    "pattern": {"type": "string", "description": _PATTERN_DESC},
    "food": {"type": "string", "enum": ["AC", "PC", "none"]},
    "duration_days": {"type": "integer", "description": _DURATION_DESC},
}

# Root object -> medicines array -> item object -> field: nesting depth 4,
# the documented maximum.
MEDICINE_SCHEMA_ARRAY: dict[str, Any] = {
    "type": "object",
    "properties": {
        "medicines": {
            "type": "array",
            "description": (
                "Every medicine line on the prescription, in the order written. "
                "Ignore the clinic, doctor and patient names and any number that "
                "is not part of a medicine line."
            ),
            "items": {
                "type": "object",
                "properties": {name: dict(spec) for name, spec in _FIELD_SPECS.items()},
            },
        }
    },
}


def medicine_schema_flat(slots: int = 6) -> dict[str, Any]:
    """Same seven fields per medicine, as m1_brand ... m{slots}_duration_days."""
    properties: dict[str, Any] = {}
    for slot in range(1, slots + 1):
        for name, spec in _FIELD_SPECS.items():
            properties[f"m{slot}_{name}"] = dict(spec)
    return {"type": "object", "properties": properties}


def zip_single_image(name: str, data: bytes) -> bytes:
    """A ZIP holding exactly one image (images are already compressed: store)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr(name, data)
    return buffer.getvalue()


class DocAITimeout(Exception):
    def __init__(self, job_id: str, timeout_seconds: float) -> None:
        super().__init__(f"Document AI job {job_id} not finished after {timeout_seconds:g}s")
        self.job_id = job_id
        self.timeout_seconds = timeout_seconds


@dataclass
class ExtractOutcome:
    status: str  # a terminal job status, or "error"
    response: Any  # the raw results JSON, or None
    error: dict[str, Any] | None
    latency_ms: int
    job_id: str | None
    upload: str  # "image" | "zip"
    schema_variant: str  # "array" | "flat"
    request_schema: dict[str, Any] | None = None


Sleep = Callable[[float], Awaitable[Any]]


async def submit_extract(
    client: SarvamClient,
    *,
    file_name: str,
    file_bytes: bytes,
    content_type: str,
    schema: dict[str, Any],
    language: str = "en-IN",
    mode: str = "basic",
) -> str:
    response = await client.request(
        "POST",
        DOCAI_EXTRACT_PATH,
        retry_server_errors=False,  # a 5xx may already have created the job
        files={"file": (file_name, file_bytes, content_type)},
        data={
            "schema": json.dumps(schema),
            "language": language,
            "output_format": "json",
            "mode": mode,
        },
    )
    body = json_body(response)
    job_id = body.get("job_id") if isinstance(body, dict) else None
    if not job_id:
        raise SarvamError(response.status_code, "no_job_id", "submit response had no job_id")
    return str(job_id)


def _job_status(body: Any) -> str:
    if isinstance(body, dict):
        for key in ("status", "job_state", "state"):
            value = body.get(key)
            if isinstance(value, str):
                return value.lower()
    return "unknown"


async def wait_for_job(
    client: SarvamClient,
    job_id: str,
    *,
    poll_seconds: float = 2.5,
    timeout_seconds: float = 90,
    sleep: Sleep = asyncio.sleep,
) -> dict[str, Any]:
    """Poll until a terminal status; returns the last status body."""
    waited = 0.0
    while True:
        response = await client.request("GET", DOCAI_STATUS_PATH.format(job_id=job_id))
        body = json_body(response)
        if _job_status(body) in TERMINAL_STATUSES:
            return body if isinstance(body, dict) else {"status": _job_status(body)}
        if waited >= timeout_seconds:
            raise DocAITimeout(job_id, timeout_seconds)
        await sleep(poll_seconds)
        waited += poll_seconds


async def fetch_results(client: SarvamClient, job_id: str) -> Any:
    response = await client.request("GET", DOCAI_RESULTS_PATH.format(job_id=job_id))
    return json_body(response)


def _schema_for(variant: str) -> dict[str, Any]:
    return MEDICINE_SCHEMA_ARRAY if variant == "array" else medicine_schema_flat()


async def _attempt(
    client: SarvamClient,
    *,
    image_bytes: bytes,
    file_name: str,
    upload: str,
    schema_variant: str,
    language: str,
    mode: str,
    poll_seconds: float,
    timeout_seconds: float,
    sleep: Sleep,
) -> tuple[str, Any, dict[str, Any] | None, str]:
    """One submit/poll/fetch pass. Returns (status, response, error, job_id)."""
    if upload == "zip":
        stem = file_name.rsplit(".", 1)[0]
        send_name = f"{stem}.zip"
        send_bytes = zip_single_image(file_name, image_bytes)
        send_type = "application/zip"
    else:
        send_name, send_bytes, send_type = file_name, image_bytes, "image/jpeg"

    job_id = await submit_extract(
        client,
        file_name=send_name,
        file_bytes=send_bytes,
        content_type=send_type,
        schema=_schema_for(schema_variant),
        language=language,
        mode=mode,
    )
    # The job exists from here on: any failure is reported as _Failed and never resubmitted.
    try:
        status_body = await wait_for_job(
            client, job_id, poll_seconds=poll_seconds, timeout_seconds=timeout_seconds, sleep=sleep
        )
        status = _job_status(status_body)
        if status in SUCCESS_STATUSES:
            results = await fetch_results(client, job_id)
            return status, results, None, job_id
    except DocAITimeout as exc:
        raise _Failed(job_id, {"status": None, "code": "timeout", "message": str(exc)}) from exc
    except SarvamError as exc:
        raise _Failed(job_id, {"status": exc.status, "code": exc.code, "message": exc.message}) from exc
    # failed or rejected: keep the status body as the error, it is what the API said.
    return status, None, {"status": None, "message": f"job {status}", "detail": status_body}, job_id


class _Failed(Exception):
    def __init__(self, job_id: str, error: dict[str, Any]) -> None:
        super().__init__(error.get("message"))
        self.job_id = job_id
        self.error = error


async def run_extract(
    client: SarvamClient,
    *,
    image_bytes: bytes,
    file_name: str,
    upload: str = "image",
    schema_variant: str = "array",
    auto_fallback: bool = True,
    language: str = "en-IN",
    mode: str = "basic",
    poll_seconds: float = 2.5,
    timeout_seconds: float = 90,
    sleep: Sleep = asyncio.sleep,
) -> ExtractOutcome:
    """Run one extract job, with at most two fallbacks on a 400/413/415/422 at submit.

    That 4xx does not say whether the file type or the schema was rejected. The
    error message decides which fallback goes first (a message that mentions
    "schema" tries the flat schema first, anything else tries a one-image ZIP
    first); the other follows if the 4xx repeats. The outcome records the
    variant that produced it.
    """
    started = time.perf_counter()  # a duration, not a timestamp
    tried_zip = upload == "zip"
    tried_flat = schema_variant == "flat"
    current_upload, current_schema = upload, schema_variant
    last_error: dict[str, Any] | None = None
    job_id: str | None = None

    while True:
        try:
            status, response, error, job_id = await _attempt(
                client,
                image_bytes=image_bytes,
                file_name=file_name,
                upload=current_upload,
                schema_variant=current_schema,
                language=language,
                mode=mode,
                poll_seconds=poll_seconds,
                timeout_seconds=timeout_seconds,
                sleep=sleep,
            )
            return ExtractOutcome(
                status=status,
                response=response,
                error=error,
                latency_ms=_ms_since(started),
                job_id=job_id,
                upload=current_upload,
                schema_variant=current_schema,
                request_schema=_schema_for(current_schema),
            )
        except _Failed as failed:
            last_error, job_id = failed.error, failed.job_id
            break
        except SarvamError as exc:
            last_error = {"status": exc.status, "code": exc.code, "message": exc.message}
            # Only a submit-time 400/413/415/422 can mean the file type or schema was refused.
            # Poll and fetch errors arrive as _Failed above, so they never reach this branch.
            client_error = exc.status in FALLBACK_STATUSES
            if not (auto_fallback and client_error):
                break
            about_schema = "schema" in exc.message.lower()
            order = ("flat", "zip") if about_schema else ("zip", "flat")
            moved = False
            for step in order:
                if step == "zip" and not tried_zip:
                    tried_zip, current_upload, moved = True, "zip", True
                    break
                if step == "flat" and not tried_flat:
                    tried_flat, current_schema, moved = True, "flat", True
                    break
            if not moved:
                break

    return ExtractOutcome(
        status="error",
        response=None,
        error=last_error,
        latency_ms=_ms_since(started),
        job_id=job_id,
        upload=current_upload,
        schema_variant=current_schema,
        request_schema=_schema_for(current_schema),
    )


def _ms_since(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
