"""Read an uploaded prescription photo in the background (RX-01, RX-02, D-10, D-12).

`start_extraction` runs `run_extraction` as a task that outlives the upload request. The job asks the vision
provider for the cleaned photo, turns the response into cards with the one normaliser (app.samples.cards_from_response),
builds the first confirmation turn with the reducer and saves it, so the page's next GET /api/rx/{id} is the same
read-back-and-confirm flow a sample starts. Nothing here holds a database connection across an await, and nothing
logs the provider response: only codes and statuses.

HARD_TIMEOUT_SECONDS is the user-facing limit, counted from the moment the upload was accepted (created_at on the
app clock) and covering every attempt. The failure policy beyond "any failure ends failed" (D-18) is plan 02-12.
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
from app.samples import cards_from_response

HARD_TIMEOUT_SECONDS = 90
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

    try:
        response = await asyncio.wait_for(app_state.providers.vision.extract(image_bytes=photo), remaining)
    except (TimeoutError, VisionTimeout):
        _fail(app_state, rx_id, "timeout")
        return
    except Exception as exc:
        status = getattr(exc, "status", None)
        code = getattr(exc, "code", None)
        log.warning("document ai call failed: %s status=%s code=%s", type(exc).__name__, status, code)
        _fail(app_state, rx_id, "provider_error")
        return

    # Cards with no brand are noise (a header line, a stray row): the caregiver cannot confirm what has no name.
    cards = [card for card in cards_from_response(response) if text_of(card.fields["brand"].value)]
    if not cards:
        _fail(app_state, rx_id, "unreadable")
        return

    ctx = _ctx(app_state, patient)
    session = new_session(
        prescription_id=rx_id,
        lang=patient["language"],
        source="upload",
        sample_id=None,
        provenance_kind="live",
        provenance_line=PROVENANCE_LINE,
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
