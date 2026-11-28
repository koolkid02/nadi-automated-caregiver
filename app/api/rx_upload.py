"""Upload a prescription photo and watch it being read (plan 02-11: RX-01, RX-02, D-10).

POST /api/rx/upload takes one multipart `photo`. With a live vision provider the photo is cleaned
(app.rx.photo.prepare_photo: JPEG, no EXIF, long edge at most 2000 px), stored under the server's own
uuid name, and read in the background (app.rx.vision_job); the answer is 202 with Nadi's "I'm reading
the prescription" line. GET /api/rx/{id}/extraction is what the page polls; once the reading failed it also
offers Retake photo and Type the medicines (D-09), and POST /api/rx/{id}/type-instead is the second one.
Content-Length is required and the body is capped before the form is parsed (T-02-27); the original bytes
are never written to the runtime directory (T-02-28).

With no key (D-11, T-02-29) an upload never fakes an extraction: it says reading new photos needs a Sarvam
key and stores nothing. Only the exact bytes of a recorded sample photo start that sample, the same as
tapping its tile.
"""

import hashlib
import logging
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.datastructures import UploadFile

from app.api.rx import (
    NEEDS_PROFILE,
    _abandon,
    _abandon_open,
    _check,
    _open,
    _patient,
    _row,
    _voice,
    build_ctx,
    respond,
    start_from_sample,
)
from app.db.repo import get_patient
from app.rx import store
from app.rx.machine import InvalidInput, add_medicine, new_session
from app.rx.model import RxTurn
from app.rx.photo import MAX_PHOTO_BYTES, UnusablePhoto, prepare_photo
from app.rx.readback import line
from app.rx.vision_job import HARD_TIMEOUT_SECONDS, start_extraction

log = logging.getLogger("nadi")

router = APIRouter()

FRAMING_BYTES = 64 * 1024
TOO_LARGE = "That photo is larger than 12 MB. Please use a smaller one."
# What an upload says with no key (D-11). It never fakes an extraction.
UPLOAD_DEMO_MESSAGE = "Reading new photos needs a Sarvam key — try one of the 3 sample prescriptions."
TYPED_LINE = "Typed by you, not read from a photo"
# What the page offers once a reading failed (D-09): the ids are what upload.js switches on.
FAILURE_OPTIONS = [
    {"id": "retake", "label": "Retake photo"},
    {"id": "type", "label": "Type the medicines"},
]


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

    raw = await _read_photo(request)
    if not state.providers.vision.live:
        return await _demo_upload(request, raw)

    try:
        jpeg = prepare_photo(raw)
    except UnusablePhoto as exc:
        raise HTTPException(status_code=415, detail=exc.message) from None
    del raw  # the original bytes go no further than this function

    rx_id = uuid.uuid4().hex
    dest = store.photo_path(state.settings, rx_id)
    conn = _open(request)
    created = False
    try:
        patient = get_patient(conn)
        if patient is None:
            raise HTTPException(status_code=409, detail=NEEDS_PROFILE)
        ctx = build_ctx(request, patient)
        now_iso = ctx.now.isoformat()
        # IN-04: the new prescription is created first, its photo written second, and the earlier setup (and its photo)
        # dropped last, so a failure on the way leaves the caregiver's earlier session as it was. The row exists before
        # the file does, so the janitor can never take a half-written photo for an orphan.
        store.create_extracting(conn, rx_id=rx_id, patient_id=1, photo_name=dest.name, now_iso=now_iso)
        created = True
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(jpeg)
        _abandon_open(conn, request, 1, now_iso, keep=rx_id)  # one setup at a time
    except BaseException:
        if created:
            try:
                _abandon(conn, request, rx_id, now_iso)
            except Exception as exc:
                log.warning("could not abandon an upload whose photo was not stored: %s", type(exc).__name__)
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


async def _demo_upload(request: Request, raw: bytes) -> JSONResponse:
    """No key (D-11): never fake an extraction, never store anything, never call prepare_photo.

    The only photo that maps to a sample is the exact bytes of a recorded sample photo (the sha256 of what was
    sent, before any re-encode, equal to a usable fixture's recorded image_sha256). Hand-written fixtures carry no
    hash, so nothing else matches. Anything else gets the plain message.
    """
    matcher = getattr(request.app.state.providers.vision, "sample_for_image", None)
    sample_id = matcher(raw) if callable(matcher) else None
    del raw
    if sample_id is None:
        return JSONResponse(status_code=200, content={"status": "demo", "message": UPLOAD_DEMO_MESSAGE})
    turn = await start_from_sample(sample_id, request)  # the same helper the tile uses
    return JSONResponse(
        status_code=200,
        content={"status": "sample", "sample_id": sample_id, "turn": turn.model_dump(mode="json")},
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
        out["options"] = [dict(option) for option in FAILURE_OPTIONS]  # D-09
    return out


@router.post("/api/rx/{rx_id}/type-instead", response_model=None)
async def type_instead(rx_id: str, request: Request) -> RxTurn:
    """The photo could not be read: start the same flow as "Add a medicine" with nothing extracted (D-09, D-04).

    A failed reading only (409 otherwise, so a double tap or a stale page changes nothing). The session has no
    extracted medicines and one empty caregiver card, read back and confirmed like any other; the photo copy stays
    until the caregiver confirms or starts over.
    """
    rx_id = _check(rx_id)
    conn = _open(request)
    try:
        row = _row(conn, rx_id)
        if row["status"] != "failed":
            raise HTTPException(status_code=409, detail="Only a photo that could not be read can be typed instead")
        patient = _patient(conn)
        ctx = build_ctx(request, patient)
        session = new_session(
            prescription_id=rx_id,
            lang=patient["language"],
            source="typed",
            sample_id=None,
            provenance_kind="live",
            provenance_line=TYPED_LINE,
            cards=[],
            ctx=ctx,
        )
        try:
            session, turn = add_medicine(session, ctx)
        except InvalidInput as exc:  # cannot happen with an empty list; kept so the route never 500s on it
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if not store.set_typed_session(conn, rx_id, session, ctx.now.isoformat()):
            raise HTTPException(status_code=409, detail="Only a photo that could not be read can be typed instead")
    finally:
        conn.close()
    return await respond(request, rx_id, session, turn, ctx)
