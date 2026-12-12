"""Read an uploaded prescription photo in the background (RX-01, RX-02, D-10, D-12).

`start_extraction` runs `run_extraction` as a task that outlives the upload request. The job asks the vision
provider for the cleaned photo, turns the response into cards with the one normaliser (app.samples.cards_from_response),
builds the first confirmation turn with the reducer and saves it, so the page's next GET /api/rx/{id} is the same
read-back-and-confirm flow a sample starts. Nothing here holds a database connection across an await, and nothing
logs the provider response: only codes and statuses.

HARD_TIMEOUT_SECONDS is the user-facing limit, counted from the moment the upload was accepted (created_at on the
app clock) and covering every attempt.

Failure policy (D-18, locked): the 90 s timeout is terminal and is never retried. Every other failure (a fast API
error of any status, a failed or rejected job, no medicines, no brand on any of them, a response shape the
normaliser cannot read) gets exactly one more attempt, a new Document AI job, but only inside what is left of the
same 90 s. A second failure ends the prescription "unreadable"; the timeout ends it "timeout". The page then offers
Retake photo or Type the medicines (D-09).
"""

import asyncio
import logging
from datetime import datetime
from typing import Any

from app.db.connection import connect
from app.db.repo import get_patient
from app.providers.base import VisionTimeout
from app.refdata.loader import get_reference_data
from app.rx import store
from app.rx.extraction import text_of
from app.rx.machine import new_session, start
from app.rx.matcher import BrandMatcher
from app.rx.model import Ctx
from app.rx.ocr import pipeline as ocr_pipeline
from app.samples import MedicineCard, cards_from_response

HARD_TIMEOUT_SECONDS = 90
MAX_ATTEMPTS = 2  # D-18: the first try plus exactly one automatic retry
PROVENANCE_LINE = "Read by Sarvam Document AI from your photo"
MEAL_KEYS = ("breakfast", "lunch", "dinner", "bedtime")

log = logging.getLogger("nadi.rx.vision")

# Strong references so a running extraction is not garbage-collected before it finishes.
_tasks: set[asyncio.Task] = set()


def start_extraction(app_state: Any, rx_id: str) -> asyncio.Task:
    """Schedule run_extraction on the running loop and keep it alive until it is done."""
    task = asyncio.get_running_loop().create_task(run_extraction(app_state, rx_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


def _ctx(app_state: Any, patient: dict) -> Ctx:
    ref = getattr(app_state, "ref", None) or get_reference_data(app_state.settings.nadi_data_dir)
    cached = getattr(app_state, "rx_matcher", None)  # the same one-per-reference cache app/api/rx.py keeps
    if cached is None or cached[0] is not ref:
        cached = (ref, BrandMatcher(ref))
        app_state.rx_matcher = cached
    return Ctx(ref=ref, matcher=cached[1], now=app_state.clock.now(), meals={key: patient[key] for key in MEAL_KEYS})


def _fail(app_state: Any, rx_id: str, code: str) -> None:
    conn = connect(app_state.settings.db_path)
    try:
        moved = store.set_extraction_failed(conn, rx_id, code, app_state.clock.now().isoformat())
    finally:
        conn.close()
    log.info("photo extraction failed: code=%s recorded=%s", code, moved)
    try:  # WR-04: a failed reading is a moment to drop any other photo copy nobody needs, never to break the failure path
        conn = connect(app_state.settings.db_path)
        try:
            store.sweep(conn, app_state.settings, app_state.clock.now())
        finally:
            conn.close()
    except Exception as exc:
        log.warning("photo sweep after a failed reading failed: %s", type(exc).__name__)


def classify_failure(failure: BaseException | None) -> str:
    """D-18: "timeout" (terminal, never retried) or "retry" (one more attempt is allowed).

    `failure` is what the call raised, or None when it returned nothing usable (no medicines, no brand, a shape
    that could not be read). Only VisionTimeout (Document AI's own 90 s wait) and the shared budget running out
    (asyncio.TimeoutError from wait_for) are the timeout.
    """
    if isinstance(failure, VisionTimeout | TimeoutError):
        return "timeout"
    return "retry"


def _reason_for(exc: BaseException) -> str:
    """A short code for the log. Never the message: it could carry what Document AI said."""
    if isinstance(exc, VisionTimeout | TimeoutError):
        return "timeout"
    code = getattr(exc, "code", None)
    if code in ("job_failed", "job_rejected"):
        return code
    status = getattr(exc, "status", None)
    return f"api_error_{status}" if status is not None else type(exc).__name__


def _still_extracting(settings: Any, rx_id: str) -> bool:
    conn = connect(settings.db_path)
    try:
        row = conn.execute("SELECT status FROM prescriptions WHERE id = ?", (store.check_id(rx_id),)).fetchone()
    finally:
        conn.close()
    return row is not None and row["status"] == "extracting"


async def run_extraction(app_state: Any, rx_id: str, *, budget: float | None = None) -> None:
    """Read the stored photo and leave the prescription 'confirming' (with its first turn) or 'failed' (with a code).

    `budget` is the whole user-facing allowance in seconds from the upload (HARD_TIMEOUT_SECONDS unless given; tests
    pass a small one). Never raises.
    """
    try:
        await _run(app_state, rx_id, HARD_TIMEOUT_SECONDS if budget is None else budget)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # a background task has no caller to tell: record the failure instead
        log.warning("photo extraction crashed: %s", type(exc).__name__)
        try:
            _fail(app_state, rx_id, "internal")
        except Exception as inner:
            log.warning("photo extraction could not record its failure: %s", type(inner).__name__)


async def _run(app_state: Any, rx_id: str, budget: float) -> None:
    settings = app_state.settings
    conn = connect(settings.db_path)
    try:
        row = conn.execute("SELECT status, created_at FROM prescriptions WHERE id = ?", (store.check_id(rx_id),)).fetchone()
        patient = get_patient(conn)
    finally:
        conn.close()
    if row is None or row["status"] != "extracting" or patient is None:
        return

    elapsed = (app_state.clock.now() - datetime.fromisoformat(row["created_at"])).total_seconds()
    remaining = budget - elapsed
    if remaining <= 0:
        _fail(app_state, rx_id, "timeout")
        return
    try:
        photo = store.photo_path(settings, rx_id).read_bytes()
    except OSError:
        _fail(app_state, rx_id, "photo_missing")  # abandoned meanwhile: the write is a no-op
        return

    # One mark for every attempt: the time left at the start, held as a monotonic deadline so a retry only gets
    # what the first attempt did not use (the app clock may be frozen or jumped; the wait itself is real time).
    ocr_name = (getattr(settings, "nadi_ocr_engine", "") or "").strip().lower()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + remaining
    cards: list[MedicineCard] = []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        left = deadline - loop.time()
        if left <= 0:
            _fail(app_state, rx_id, "timeout")
            return
        if attempt > 1 and not _still_extracting(settings, rx_id):
            return  # abandoned while the first attempt ran: nobody is waiting for a second one
        failure: BaseException | None = None
        reason = "no_medicines"
        try:
            if ocr_name:  # NADI_OCR_ENGINE: on-device OCR + the deterministic parser, no vision model (default: unchanged)
                ref = getattr(app_state, "ref", None) or get_reference_data(settings.nadi_data_dir)
                response = await asyncio.wait_for(ocr_pipeline.read_prescription(ocr_name, photo, ref), left)
            else:
                response = await asyncio.wait_for(app_state.providers.vision.extract(image_bytes=photo), left)
        except Exception as exc:
            failure = exc
            reason = _reason_for(exc)
        else:
            # Cards with no brand are noise (a header line, a stray row): the caregiver cannot confirm what has no name.
            found = cards_from_response(response)  # never raises; an unknown shape is simply no cards
            cards = [card for card in found if text_of(card.fields["brand"].value)]
            if cards:
                break
            reason = "no_brand" if found else "no_medicines"
        verdict = classify_failure(failure)
        log.info("document ai attempt=%d failed: reason=%s verdict=%s", attempt, reason, verdict)
        if verdict == "timeout":
            _fail(app_state, rx_id, "timeout")  # D-18: terminal, no retry
            return
    else:
        _fail(app_state, rx_id, "unreadable")  # the retry failed too: Retake photo / Type the medicines (D-09)
        return

    ctx = _ctx(app_state, patient)
    session = new_session(
        prescription_id=rx_id,
        lang=patient["language"],
        source="upload",
        sample_id=None,
        provenance_kind="live",
        provenance_line=ocr_pipeline.PROVENANCE_LINE if ocr_name else PROVENANCE_LINE,
        cards=cards,
        ctx=ctx,
    )
    session, _turn = start(session, ctx)
    conn = connect(settings.db_path)
    try:
        saved = store.set_extraction_result(conn, rx_id, session, app_state.clock.now().isoformat())
    finally:
        conn.close()
    log.info("photo extraction done: medicines=%d saved=%s", len(session.medicines), saved)
