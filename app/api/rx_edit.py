"""Typed corrections, add a medicine, remove a medicine (plan 02-06, CONF-03, CONF-06, D-04, D-15).

Same shape as app/api/rx.py: each route opens its own connection, loads the session, applies one
change through the pure reducer, saves with a version check, closes, and only then voices the
lines. Ids are checked before any SQL; a stale screen is 409; invalid typed fields are 422
`{"errors": {field: message}}` and nothing is changed.
"""

from collections.abc import Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api.rx import (
    MEDICINE_ID_RE,
    STALE_MESSAGE,
    _check,
    _open,
    _patient,
    _row,
    build_ctx,
    respond,
)
from app.rx import store
from app.rx.machine import Ctx, EditInvalid, InvalidInput, add_medicine, edit_medicine, remove_medicine
from app.rx.model import RxTurn, Session

router = APIRouter()


class VersionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int


class EditIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Typed values are short; the validator checks each one (brand at most 80 characters).
    fields: dict[str, str] = Field(max_length=12)
    expected_version: int


def _check_medicine(medicine_id: str) -> str:
    if MEDICINE_ID_RE.fullmatch(medicine_id) is None:
        raise HTTPException(status_code=404, detail="medicine not found")
    return medicine_id


async def _change(
    request: Request,
    rx_id: str,
    expected_version: int,
    medicine_id: str | None,
    apply: Callable[[Session, Ctx], tuple[Session, RxTurn]],
    *,
    voiced: bool = True,
) -> RxTurn | JSONResponse:
    conn = _open(request)
    try:
        row = _row(conn, rx_id)
        if row["status"] != "confirming":
            raise HTTPException(status_code=409, detail="This prescription is not being confirmed")
        session = store.load_session(conn, rx_id)
        if session is None or session.version != expected_version:
            raise HTTPException(status_code=409, detail=STALE_MESSAGE)
        if medicine_id is not None and all(med.id != medicine_id for med in session.medicines):
            raise HTTPException(status_code=404, detail="medicine not found")
        ctx = build_ctx(request, _patient(conn))
        try:
            new, turn = apply(session, ctx)
        except EditInvalid as exc:
            return JSONResponse(status_code=422, content={"errors": exc.errors})
        except InvalidInput as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if not store.save_session(conn, rx_id, new, expected_version, ctx.now.isoformat()):
            raise HTTPException(status_code=409, detail=STALE_MESSAGE)
        turn = turn.model_copy(update={"version": expected_version + 1})
    finally:
        conn.close()
    return await respond(request, rx_id, new, turn, ctx, voiced=voiced)


# The three changes as plain functions: the Phase 2 routes below and the chat's "Change something" (plan 02.1-04) share
# them, so the chat gets the same checks and the same 409 and 422 answers; `voiced=False` is the chat (text only, D-02).


async def add_turn(request: Request, rx_id: str, body: VersionIn, *, voiced: bool = True) -> RxTurn | JSONResponse:
    return await _change(request, _check(rx_id), body.expected_version, None, add_medicine, voiced=voiced)


async def edit_turn(
    request: Request, rx_id: str, medicine_id: str, body: EditIn, *, voiced: bool = True
) -> RxTurn | JSONResponse:
    rx_id = _check(rx_id)
    medicine_id = _check_medicine(medicine_id)
    fields = dict(body.fields)
    return await _change(
        request,
        rx_id,
        body.expected_version,
        medicine_id,
        lambda s, ctx: edit_medicine(s, medicine_id, fields, ctx),
        voiced=voiced,
    )


async def remove_turn(
    request: Request, rx_id: str, medicine_id: str, body: VersionIn, *, voiced: bool = True
) -> RxTurn | JSONResponse:
    rx_id = _check(rx_id)
    medicine_id = _check_medicine(medicine_id)
    return await _change(
        request,
        rx_id,
        body.expected_version,
        medicine_id,
        lambda s, ctx: remove_medicine(s, medicine_id, ctx),
        voiced=voiced,
    )


@router.post("/api/rx/{rx_id}/medicines", response_model=None)
async def add(rx_id: str, body: VersionIn, request: Request) -> RxTurn | JSONResponse:
    """Add a medicine the photo missed: an empty card labelled "Added by caregiver", waiting for the form (D-04)."""
    return await add_turn(request, rx_id, body)


@router.post("/api/rx/{rx_id}/medicines/{medicine_id}/edit", response_model=None)
async def edit(rx_id: str, medicine_id: str, body: EditIn, request: Request) -> RxTurn | JSONResponse:
    """A typed correction: validated, applied as a pending edit and read back; it counts only after Correct (D-15)."""
    return await edit_turn(request, rx_id, medicine_id, body)


@router.delete("/api/rx/{rx_id}/medicines/{medicine_id}", response_model=None)
async def remove(rx_id: str, medicine_id: str, body: VersionIn, request: Request) -> RxTurn | JSONResponse:
    """Remove a wrong medicine: it leaves the list and the summary and no row is saved for it."""
    return await remove_turn(request, rx_id, medicine_id, body)
