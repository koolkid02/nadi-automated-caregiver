"""The prescription confirmation routes (plan 02-05): start from a sample, answer, confirm, the photo copy.

The reducer in app.rx.machine is pure; this module is the thin shell around it. Each request
opens its own connection, loads the session, applies one input, saves with a version check and
closes the connection. Only then are the spoken lines voiced (never an await inside a
transaction). Every id is checked before any SQL or file path uses it (threat T-02-11), the
photo copy is deleted only after the commit that makes it unnecessary (T-02-12), and
data/samples is only ever read.
"""

import asyncio
import logging
import shutil
import sqlite3
import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict

from app.calls.turns import Say
from app.db.connection import connect
from app.db.repo import get_patient
from app.refdata.loader import ReferenceData, get_reference_data, phrase
from app.rx import store
from app.rx.machine import Ctx, FinaliseError, InvalidInput, apply_input, finalise_rows, new_session, next_turn, start
from app.rx.machine import view as machine_view
from app.rx.matcher import BrandMatcher
from app.rx.model import Awaiting, Input, RxTurn, Session
from app.rx.readback import line
from app.samples import UnknownSampleError, image_path, load_fixture, normalize_fixture, sample_label

log = logging.getLogger("nadi")

router = APIRouter()

MEAL_KEYS = ("breakfast", "lunch", "dinner", "bedtime")
MISSING_MESSAGE = "Recorded output not available yet — run the Document AI probe"
UNREADABLE_MESSAGE = "The recorded fixture file could not be read"
NEEDS_PROFILE = "Save the patient profile first"


# -- helpers -----------------------------------------------------------------------------


def _open(request: Request) -> sqlite3.Connection:
    return connect(request.app.state.settings.db_path)


def _ref(request: Request) -> ReferenceData:
    state = request.app.state
    ref = getattr(state, "ref", None)
    return ref if ref is not None else get_reference_data(state.settings.nadi_data_dir)


def _matcher(request: Request, ref: ReferenceData) -> BrandMatcher:
    """One matcher per loaded reference data, built on first use (it indexes every drugs.csv row)."""
    state = request.app.state
    cached = getattr(state, "rx_matcher", None)
    if cached is None or cached[0] is not ref:
        cached = (ref, BrandMatcher(ref))
        state.rx_matcher = cached
    return cached[1]


def build_ctx(request: Request, patient: dict) -> Ctx:
    """Reference data, matcher, the app clock's now and the profile's meal times."""
    ref = _ref(request)
    meals = {key: patient[key] for key in MEAL_KEYS}
    return Ctx(ref=ref, matcher=_matcher(request, ref), now=request.app.state.clock.now(), meals=meals)


def _check(rx_id: str) -> str:
    """The id unchanged if it is a valid prescription id, else a 404 before any SQL or path."""
    try:
        return store.check_id(rx_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="prescription not found") from None


def _row(conn: sqlite3.Connection, rx_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM prescriptions WHERE id = ?", (rx_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="prescription not found")
    return row


def _patient(conn: sqlite3.Connection) -> dict:
    patient = get_patient(conn)
    if patient is None:
        raise HTTPException(status_code=409, detail=NEEDS_PROFILE)
    return patient


def _has_photo(request: Request, rx_id: str) -> bool:
    return store.photo_path(request.app.state.settings, rx_id).is_file()


def _decorate(request: Request, rx_id: str, session: Session, turn: RxTurn, ctx: Ctx) -> RxTurn:
    """Add what the screen needs beyond the reducer's view: the label line, the photo, ingredients and origin per card."""
    view = dict(turn.view)
    view["provenance_line"] = session.provenance_line
    view["photo_url"] = f"/api/rx/{rx_id}/photo" if _has_photo(request, rx_id) else None
    cant_find = phrase(ctx.ref, session.lang, "rb_unmatched")
    cards = []
    for card in view["medicines"]:
        card = dict(card)
        if card["ingredients"]:
            card["ingredients_line"] = " + ".join(card["ingredients"])
        else:
            card["ingredients_line"] = cant_find if card["match_tier"] == "none" else ""
        card["origin_label"] = "Added by you" if card["source"] == "caregiver" else "From the prescription"
        cards.append(card)
    view["medicines"] = cards
    return turn.model_copy(update={"view": view})


async def _voice(request: Request, says: list[Say]) -> None:
    """Fill every Say.audio_url from the TTS provider (committed or cached Bulbul audio, else None)."""
    if not says:
        return
    tts = request.app.state.providers.tts
    urls = await asyncio.gather(*(tts.audio_url(s.text, s.lang) for s in says), return_exceptions=True)
    for say, url in zip(says, urls, strict=True):
        if isinstance(url, BaseException):
            log.warning("tts audio_url failed: %s", type(url).__name__)  # the caption and browser voice still work
            say.audio_url = None
        else:
            say.audio_url = url


async def respond(request: Request, rx_id: str, session: Session, turn: RxTurn, ctx: Ctx) -> RxTurn:
    """Decorate the turn and voice its lines. Call only after the database connection is closed."""
    out = _decorate(request, rx_id, session, turn, ctx)
    await _voice(request, out.say)
    return out


def _no_session_view(request: Request, rx_id: str, row: sqlite3.Row) -> dict:
    """A prescription without a session (still extracting, failed, abandoned, superseded): status and photo only."""
    return {
        "prescription_id": rx_id,
        "version": row["version"],
        "status": row["status"],
        "lang": None,
        "say": [],
        "awaiting": None,
        "view": {
            "photo_url": f"/api/rx/{rx_id}/photo" if _has_photo(request, rx_id) else None,
            "error": row["extraction_error"],
        },
    }


def _done_turn(session: Session, ctx: Ctx, version: int) -> RxTurn:
    """The turn after the schedule is saved: Nadi says it is saved, nothing more is awaited."""
    done = session.model_copy(update={"awaiting": Awaiting(kind="done"), "cursor": None})
    return RxTurn(
        prescription_id=session.prescription_id,
        version=version,
        status="done",
        lang=session.lang,
        say=[line("rx_saved", session.lang, ctx)],
        awaiting=done.awaiting,
        view=machine_view(done, ctx),
    )


# -- start from a sample -------------------------------------------------------------------


@router.post("/api/rx/sample/{sample_id}")
async def start_from_sample(sample_id: str, request: Request) -> RxTurn:
    state = request.app.state
    data_dir = state.settings.nadi_data_dir
    try:
        sample_label(sample_id)  # the allowlist, before any path is built
        fixture = load_fixture(data_dir, sample_id)
    except UnknownSampleError:
        raise HTTPException(status_code=404, detail="unknown sample") from None
    except ValueError:
        raise HTTPException(status_code=409, detail=UNREADABLE_MESSAGE) from None
    if fixture is None:
        raise HTTPException(status_code=409, detail=MISSING_MESSAGE)
    sample = normalize_fixture(fixture, sample_id)
    if sample.status != "ok" or sample.provenance is None:
        raise HTTPException(status_code=409, detail=sample.message or "Nothing to read in this sample")

    rx_id = uuid.uuid4().hex
    photo_dest = store.photo_path(state.settings, rx_id)
    conn = _open(request)
    copied = False
    try:
        patient = _patient(conn)
        ctx = build_ctx(request, patient)
        session = new_session(
            prescription_id=rx_id,
            lang=patient["language"],
            source="sample",
            sample_id=sample_id,
            provenance_kind="recorded" if sample.provenance.kind == "recorded" else "hand_written",
            provenance_line=sample.provenance.line,
            cards=sample.medicines,
            ctx=ctx,
        )
        session, turn = start(session, ctx)
        source_photo = image_path(data_dir, sample_id)
        if source_photo.is_file():
            photo_dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source_photo, photo_dest)  # a copy: data/samples is only ever read
            copied = True
        store.create_prescription(
            conn,
            rx_id=rx_id,
            patient_id=1,
            source="sample",
            sample_id=sample_id,
            provenance_kind=session.provenance_kind,
            session=session,
            photo_name=photo_dest.name if copied else None,
            now_iso=ctx.now.isoformat(),
        )
    except BaseException:
        if copied:
            photo_dest.unlink(missing_ok=True)
        raise
    finally:
        conn.close()
    return await respond(request, rx_id, session, turn, ctx)


# -- read the current turn -----------------------------------------------------------------


async def _current(request: Request, rx_id: str) -> RxTurn | dict:
    conn = _open(request)
    try:
        row = _row(conn, rx_id)
        session = store.load_session(conn, rx_id)
        patient = get_patient(conn)
    finally:
        conn.close()
    if session is None or patient is None or row["status"] not in ("confirming", "confirmed"):
        return _no_session_view(request, rx_id, row)
    ctx = build_ctx(request, patient)
    if row["status"] == "confirmed":
        return await respond(request, rx_id, session, _done_turn(session, ctx, row["version"]), ctx)
    return await respond(request, rx_id, session, next_turn(session, ctx), ctx)


@router.get("/api/rx/{rx_id}", response_model=None)
async def get_rx(rx_id: str, request: Request) -> RxTurn | dict:
    return await _current(request, _check(rx_id))


# -- answer and confirm ------------------------------------------------------------------


class AnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["choice", "intent", "text"]
    value: str | None = None
    medicine_id: str | None = None
    expected_version: int


class ConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int


@router.post("/api/rx/{rx_id}/answer")
async def answer(rx_id: str, body: AnswerIn, request: Request) -> RxTurn:
    rx_id = _check(rx_id)
    conn = _open(request)
    try:
        row = _row(conn, rx_id)
        if row["status"] != "confirming":
            raise HTTPException(status_code=409, detail="This prescription is not being confirmed")
        session = store.load_session(conn, rx_id)
        if session is None or session.version != body.expected_version:
            raise HTTPException(status_code=409, detail="This screen is out of date — reload to continue")
        ctx = build_ctx(request, _patient(conn))
        inp = Input(
            type=body.type,
            value=body.value,
            medicine_id=body.medicine_id,
            source="text" if body.type == "text" else "tap",
        )
        try:
            new, turn = apply_input(session, inp, ctx)
        except InvalidInput as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if not store.save_session(conn, rx_id, new, body.expected_version, ctx.now.isoformat()):
            raise HTTPException(status_code=409, detail="This screen is out of date — reload to continue")
        turn = turn.model_copy(update={"version": body.expected_version + 1})
    finally:
        conn.close()
    return await respond(request, rx_id, new, turn, ctx)


@router.post("/api/rx/{rx_id}/confirm")
async def confirm(rx_id: str, body: ConfirmIn, request: Request) -> RxTurn:
    """Save the schedule: rows first (one transaction), then the event, then the photo copy is deleted."""
    rx_id = _check(rx_id)
    state = request.app.state
    conn = _open(request)
    try:
        row = _row(conn, rx_id)
        if row["status"] != "confirming":
            raise HTTPException(status_code=409, detail="This prescription is not being confirmed")
        session = store.load_session(conn, rx_id)
        if session is None or session.version != body.expected_version:
            raise HTTPException(status_code=409, detail="This screen is out of date — reload to continue")
        if session.awaiting.kind != "summary":
            raise HTTPException(status_code=409, detail="Finish reading every medicine before confirming")
        ctx = build_ctx(request, _patient(conn))
        try:
            rows = finalise_rows(session, ctx)
            store.finalise(conn, rx_id, rows, ctx.now.isoformat())  # commits
        except (FinaliseError, store.RxStoreError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        state.bus.publish("schedule.changed", {"prescription_id": rx_id})
        try:
            store.delete_photo(conn, state.settings, rx_id, ctx.now.isoformat())  # commit first, unlink second
        except OSError as exc:
            # The janitor sweeps any file no open prescription references, so a failed unlink is retried at startup.
            log.warning("photo copy not deleted after confirm: %s", type(exc).__name__)
        version = conn.execute("SELECT version FROM prescriptions WHERE id = ?", (rx_id,)).fetchone()["version"]
    finally:
        conn.close()
    return await respond(request, rx_id, session, _done_turn(session, ctx, version), ctx)


# -- the photo copy ----------------------------------------------------------------------


@router.get("/api/rx/{rx_id}/photo")
def photo(rx_id: str, request: Request) -> FileResponse:
    rx_id = _check(rx_id)
    path = store.photo_path(request.app.state.settings, rx_id)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="no photo")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
