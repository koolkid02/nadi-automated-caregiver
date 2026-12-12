"""Tap-first review of a prescription (caregiver setup step 3): change one medicine, read one aloud, save the schedule.

Same shape as app/api/rx_edit.py: each route loads the session, applies one change through app.rx.review (source
caregiver_tap), saves with a version check and answers the turn with no spoken lines. Saving goes through the same
`save_schedule` as the read-back's Confirm, so dose scheduling and the photo deletion are unchanged.
"""

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api.rx import (
    CHAT_ONLY,
    STALE_MESSAGE,
    _check,
    _done_turn,
    _open,
    _patient,
    _row,
    _voice,
    build_ctx,
    respond,
    save_schedule,
)
from app.api.rx_edit import _check_medicine
from app.rx import review, store
from app.rx.machine import EditInvalid, InvalidInput
from app.rx.model import RxTurn

router = APIRouter()


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["set", "accept", "keep", "reopen", "remove"]
    # set: {field: value}; fields are food, strength, duration, pattern, dose_count, form, or slots ("breakfast,dinner").
    fields: dict[str, str] = Field(default_factory=dict, max_length=12)
    # accept: only these fields (default: every doubtful one)
    accept: list[str] | None = Field(default=None, max_length=12)
    expected_version: int


class SaveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int


@router.post("/api/rx/{rx_id}/medicines/{medicine_id}/review", response_model=None)
async def review_medicine(rx_id: str, medicine_id: str, body: ReviewIn, request: Request) -> RxTurn | JSONResponse:
    rx_id = _check(rx_id)
    medicine_id = _check_medicine(medicine_id)
    conn = _open(request)
    try:
        row = _row(conn, rx_id)
        if row["status"] != "confirming":
            raise HTTPException(status_code=409, detail="This prescription is not being confirmed")
        session = store.load_session(conn, rx_id)
        if session is None or session.version != body.expected_version:
            raise HTTPException(status_code=409, detail=STALE_MESSAGE)
        if all(med.id != medicine_id for med in session.medicines):
            raise HTTPException(status_code=404, detail="medicine not found")
        ctx = build_ctx(request, _patient(conn))
        try:
            if body.action == "set":
                new, turn = review.tap_set(session, medicine_id, body.fields, ctx)
            elif body.action == "accept":
                new, turn = review.tap_accept(session, medicine_id, ctx, body.accept)
            elif body.action == "keep":
                new, turn = review.keep_without_reminder(session, medicine_id, ctx)
            elif body.action == "reopen":
                new, turn = review.reopen_for_review(session, medicine_id, ctx)
            else:
                new, turn = review.remove(session, medicine_id, ctx)
        except EditInvalid as exc:
            return JSONResponse(status_code=422, content={"errors": exc.errors})
        except InvalidInput as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if not store.save_session(conn, rx_id, new, body.expected_version, ctx.now.isoformat()):
            raise HTTPException(status_code=409, detail=STALE_MESSAGE)
        turn = turn.model_copy(update={"version": body.expected_version + 1})
    finally:
        conn.close()
    return await respond(request, rx_id, new, turn, ctx, voiced=False)


@router.post("/api/rx/{rx_id}/review-save", response_model=None)
async def review_save(rx_id: str, body: SaveIn, request: Request) -> RxTurn:
    """Save the schedule from the review screen. Refused (409) while any medicine is still marked Check this."""
    rx_id = _check(rx_id)
    conn = _open(request)
    try:
        row = _row(conn, rx_id)
        if row["status"] != "confirming":
            raise HTTPException(status_code=409, detail="This prescription is not being confirmed")
        session = store.load_session(conn, rx_id)
        if session is not None and session.mode == "chat":
            raise HTTPException(status_code=409, detail=CHAT_ONLY)
        if session is None or session.version != body.expected_version:
            raise HTTPException(status_code=409, detail=STALE_MESSAGE)
        ctx = build_ctx(request, _patient(conn))
        try:
            ready = review.finalise_review(session, ctx)
        except review.NotReady as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        version = save_schedule(request, conn, rx_id, ready, ctx)
    finally:
        conn.close()
    return await respond(request, rx_id, ready, _done_turn(ready, ctx, version), ctx, voiced=False)


@router.get("/api/rx/{rx_id}/medicines/{medicine_id}/read", response_model=None)
async def read_aloud(rx_id: str, medicine_id: str, request: Request) -> dict[str, Any]:
    """The read-back line for one medicine, voiced when a voice is available (audio_url is None otherwise)."""
    rx_id = _check(rx_id)
    medicine_id = _check_medicine(medicine_id)
    conn = _open(request)
    try:
        row = _row(conn, rx_id)
        session = store.load_session(conn, rx_id)
        if session is None or row["status"] != "confirming":
            raise HTTPException(status_code=409, detail="This prescription is not being confirmed")
        if all(med.id != medicine_id for med in session.medicines):
            raise HTTPException(status_code=404, detail="medicine not found")
        ctx = build_ctx(request, _patient(conn))
        try:
            says = review.read_aloud(session, medicine_id, ctx)
        except InvalidInput as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
    finally:
        conn.close()
    await _voice(request, says)
    return {"say": [s.model_dump() for s in says]}
