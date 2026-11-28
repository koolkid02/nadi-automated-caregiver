"""The prescription store: versioned saves, one-transaction finalise, provenance on every row (plan 02-04)."""

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.calls.slots import DEFAULT_MEAL_TIMES
from app.clock import IST
from app.config import Settings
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


# -- the photo copy: validated paths, delete after commit, janitor ---------------------------

SAMPLE_BYTES = b"\xff\xd8\xff sample photo, never to be touched"


@pytest.fixture
def settings(tmp_path):
    data = tmp_path / "data"
    (data / "samples").mkdir(parents=True)
    (data / "samples" / "printed.jpg").write_bytes(SAMPLE_BYTES)
    return Settings(nadi_runtime_dir=tmp_path / "runtime", nadi_data_dir=data, sarvam_api_key="")


def sample_untouched(settings):
    return (settings.nadi_data_dir / "samples" / "printed.jpg").read_bytes() == SAMPLE_BYTES


def put_photo(settings, rx_id, payload=b"photo"):
    path = store.photo_path(settings, rx_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def add_rx(conn, rx_id, status, updated, *, photo=True, patient_id=1):
    conn.execute(
        "INSERT INTO prescriptions (id, patient_id, source, provenance_kind, status, photo_name, created_at, updated_at) "
        "VALUES (?, ?, 'upload', 'live', ?, ?, ?, ?)",
        (rx_id, patient_id, status, f"{rx_id}.jpg" if photo else None, updated.isoformat(), updated.isoformat()),
    )
    conn.commit()


def row(conn, rx_id):
    return conn.execute("SELECT * FROM prescriptions WHERE id = ?", (rx_id,)).fetchone()


def test_photo_path_is_under_uploads_and_named_by_the_validated_id(settings):
    path = store.photo_path(settings, RX)
    assert path == settings.nadi_runtime_dir / "uploads" / f"{RX}.jpg"


@pytest.mark.parametrize("bad", ["../x", "", "A" * 32, "a" * 31, "a" * 33, "../" + "a" * 29, "a" * 28 + ".jpg", "a" * 31 + "/", "a" * 32 + "\n"])
def test_photo_path_refuses_any_id_that_is_not_32_lowercase_hex(settings, bad):
    with pytest.raises(ValueError):
        store.photo_path(settings, bad)


def test_delete_photo_removes_the_copy_stamps_the_row_and_is_a_no_op_after(conn, settings):
    add_rx(conn, RX, "confirming", NOW)
    path = put_photo(settings, RX)
    assert store.delete_photo(conn, settings, RX, NOW_ISO) is True
    assert not path.exists()
    stamped = row(conn, RX)["photo_deleted_at"]
    assert stamped == NOW_ISO
    later = (NOW + timedelta(hours=1)).isoformat()
    assert store.delete_photo(conn, settings, RX, later) is False  # already gone
    assert row(conn, RX)["photo_deleted_at"] == stamped
    assert sample_untouched(settings)


def test_delete_photo_stamps_the_row_even_when_the_file_was_already_missing(conn, settings):
    add_rx(conn, RX, "confirming", NOW)
    assert store.delete_photo(conn, settings, RX, NOW_ISO) is False
    assert row(conn, RX)["photo_deleted_at"] == NOW_ISO


def test_delete_photo_with_a_bad_id_touches_nothing(conn, settings):
    other = put_photo(settings, RX)
    with pytest.raises(ValueError):
        store.delete_photo(conn, settings, "../" + RX[3:], NOW_ISO)
    assert other.exists() and sample_untouched(settings)


def test_the_photo_is_deleted_only_after_the_finalise_commit_leaves_uploads_empty(conn, ctx, settings):
    create(conn, ctx)
    path = put_photo(settings, RX)
    session = confirm_everything(printed_session(ctx), ctx)
    store.finalise(conn, RX, finalise_rows(session, ctx), NOW_ISO)
    assert path.exists()  # finalise itself never unlinks: the caller does, after the commit
    store.delete_photo(conn, settings, RX, NOW_ISO)
    assert list((settings.nadi_runtime_dir / "uploads").iterdir()) == []
    assert row(conn, RX)["status"] == "confirmed" and row(conn, RX)["photo_deleted_at"] == NOW_ISO
    assert sample_untouched(settings)


def test_janitor_marks_extracting_rows_failed_as_interrupted_by_a_restart(conn, settings):
    add_rx(conn, RX, "extracting", NOW - timedelta(minutes=2))
    photo = put_photo(settings, RX)
    counts = store.janitor(conn, settings, NOW)
    found = row(conn, RX)
    assert found["status"] == "failed" and found["extraction_error"] == "interrupted by a restart"
    assert photo.exists()  # kept so the caregiver can retry or retake
    assert counts["failed"] == 1


def test_janitor_abandons_stale_confirming_and_failed_prescriptions_and_deletes_their_photos(conn, settings):
    stale = NOW - timedelta(hours=25)
    first, second = "1" * 32, "2" * 32
    add_rx(conn, first, "confirming", stale)
    add_rx(conn, second, "failed", stale)
    photos = [put_photo(settings, first), put_photo(settings, second)]
    counts = store.janitor(conn, settings, NOW)
    for rx_id in (first, second):
        found = row(conn, rx_id)
        assert found["status"] == "abandoned" and found["photo_deleted_at"] == NOW.isoformat()
    assert not any(p.exists() for p in photos)
    assert counts["abandoned"] == 2


def test_janitor_leaves_a_fresh_confirming_prescription_and_its_photo_alone(conn, settings):
    add_rx(conn, RX, "confirming", NOW - timedelta(hours=23))
    photo = put_photo(settings, RX)
    store.janitor(conn, settings, NOW)
    assert row(conn, RX)["status"] == "confirming" and row(conn, RX)["photo_deleted_at"] is None
    assert photo.exists()


def test_janitor_deletes_orphan_copies_but_not_other_files_and_never_touches_samples(conn, settings):
    add_rx(conn, RX, "confirming", NOW)
    kept = put_photo(settings, RX)
    orphan = put_photo(settings, "c" * 32)
    confirmed_leftover = put_photo(settings, "d" * 32)
    add_rx(conn, "d" * 32, "confirmed", NOW)
    note = settings.nadi_runtime_dir / "uploads" / "notes.txt"
    note.write_text("not ours")
    counts = store.janitor(conn, settings, NOW)
    assert kept.exists() and note.exists()
    assert not orphan.exists() and not confirmed_leftover.exists()
    assert counts["orphans"] == 2
    assert sample_untouched(settings)
    store.janitor(conn, settings, NOW + timedelta(days=3))  # a second, later run is harmless
    assert sample_untouched(settings)


def test_janitor_copes_with_no_uploads_directory(conn, settings):
    assert store.janitor(conn, settings, NOW) == {"failed": 0, "abandoned": 0, "orphans": 0}


def test_active_prescription_is_the_newest_open_one_else_none(conn):
    assert store.active_prescription(conn, 1) is None
    add_rx(conn, "1" * 32, "confirmed", NOW - timedelta(days=2))
    add_rx(conn, "2" * 32, "abandoned", NOW - timedelta(days=1))
    assert store.active_prescription(conn, 1) is None
    add_rx(conn, "3" * 32, "failed", NOW - timedelta(hours=3))
    add_rx(conn, "4" * 32, "confirming", NOW - timedelta(hours=1))
    add_rx(conn, "5" * 32, "superseded", NOW)
    found = store.active_prescription(conn, 1)
    assert found["id"] == "4" * 32 and found["status"] == "confirming"
    assert store.active_prescription(conn, 2) is None


# -- WR-04: the sweep a running app can run, and the shorter limit for a failed reading ---------------------------


def test_sweep_abandons_a_failed_reading_after_thirty_minutes_but_not_before(conn, settings):
    old, recent = "1" * 32, "2" * 32
    add_rx(conn, old, "failed", NOW - timedelta(minutes=31))
    add_rx(conn, recent, "failed", NOW - timedelta(minutes=29))
    photos = {old: put_photo(settings, old), recent: put_photo(settings, recent)}
    counts = store.sweep(conn, settings, NOW)
    assert counts == {"abandoned": 1, "orphans": 0}
    assert row(conn, old)["status"] == "abandoned" and row(conn, old)["photo_deleted_at"] == NOW.isoformat()
    assert not photos[old].exists()
    assert row(conn, recent)["status"] == "failed" and photos[recent].exists()


def test_sweep_keeps_a_confirmation_for_a_day_and_never_touches_a_reading_in_progress(conn, settings):
    reading, confirming, abandoned_later = "1" * 32, "2" * 32, "3" * 32
    add_rx(conn, reading, "extracting", NOW - timedelta(hours=3))
    add_rx(conn, confirming, "confirming", NOW - timedelta(hours=23))
    add_rx(conn, abandoned_later, "confirming", NOW - timedelta(hours=25))
    photos = [put_photo(settings, rx) for rx in (reading, confirming, abandoned_later)]
    counts = store.sweep(conn, settings, NOW)
    assert counts == {"abandoned": 1, "orphans": 0}
    assert row(conn, reading)["status"] == "extracting"  # the janitor's restart rule is not the sweep's
    assert row(conn, confirming)["status"] == "confirming"
    assert [p.exists() for p in photos] == [True, True, False]


def test_sweep_deletes_an_orphan_copy_and_leaves_samples_and_other_files(conn, settings):
    add_rx(conn, RX, "confirming", NOW)
    kept = put_photo(settings, RX)
    orphan = put_photo(settings, "c" * 32)
    note = settings.nadi_runtime_dir / "uploads" / "notes.txt"
    note.write_text("not ours")
    assert store.sweep(conn, settings, NOW) == {"abandoned": 0, "orphans": 1}
    assert kept.exists() and note.exists() and not orphan.exists() and sample_untouched(settings)


def test_the_startup_janitor_still_fails_a_reading_the_restart_interrupted_then_sweeps(conn, settings):
    reading, stale = "1" * 32, "2" * 32
    add_rx(conn, reading, "extracting", NOW - timedelta(minutes=1))
    add_rx(conn, stale, "failed", NOW - timedelta(hours=1))
    for rx in (reading, stale):
        put_photo(settings, rx)
    counts = store.janitor(conn, settings, NOW)
    assert counts == {"failed": 1, "abandoned": 1, "orphans": 0}
    assert row(conn, reading)["status"] == "failed" and store.photo_path(settings, reading).exists()
    assert row(conn, stale)["status"] == "abandoned" and not store.photo_path(settings, stale).exists()
