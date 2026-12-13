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


def test_the_file_is_rotated_near_two_megabytes(tmp_path, monkeypatch):
    monkeypatch.setenv("NADI_DEBUG_TRACE", "1")
    (tmp_path / debug_trace.FILE_NAME).write_text("x" * (debug_trace.MAX_BYTES + 10), encoding="utf-8")
    debug_trace.trace("after", tmp_path, transcript="hi")
    assert (tmp_path / (debug_trace.FILE_NAME + ".1")).exists()
    assert len((tmp_path / debug_trace.FILE_NAME).read_text(encoding="utf-8").splitlines()) == 1


def test_the_writer_never_raises(tmp_path, monkeypatch):
    monkeypatch.setenv("NADI_DEBUG_TRACE", "1")
    blocker = tmp_path / "file"
    blocker.write_text("not a directory")
    debug_trace.trace("x", blocker / "sub", transcript="hi")  # cannot create the directory: swallowed
    debug_trace.note(heard="x")  # outside a request: a no-op
    debug_trace.finish(tmp_path)
    assert debug_trace.recent(blocker / "sub") == []


def test_the_viewer_is_a_404_when_off_and_lists_turns_when_on(client, monkeypatch):
    monkeypatch.delenv("NADI_DEBUG_TRACE", raising=False)
    assert client.get("/debug/trace").status_code == 404
    assert client.get("/api/debug/trace").status_code == 404
    monkeypatch.setenv("NADI_DEBUG_TRACE", "1")
    assert client.get("/debug/trace").status_code == 200
    assert client.get("/api/debug/trace?limit=5").json() == {"records": []}


def test_an_inbound_call_writes_a_readable_turn_record(client, monkeypatch):
    from tests.test_inbound_call import dial, setup, talk

    monkeypatch.setenv("NADI_DEBUG_TRACE", "1")
    setup(client)
    call_id = dial(client)["call_id"]
    talk(client, call_id, text="I have a headache")
    talk(client, call_id, text="blah blah")
    turns = [r for r in client.get("/api/debug/trace?limit=10").json()["records"] if r["kind"] == "turn"]
    assert len(turns) == 2
    unclear, symptom = turns  # newest first
    assert symptom["call_id"] == call_id and symptom["call_kind"] == "inbound" and symptom["heard"] == "I have a headache"
    assert symptom["readings"]["symptom_tier"] == "notify" and symptom["readings"]["symptom_ids"]
    assert symptom["said"] and any(e["type"] == "alert.created" for e in symptom["events"])
    assert unclear["decision"] == "unclear" and unclear["readings"]["health_related"] is False and not unclear["events"]
    assert "catch that" in unclear["said"][0]["text"]
