"""Upload a prescription photo and watch it being read (plan 02-11: RX-01, RX-02, D-10).

POST /api/rx/upload takes one multipart `photo`. With a live vision provider the photo is cleaned
(app.rx.photo.prepare_photo: JPEG, no EXIF, long edge at most 2000 px), stored under the server's own
uuid name, and read in the background (app.rx.vision_job); the answer is 202 with Nadi's "I'm reading
the prescription" line. GET /api/rx/{id}/extraction is what the page polls. Content-Length is required
and the body is capped before the form is parsed (T-02-27); the original bytes are never written to the
runtime directory (T-02-28).
"""

import logging
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.datastructures import UploadFile

from app.api.rx import NEEDS_PROFILE, _abandon_open, _check, _open, _row, _voice, build_ctx
from app.db.repo import get_patient
from app.providers.demo_vision import DEMO_MESSAGE
from app.rx import store
from app.rx.photo import MAX_PHOTO_BYTES, UnusablePhoto, prepare_photo
from app.rx.readback import line
from app.rx.vision_job import HARD_TIMEOUT_SECONDS, start_extraction

log = logging.getLogger("nadi")

router = APIRouter()

FRAMING_BYTES = 64 * 1024
TOO_LARGE = "That photo is larger than 12 MB. Please use a smaller one."


def _declared_length(request: Request) -> int:
    declared = request.headers.get("content-length")
    if declared is None:
        raise HTTPException(status_code=411, detail="Content-Length is required.")
    try:
        size = int(declared)
    except ValueError:
        raise HTTPException(status_code=400, detail="Bad Content-Length.") from None
    if size < 0:
        raise HTTPException(status_code=400, detail="Bad Content-Length.")
    return size


async def _read_photo(request: Request) -> bytes:
    """The `photo` part, read with a bound. The form is closed before this returns."""
    form = await request.form(max_files=1, max_fields=5)
    try:
        part = form.get("photo")
        if not isinstance(part, UploadFile):
            raise HTTPException(status_code=422, detail="Send the photo as multipart field 'photo'.")
        raw = await part.read(MAX_PHOTO_BYTES + 1)
        if len(raw) > MAX_PHOTO_BYTES:
            raise HTTPException(status_code=413, detail=TOO_LARGE)
        return raw
    finally:
        await form.close()


@router.post("/api/rx/upload", response_model=None)
async def upload(request: Request) -> JSONResponse:
    state = request.app.state
    if _declared_length(request) > MAX_PHOTO_BYTES + FRAMING_BYTES:
        raise HTTPException(status_code=413, detail=TOO_LARGE)

    conn = _open(request)
    try:
        if get_patient(conn) is None:
            raise HTTPException(status_code=409, detail=NEEDS_PROFILE)
    finally:
        conn.close()

    if not state.providers.vision.live:
        # Demo mode: nothing is read, nothing is stored. The sample-or-message behaviour is plan 02-12 (D-11).
        return JSONResponse(status_code=200, content={"status": "demo", "message": DEMO_MESSAGE})

    raw = await _read_photo(request)
    try:
        jpeg = prepare_photo(raw)
    except UnusablePhoto as exc:
        raise HTTPException(status_code=415, detail=exc.message) from None
    del raw  # the original bytes go no further than this function

    rx_id = uuid.uuid4().hex
    dest = store.photo_path(state.settings, rx_id)
    conn = _open(request)
    written = False
    try:
        patient = get_patient(conn)
        if patient is None:
            raise HTTPException(status_code=409, detail=NEEDS_PROFILE)
        ctx = build_ctx(request, patient)
        now_iso = ctx.now.isoformat()
        _abandon_open(conn, request, 1, now_iso)  # one setup at a time: the earlier one and its photo are dropped
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(jpeg)
        written = True
        store.create_extracting(conn, rx_id=rx_id, patient_id=1, photo_name=dest.name, now_iso=now_iso)
    except BaseException:
        if written:
            dest.unlink(missing_ok=True)
        raise
    finally:
        conn.close()

    start_extraction(state, rx_id)
    says = [line("reading_photo", patient["language"], ctx)]
    await _voice(request, says)
    return JSONResponse(
        status_code=202,
        content={
            "prescription_id": rx_id,
            "status": "extracting",
            "say": [s.model_dump() for s in says],
            "timeout_s": HARD_TIMEOUT_SECONDS,
        },
    )


@router.get("/api/rx/{rx_id}/extraction")
async def extraction(rx_id: str, request: Request) -> dict[str, Any]:
    """Where the reading is: state running | done | failed (abandoned when the caregiver started over)."""
    rx_id = _check(rx_id)
    state = request.app.state
    conn = _open(request)
    try:
        row = _row(conn, rx_id)
        patient = get_patient(conn)
    finally:
        conn.close()
    status = row["status"]
    created = row["created_at"]
    start = datetime.fromisoformat(created)
    end = state.clock.now() if status == "extracting" else datetime.fromisoformat(row["updated_at"])
    out: dict[str, Any] = {
        "prescription_id": rx_id,
        "status": status,
        "state": {"extracting": "running", "failed": "failed", "abandoned": "abandoned"}.get(status, "done"),
        "elapsed_s": max(0, round((end - start).total_seconds(), 1)),
        "error": row["extraction_error"] if status == "failed" else None,
        "say": [],
        "options": [],
    }
    if status == "failed" and patient is not None:
        says = [line("vision_failed", patient["language"], build_ctx(request, patient))]
        await _voice(request, says)
        out["say"] = [s.model_dump() for s in says]
    return out
