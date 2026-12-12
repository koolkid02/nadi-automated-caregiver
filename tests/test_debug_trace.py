"""NADI_DEBUG_TRACE: off by default, writes a dev-only file when on, never touches the database."""

import json

from app import debug_trace
from app.calls.spoken_time import parse_meal_time
from app.refdata.loader import get_reference_data

LEX = get_reference_data("data").lexicon


def test_off_by_default_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv("NADI_DEBUG_TRACE", raising=False)
    debug_trace.trace("x", tmp_path, transcript="hello")
    assert not (tmp_path / debug_trace.FILE_NAME).exists()


def test_on_writes_one_json_line(tmp_path, monkeypatch):
    monkeypatch.setenv("NADI_DEBUG_TRACE", "1")
    debug_trace.trace("setup_meal", tmp_path, transcript="aath baje", parsed="08:00", rejected=None)
    rows = [json.loads(l) for l in (tmp_path / debug_trace.FILE_NAME).read_text(encoding="utf-8").splitlines()]
    assert rows[0]["kind"] == "setup_meal" and rows[0]["transcript"] == "aath baje"


def test_meal_time_says_why_it_refused():
    why: list[str] = []
    assert parse_meal_time("not 8", "breakfast", LEX, why) is None and why == ["negation_word"]
    why = []
    assert parse_meal_time("8", "breakfast", LEX, why) == "08:00" and why == []
