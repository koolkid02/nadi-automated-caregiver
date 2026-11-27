from datetime import datetime, timedelta, timezone

import pytest

from app.clock import IST, Clock, format_ist, format_offset
from app.db.connection import init_db


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "clock.sqlite3"
    init_db(path)
    return path


def test_jump_to_moves_now_and_a_new_clock_on_the_same_db_agrees(db_path):
    target = datetime.now(timezone.utc) + timedelta(hours=3, minutes=12)
    clock = Clock(db_path=db_path)
    clock.jump_to(target)

    assert abs((clock.now() - target).total_seconds()) < 2
    reopened = Clock(db_path=db_path)  # what a container restart does
    assert reopened.offset_seconds == pytest.approx(clock.offset_seconds)
    assert abs((reopened.now() - target).total_seconds()) < 2


def test_reset_returns_to_real_time_and_is_persisted(db_path):
    clock = Clock(db_path=db_path)
    clock.jump_to(datetime.now(timezone.utc) + timedelta(hours=5))
    clock.reset()

    assert clock.offset_seconds == 0
    assert Clock(db_path=db_path).offset_seconds == 0


def test_clock_without_a_database_still_works_and_persists_nothing():
    clock = Clock()
    clock.jump_to(datetime.now(timezone.utc) + timedelta(hours=1))
    assert clock.offset_seconds > 3000
    assert Clock().offset_seconds == 0


def test_clock_on_a_database_without_the_table_starts_at_zero(tmp_path):
    assert Clock(db_path=tmp_path / "empty.sqlite3").offset_seconds == 0


def test_format_offset():
    assert format_offset(11520) == "+3h 12m"
    assert format_offset(0) == ""
    assert format_offset(45 * 60) == "+45m"
    assert format_offset(3600) == "+1h"
    assert format_offset(26 * 3600 + 5 * 60) == "+1d 2h 5m"
    assert format_offset(10) == "+<1m"


def test_format_ist_converts_from_utc():
    # 2026-11-27 is a Friday; 07:59 UTC is 13:29 IST.
    assert format_ist(datetime(2026, 11, 27, 7, 59, tzinfo=timezone.utc)) == "Fri 13:29 IST"
    assert format_ist(datetime(2026, 11, 27, 13, 29, tzinfo=IST)) == "Fri 13:29 IST"
