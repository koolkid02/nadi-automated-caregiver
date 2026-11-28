"""The prescription store: versioned saves, one-transaction finalise, provenance on every row (plan 02-04)."""

import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from app.calls.slots import DEFAULT_MEAL_TIMES
from app.clock import IST
from app.db.connection import connect, init_db
from app.refdata.loader import get_reference_data
from app.rx import store
from app.rx.machine import Ctx, apply_input, finalise_rows, new_session, start
from app.rx.matcher import BrandMatcher
from app.rx.model import Input
from app.samples import load_fixture, normalize_fixture

DATA = Path("data")
NOW = datetime(2026, 11, 28, 15, 0, tzinfo=IST)
NOW_ISO = NOW.isoformat()
RX = "a" * 32


@pytest.fixture(scope="module")
def ctx():
    ref = get_reference_data(DATA)
    return Ctx(ref=ref, matcher=BrandMatcher(ref), now=NOW, meals=dict(DEFAULT_MEAL_TIMES))


@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "nadi.sqlite3"
    init_db(path)
    connection = connect(path)
    connection.execute(
        "INSERT INTO patients (id, name, phone, language, caregiver_name, caregiver_phone, created_at, updated_at) "
        "VALUES (1, 'P', '9000000000', 'en', 'C', '9000000001', ?, ?)",
        (NOW_ISO, NOW_ISO),
    )
    connection.commit()
    yield connection
    connection.close()


def printed_session(ctx, rx_id=RX):
    view = normalize_fixture(load_fixture(DATA, "printed"), "printed")
    return new_session(
        prescription_id=rx_id,
        lang="en",
        source="sample",
        sample_id="printed",
        provenance_kind="hand_written",
        provenance_line=view.provenance.line,
        cards=view.medicines,
        ctx=ctx,
    )


def confirm_everything(session, ctx):
    session, turn = start(session, ctx)
    while turn.awaiting.kind in ("field", "confirm"):
        aw = turn.awaiting
        value = "correct" if aw.kind == "confirm" else ("strength:650" if aw.field == "strength" else aw.options[0].id)
        session, turn = apply_input(session, Input(type="choice", value=value, medicine_id=aw.medicine_id), ctx)
    return session


def create(conn, ctx, rx_id=RX):
    started, _turn = start(printed_session(ctx, rx_id), ctx)
    store.create_prescription(
        conn,
        rx_id=rx_id,
        patient_id=1,
        source="sample",
        sample_id="printed",
        provenance_kind="hand_written",
        session=started,
        photo_name=f"{rx_id}.jpg",
        now_iso=NOW_ISO,
    )
    return started


def test_create_then_load_round_trips_the_session(conn, ctx):
    started = create(conn, ctx)
    loaded = store.load_session(conn, RX)
    assert loaded is not None
    assert loaded.version == 0
    assert loaded.model_dump() == started.model_dump()
    row = conn.execute("SELECT status, provenance_kind FROM prescriptions WHERE id = ?", (RX,)).fetchone()
    assert (row["status"], row["provenance_kind"]) == ("confirming", "hand_written")


def test_save_with_the_right_version_succeeds_and_a_stale_one_returns_false(conn, ctx):
    started = create(conn, ctx)
    moved, _turn = apply_input(started, Input(type="choice", value="strength:650", medicine_id="m1"), ctx)
    assert store.save_session(conn, RX, moved, 0, NOW_ISO) is True
    assert store.save_session(conn, RX, moved, 0, NOW_ISO) is False  # the same version again: a lost race
    loaded = store.load_session(conn, RX)
    assert loaded.version == 1
    assert loaded.awaiting.kind == "confirm"
    assert store.save_session(conn, RX, loaded, 1, NOW_ISO) is True


def test_ids_are_validated_before_any_sql(conn, ctx):
    for bad in ("../x", "", "A" * 32, "a" * 31, "a" * 33, "a" * 31 + "'"):
        with pytest.raises(ValueError):
            store.load_session(conn, bad)
        with pytest.raises(ValueError):
            store.finalise(conn, bad, [], NOW_ISO)


def test_finalise_saves_three_medicines_all_labelled_hand_written(conn, ctx):
    create(conn, ctx)
    session = confirm_everything(printed_session(ctx), ctx)
    store.finalise(conn, RX, finalise_rows(session, ctx), NOW_ISO)
    rows = conn.execute("SELECT * FROM medicines WHERE prescription_id = ? ORDER BY position", (RX,)).fetchall()
    assert [r["brand"] for r in rows] == ["Dolo 650", "Pan 40", "Combiflam"]
    assert {r["provenance_kind"] for r in rows} == {"hand_written"}
    assert rows[2]["slots_json"] == "[]" and rows[2]["is_sos"] == 1
    assert rows[0]["start_date"] == "2026-11-28" and rows[0]["end_date"] == "2026-12-02"
    assert all(r["active"] == 1 and r["patient_id"] == 1 for r in rows)
    status = conn.execute("SELECT status, confirmed_at FROM prescriptions WHERE id = ?", (RX,)).fetchone()
    assert status["status"] == "confirmed" and status["confirmed_at"] == NOW_ISO


def test_a_second_finalise_is_refused_and_adds_no_rows(conn, ctx):
    create(conn, ctx)
    session = confirm_everything(printed_session(ctx), ctx)
    rows = finalise_rows(session, ctx)
    store.finalise(conn, RX, rows, NOW_ISO)
    with pytest.raises(store.RxStoreError):
        store.finalise(conn, RX, rows, NOW_ISO)
    assert conn.execute("SELECT COUNT(*) FROM medicines").fetchone()[0] == 3


def test_finalise_supersedes_the_earlier_confirmed_prescription(conn, ctx):
    first, second = "a" * 32, "b" * 32
    create(conn, ctx, first)
    done = confirm_everything(printed_session(ctx, first), ctx)
    store.finalise(conn, first, finalise_rows(done, ctx), NOW_ISO)
    create(conn, ctx, second)
    done2 = confirm_everything(printed_session(ctx, second), ctx)
    store.finalise(conn, second, finalise_rows(done2, ctx), NOW_ISO)
    states = dict(conn.execute("SELECT id, status FROM prescriptions").fetchall())
    assert states == {first: "superseded", second: "confirmed"}
    active = conn.execute("SELECT DISTINCT prescription_id FROM medicines WHERE active = 1").fetchall()
    assert [r[0] for r in active] == [second]


def test_a_failed_finalise_rolls_back_everything(conn, ctx):
    create(conn, ctx)
    session = confirm_everything(printed_session(ctx), ctx)
    rows = finalise_rows(session, ctx)
    rows[2] = {**rows[2], "origin": "not-a-valid-origin"}  # the CHECK constraint fails on the third insert
    with pytest.raises(sqlite3.IntegrityError):
        store.finalise(conn, RX, rows, NOW_ISO)
    assert conn.execute("SELECT COUNT(*) FROM medicines").fetchone()[0] == 0
    assert conn.execute("SELECT status FROM prescriptions WHERE id = ?", (RX,)).fetchone()[0] == "confirming"
