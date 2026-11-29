"""The not-agreed half of the setup call: a No (D-P6, plan 03-04), Not now and a call nobody took save nothing, stop
nothing, raise no alert and offer Call again; a stop the patient asked for on a dose call is what stops calls, and the
demo Reset clears it.

Same harness as the tracer (tests/test_setup_flow.py): demo mode, the app clock at Sat 28 Nov 2026 15:00 IST, a saved
profile with call consent, everything tapped, no provider called.
"""

import asyncio
import json
import re
from datetime import timedelta
from pathlib import Path

import pytest

from app.calls.bus import EventBus
from app.calls.orchestrator import tick
from app.db.connection import connect, init_db
from app.db.repo import (
    add_alert,
    calls_stopped,
    clear_calls_stopped,
    recent_alerts,
    stop_calls,
    upsert_patient,
)
from tests.test_setup_flow import calls_rows, open_chat_client, reply, tap, to_summary
from tests.test_tick import LUNCH, _patient

NAME = "Test Patient"
STOP_ALERT = f"{NAME} asked Nadi to stop calling. Nadi will not call until the demo is reset."
STOPPED_LINE = f"{NAME} asked Nadi to stop calling, so Nadi will not call. Nothing is saved."
STOPPED_HINT = "Calls are stopped: the patient asked Nadi to stop calling."
TIMES = ("time:08:00", "time:13:30", "time:20:30", "time:22:00")


def drain(queue):
    events = []
    while not queue.empty():
        events.append(queue.get_nowait())
    return events


def db(client):
    return connect(client.app.state.settings.db_path)


def scalar(client, sql, *args):
    conn = db(client)
    try:
        return conn.execute(sql, args).fetchone()[0]
    finally:
        conn.close()


def answer_call(client, chat):
    """Answer the ringing setup call of this chat; returns (call_id, the opening turn)."""
    call_id = chat["call"]["call_id"]
    opened = client.post(f"/api/calls/{call_id}/answer")
    assert opened.status_code == 200, opened.text
    return call_id, opened.json()


def walk_to_plan(client, call_id, turn):
    """Yes, then the four suggested meal times: the call is now at the plan question."""
    for option in ("yes", *TIMES):
        res = reply(client, call_id, option, turn["version"])
        assert res.status_code == 200, res.text
        turn = res.json()
    return turn


def agree(client):
    """A whole setup that ends in Yes; returns the prescription id."""
    chat = to_summary(client)
    call_id, turn = answer_call(client, chat)
    turn = walk_to_plan(client, call_id, turn)
    done = reply(client, call_id, "yes", turn["version"])
    assert done.status_code == 200 and done.json()["ended"] is True
    return chat["prescription_id"]


def patient_meals(client):
    conn = db(client)
    try:
        return tuple(conn.execute("SELECT breakfast, lunch, dinner, bedtime FROM patients WHERE id = 1").fetchone())
    finally:
        conn.close()


def jump(client, **delta):
    clock = client.app.state.clock
    clock.jump_to(clock.now() + timedelta(**delta))


def photo_file(rx_env, rx_id) -> Path:
    return rx_env.nadi_runtime_dir / "uploads" / f"{rx_id}.jpg"


# -- No (D-P6: the same as Not now) -------------------------------------------------------------


def patient_stops(client):
    """What a "stop calling me" on a dose call writes (plan 03-02): the stop flag and the caregiver's alert."""
    conn = db(client)
    try:
        now_iso = client.app.state.clock.now().isoformat(timespec="microseconds")
        stop_calls(conn, "patient_stop", None, now_iso)
        add_alert(conn, "stop_calls", STOP_ALERT, now_iso)
        conn.commit()
    finally:
        conn.close()


def assert_not_now_effects(client, rx_env, rx_id, call_id, queue, meals_before):
    assert calls_rows(client) == [{"id": call_id, "kind": "setup", "state": "ended", "outcome": "not_now"}]
    assert scalar(client, "SELECT outcome FROM setup_calls WHERE call_id = ?", call_id) == "not_now"
    # No stop flag, no alert, the prescription still confirming with its photo, nothing saved (D-P6).
    assert_nothing_saved(client, rx_env, rx_id, meals_before)
    types = [e["type"] for e in drain(queue)]
    assert {"setup.changed", "call.ended"} <= set(types) and "alert.created" not in types


def assert_calls_not_stopped(client):
    conn = db(client)
    try:
        assert calls_stopped(conn) is None and recent_alerts(conn, 5) == []
    finally:
        conn.close()
    assert status(client)["calls_stopped"] is False and status(client)["alert"] is None


def test_a_no_at_the_agreement_question_is_not_now(rx_open, rx_env):
    client = open_chat_client(rx_open)
    queue = client.app.state.bus.subscribe()
    meals_before = patient_meals(client)
    chat = to_summary(client)
    rx_id = chat["prescription_id"]
    call_id, _ = answer_call(client, chat)
    drain(queue)

    res = reply(client, call_id, "no", 0)
    assert res.status_code == 200 and res.json()["ended"] is True
    assert [s["phrase_id"] for s in res.json()["say"]] == ["setup_not_now"]
    assert res.json()["say"][0]["text"] == "Okay, I'll call you another time. Goodbye."
    assert_not_now_effects(client, rx_env, rx_id, call_id, queue, meals_before)
    assert_calls_not_stopped(client)

    state = client.get("/api/chat/state").json()
    assert state["stage"] == "not_now"
    assert [(r["kind"], r["label"]) for r in state["quick_replies"]] == [("call", "Call again")]
    assert state["messages"][-1]["text"] == f"{NAME} asked to be called another time. Nothing is saved."
    assert client.get("/api/phone/state").json() == {"call": None}

    # Next slot still rings what it rang before: nothing is stopped.
    travel = client.post("/api/demo/time-travel").json()
    assert travel["rang"] is True and travel["hint"] is None


def test_a_no_at_the_plan_is_not_now(rx_open, rx_env):
    client = open_chat_client(rx_open)
    queue = client.app.state.bus.subscribe()
    meals_before = patient_meals(client)
    chat = to_summary(client)
    rx_id = chat["prescription_id"]
    call_id, turn = answer_call(client, chat)
    turn = walk_to_plan(client, call_id, turn)
    assert client.get(f"/api/rx/{rx_id}/photo").status_code == 200  # nothing saved before the answer
    drain(queue)

    res = reply(client, call_id, "no", turn["version"])
    assert res.status_code == 200 and [s["phrase_id"] for s in res.json()["say"]] == ["setup_not_now"]
    assert_not_now_effects(client, rx_env, rx_id, call_id, queue, meals_before)
    assert_calls_not_stopped(client)
    assert client.get("/api/chat/state").json()["stage"] == "not_now"
    assert client.get(f"/api/rx/{rx_id}/photo").status_code == 200  # the photo is kept for the next call


def test_after_a_no_the_next_setup_call_can_be_placed_and_agreed(rx_open):
    client = open_chat_client(rx_open)
    chat = to_summary(client)
    call_id, _ = answer_call(client, chat)
    assert reply(client, call_id, "no", 0).status_code == 200
    placed = call_again(client, client.get("/api/chat/state").json())
    assert placed["call"]["placed"] is True
    second, turn = answer_call(client, placed)
    turn = walk_to_plan(client, second, turn)
    done = reply(client, second, "yes", turn["version"])
    assert done.status_code == 200 and done.json()["ended"] is True
    assert status(client)["status"] == "agreed"


def test_while_calls_are_stopped_nothing_can_be_placed_and_nothing_rings(rx_open):
    client = open_chat_client(rx_open)
    patient_stops(client)  # the patient said "stop calling me" on a dose call

    # A new prescription in the chat reaches the summary but no call is placed.
    again = to_summary(client)
    assert again["call"] == {"placed": False, "call_id": None, "reason": "calls_stopped"}
    assert again["stage"] == "stopped" and again["quick_replies"] == []
    assert again["messages"][-1]["text"] == STOPPED_LINE
    asked = client.post(f"/api/chat/{again['prescription_id']}/call").json()
    assert asked["call"]["placed"] is False and asked["call"]["reason"] == "calls_stopped" and asked["stage"] == "stopped"
    assert calls_rows(client) == []

    # Time travel runs the real tick at the next slot with consent on: no ring, no row, and it says why.
    travel = client.post("/api/demo/time-travel").json()
    assert travel["rang"] is False and travel["call_id"] is None
    assert travel["hint"] == STOPPED_HINT
    assert calls_rows(client) == [] and client.get("/api/phone/state").json() == {"call": None}


@pytest.fixture
def tick_db(tmp_path):
    path = tmp_path / "tick.sqlite3"
    init_db(path)
    conn = connect(path)
    try:
        upsert_patient(conn, _patient(consent_calls=True), "2026-11-28T00:00:00+00:00")
    finally:
        conn.close()
    return path


def test_tick_returns_calls_stopped_before_any_slot_logic_at_a_due_slot(tick_db):
    conn = connect(tick_db)
    try:
        stop_calls(conn, "patient_stop", None, "2026-11-28T00:00:00+00:00")
        conn.commit()
    finally:
        conn.close()
    result = asyncio.run(tick(db_path=tick_db, bus=EventBus(), now=LUNCH + timedelta(seconds=1)))
    assert (result.rang, result.call_id, result.reason) == (False, None, "calls_stopped")
    conn = connect(tick_db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM calls").fetchone()[0] == 0
        clear_calls_stopped(conn)
        conn.commit()
    finally:
        conn.close()
    again = asyncio.run(tick(db_path=tick_db, bus=EventBus(), now=LUNCH + timedelta(seconds=1)))
    assert again.rang is True and again.reason == "rang"


def test_an_unreadable_stop_flag_still_means_stopped(tick_db):
    conn = connect(tick_db)
    try:
        conn.execute("INSERT INTO app_state (key, value) VALUES ('calls_stopped', 'not json')")
        conn.commit()
        assert calls_stopped(conn) is not None
    finally:
        conn.close()
    result = asyncio.run(tick(db_path=tick_db, bus=EventBus(), now=LUNCH + timedelta(seconds=1)))
    assert result.reason == "calls_stopped" and result.rang is False


def test_stop_calls_and_alerts_do_not_commit_for_the_caller(tick_db):
    conn = connect(tick_db)
    try:
        stop_calls(conn, "patient_stop", "abc", "2026-11-28T00:00:00+00:00")
        add_alert(conn, "stop_calls", "m", "2026-11-28T00:00:00+00:00")
        conn.rollback()
        assert calls_stopped(conn) is None and recent_alerts(conn, 5) == []
    finally:
        conn.close()


# -- Not now, no answer, abandoned ------------------------------------------------------------------


def assert_nothing_saved(client, rx_env, rx_id, meals_before):
    assert scalar(client, "SELECT status FROM prescriptions WHERE id = ?", rx_id) == "confirming"
    assert scalar(client, "SELECT COUNT(*) FROM medicines") == 0
    assert patient_meals(client) == meals_before
    assert photo_file(rx_env, rx_id).is_file()
    conn = db(client)
    try:
        assert calls_stopped(conn) is None and recent_alerts(conn, 5) == []
    finally:
        conn.close()


def call_again(client, chat):
    reply_ = next(r for r in chat["quick_replies"] if r["kind"] == "call")
    assert reply_["label"] == "Call again"
    res = client.post(f"/api/chat/{chat['prescription_id']}/call")
    assert res.status_code == 200, res.text
    return res.json()


@pytest.mark.parametrize("at_plan", [False, True])
def test_not_now_saves_nothing_and_offers_call_again(rx_open, rx_env, at_plan):
    client = open_chat_client(rx_open)
    meals_before = patient_meals(client)
    chat = to_summary(client)
    rx_id = chat["prescription_id"]
    call_id, turn = answer_call(client, chat)
    if at_plan:
        turn = walk_to_plan(client, call_id, turn)
    res = reply(client, call_id, "not_now", turn["version"])
    assert res.status_code == 200 and res.json()["ended"] is True
    assert [s["phrase_id"] for s in res.json()["say"]] == ["setup_not_now"]

    row = calls_rows(client)[0]
    assert (row["state"], row["outcome"]) == ("ended", "not_now")
    assert scalar(client, "SELECT outcome FROM setup_calls WHERE call_id = ?", call_id) == "not_now"
    assert_nothing_saved(client, rx_env, rx_id, meals_before)

    state = client.get("/api/chat/state").json()
    assert state["stage"] == "not_now"
    assert state["messages"][-1]["text"] == f"{NAME} asked to be called another time. Nothing is saved."
    assert [(r["kind"], r["label"]) for r in state["quick_replies"]] == [("call", "Call again")]

    placed = call_again(client, state)
    assert placed["call"]["placed"] is True and placed["stage"] == "calling"
    assert [c["kind"] for c in calls_rows(client)] == ["setup", "setup"]
    assert client.get("/api/phone/state").json()["call"]["state"] == "ringing"


def test_a_setup_call_that_rings_out_saves_nothing_and_offers_call_again(rx_open, rx_env):
    client = open_chat_client(rx_open)
    meals_before = patient_meals(client)
    queue = client.app.state.bus.subscribe()
    chat = to_summary(client)
    rx_id = chat["prescription_id"]
    assert chat["stage"] == "calling"
    drain(queue)

    jump(client, seconds=31)
    state = client.get("/api/chat/state").json()
    assert state["stage"] == "no_answer"
    assert state["messages"][-1]["text"] == f"{NAME} did not take the call. Nothing is saved."
    assert calls_rows(client)[0]["outcome"] == "no_answer"
    assert "call.ended" in [e["type"] for e in drain(queue)]
    assert_nothing_saved(client, rx_env, rx_id, meals_before)

    placed = call_again(client, state)
    assert placed["call"]["placed"] is True and placed["stage"] == "calling"


def test_an_answered_setup_call_that_is_abandoned_saves_nothing_and_offers_call_again(rx_open, rx_env):
    client = open_chat_client(rx_open)
    meals_before = patient_meals(client)
    chat = to_summary(client)
    rx_id = chat["prescription_id"]
    call_id, turn = answer_call(client, chat)
    assert reply(client, call_id, "yes", turn["version"]).status_code == 200  # a tap, then silence

    jump(client, minutes=6)
    state = client.get("/api/chat/state").json()
    assert state["stage"] == "no_answer" and calls_rows(client)[0]["outcome"] == "abandoned"
    assert_nothing_saved(client, rx_env, rx_id, meals_before)

    placed = call_again(client, state)
    assert placed["call"]["placed"] is True
    # The second call starts again from the agreement question: the first call's taps are not carried over.
    fresh = client.post(f"/api/calls/{placed['call']['call_id']}/answer").json()
    assert fresh["version"] == 0 and [o["id"] for o in fresh["options"]] == ["yes", "no", "not_now"]


def test_a_declined_setup_call_also_offers_call_again(rx_open):
    client = open_chat_client(rx_open)
    chat = to_summary(client)
    assert client.post(f"/api/calls/{chat['call']['call_id']}/decline").status_code == 200
    state = client.get("/api/chat/state").json()
    assert state["stage"] == "no_answer" and [r["label"] for r in state["quick_replies"]] == ["Call again"]


# -- the Setup call card ------------------------------------------------------------------------------


def status(client):
    res = client.get("/api/setup/status")
    assert res.status_code == 200, res.text
    return res.json()


def test_setup_status_follows_the_whole_story(rx_open):
    client = open_chat_client(rx_open)
    # No consent for the caregiver view: the card still works, it is not adherence data.
    assert client.get("/api/patient").json()["patient"]["consent_caregiver_view"] is False
    assert status(client) == {
        "status": "none",
        "label": "No setup call yet",
        "at_label": None,
        "alert": None,
        "calls_stopped": False,
    }

    chat = client.post("/api/chat/sample/printed").json()
    assert status(client)["status"] == "chatting"
    chat = tap(client, chat, "strength:650")
    chat = tap(client, chat)
    assert status(client)["status"] == "calling"
    assert status(client)["label"] == f"Nadi is calling {NAME}"

    jump(client, seconds=31)
    ringing_out = status(client)
    assert ringing_out["status"] == "no_answer" and ringing_out["label"] == f"{NAME} did not take the call. Nothing is saved."

    placed = call_again(client, client.get("/api/chat/state").json())
    call_id, _ = answer_call(client, placed)
    assert reply(client, call_id, "not_now", 0).status_code == 200
    not_now = status(client)
    assert not_now["status"] == "not_now" and not_now["at_label"].endswith("IST")
    assert "Nothing is saved" in not_now["label"]

    placed = call_again(client, client.get("/api/chat/state").json())
    call_id, _ = answer_call(client, placed)
    assert reply(client, call_id, "no", 0).status_code == 200
    said_no = status(client)
    assert said_no["status"] == "not_now" and said_no["calls_stopped"] is False and said_no["alert"] is None
    assert said_no["label"] == f"{NAME} asked to be called another time. Nothing is saved."

    # A stop the patient asked for on a dose call shows its alert on the card; the card never says the patient said no.
    patient_stops(client)
    stopped = status(client)
    assert stopped["calls_stopped"] is True and stopped["status"] == "not_now"
    assert stopped["alert"]["message"] == STOP_ALERT and stopped["alert"]["at_label"].endswith("IST")
    assert "said no" not in json.dumps(stopped)


def test_setup_status_says_agreed_with_the_time(rx_open):
    client = open_chat_client(rx_open)
    agree(client)
    done = status(client)
    assert done["status"] == "agreed" and done["label"] == f"{NAME} said yes. The schedule is saved."
    assert done["at_label"].endswith("IST") and done["alert"] is None and done["calls_stopped"] is False


# -- Reset --------------------------------------------------------------------------------------------


def test_reset_clears_the_stop_and_the_alerts_so_the_demo_can_be_rerun(rx_open):
    client = open_chat_client(rx_open)
    agree(client)  # a saved schedule, which Reset keeps
    kept = scalar(client, "SELECT COUNT(*) FROM medicines")
    assert kept > 0

    patient_stops(client)
    assert scalar(client, "SELECT COUNT(*) FROM alerts") == 1
    assert status(client)["calls_stopped"] is True

    assert client.post("/api/demo/reset").status_code == 200
    conn = db(client)
    try:
        assert calls_stopped(conn) is None
    finally:
        conn.close()
    assert scalar(client, "SELECT COUNT(*) FROM alerts") == 0
    assert status(client)["calls_stopped"] is False and status(client)["alert"] is None
    assert client.get("/api/patient").json()["patient"]["name"] == NAME
    assert scalar(client, "SELECT COUNT(*) FROM medicines") == kept

    again = to_summary(client)
    assert again["call"]["placed"] is True and again["stage"] == "calling"


# -- carry-over from 02.1-02: the photo claim follows the real deletion -------------------------------


def test_chat_agreed_claims_the_photo_is_deleted_only_when_it_was(rx_open, rx_env, monkeypatch):
    client = open_chat_client(rx_open)

    def unlink_fails(conn, settings, rx_id, now_iso):
        raise OSError("disk says no")

    monkeypatch.setattr("app.rx.store.delete_photo", unlink_fails)
    rx_id = agree(client)
    assert photo_file(rx_env, rx_id).is_file()  # the unlink failed: the file is still there
    state = client.get("/api/chat/state").json()
    assert state["stage"] == "agreed"
    last = state["messages"][-1]["text"]
    assert "The medicine schedule is saved" in last and "the photo is deleted" not in last
    assert last.endswith("The photo is still waiting to be deleted.")


def test_chat_agreed_claims_the_deletion_after_a_real_unlink(rx_open, rx_env):
    client = open_chat_client(rx_open)
    rx_id = agree(client)
    assert not photo_file(rx_env, rx_id).exists()
    assert client.get("/api/chat/state").json()["messages"][-1]["text"].endswith("and the photo is deleted.")


# -- honest copy ----------------------------------------------------------------------------------------

HONEST_BAD_EN = re.compile(r"started|are set|is set|have begun|reminders? (?:is|are|have|has)", re.IGNORECASE)
ROOT = Path(__file__).resolve().parent.parent


def test_the_new_alert_and_chat_lines_claim_nothing_has_started_or_is_set():
    for lang in ("en", "hi"):
        entries = json.loads((ROOT / "data" / f"phrases_{lang}.json").read_text(encoding="utf-8"))
        for key in ("chat_not_now", "chat_no_answer", "chat_calls_stopped_asked", "alert_stop_calls", "chat_agreed_pending"):
            assert key in entries, (lang, key)
            text = entries[key]
            if lang == "en":
                assert not HONEST_BAD_EN.search(text), (key, text)
            else:
                assert "शुरू हो" not in text, (key, text)
    en = json.loads((ROOT / "data" / "phrases_en.json").read_text(encoding="utf-8"))
    hi = json.loads((ROOT / "data" / "phrases_hi.json").read_text(encoding="utf-8"))
    for key in ("chat_not_now", "chat_no_answer", "chat_calls_stopped_asked", "alert_stop_calls", "chat_agreed_pending"):
        assert re.findall(r"\{(\w+)\}", en[key]) == re.findall(r"\{(\w+)\}", hi[key]) == ["patient"], key


def test_every_dashboard_string_and_status_label_is_honest(rx_open):
    js = (ROOT / "app" / "web" / "js" / "dashboard.js").read_text(encoding="utf-8")
    for literal in re.findall(r'"([^"\n]*)"', js):
        assert not HONEST_BAD_EN.search(literal), literal
    for word in ("Setup agreed", "Said no on the setup call", "Asked to be called later"):
        assert f'"{word}"' in js

    client = open_chat_client(rx_open)
    seen = [status(client)["label"]]
    chat = client.post("/api/chat/sample/printed").json()
    seen.append(status(client)["label"])
    chat = tap(client, tap(client, chat, "strength:650"))
    seen.append(status(client)["label"])
    jump(client, seconds=31)
    seen.append(status(client)["label"])
    call_id, _ = answer_call(client, call_again(client, client.get("/api/chat/state").json()))
    reply(client, call_id, "not_now", 0)
    seen.append(status(client)["label"])
    call_id, _ = answer_call(client, call_again(client, client.get("/api/chat/state").json()))
    reply(client, call_id, "no", 0)
    seen.append(status(client)["label"])
    assert len(set(seen)) == 5  # a No and a Not now read the same (D-P6)
    assert not any("said no" in label for label in seen)
    for label in seen:
        assert not HONEST_BAD_EN.search(label), label
