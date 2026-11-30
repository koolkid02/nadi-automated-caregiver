"""The setup call's plan line is what really rings (review WR-08), and the Yes path's known limit (review WR-09, D-P4).

Demo mode, the app clock at Sat 28 Nov 2026 15:00 IST. Everything is tapped; no provider is called.
"""

import re

import pytest

from app.calls.setup import MEALS
from tests.conftest import RX_PROFILE
from tests.test_dose_flow import dose_reply, next_slot, reach_meds, rows
from tests.test_setup_flow import open_chat_client, tap

PROFILE_TIMES = {"breakfast": "08:00", "lunch": "13:30", "dinner": "20:30", "bedtime": "22:00"}
TOLD_TIMES = {**PROFILE_TIMES, "breakfast": "08:30"}  # not the profile's 08:00
KNOWN_NAMES = ("Pan 40", "Dolo 650")
PART = re.compile(r"at (\d+:\d\d) for (.+?), (before \w+|after \w+|at bedtime)")


def _to_plan_question(client, meals: dict[str, str]) -> tuple[int, dict]:
    """The printed sample through the chat and the setup call up to (not including) the Yes at the plan line; the plan turn."""
    saved = client.put("/api/patient", json={**RX_PROFILE, "consent_calls": True, "consent_caregiver_view": True})
    assert saved.status_code == 200, saved.text
    chat = client.post("/api/chat/sample/printed").json()
    chat = tap(client, chat, "strength:650")
    chat = tap(client, chat)  # the Pan 40 doubt
    assert chat["call"]["placed"] is True, chat["call"]
    call_id = chat["call"]["call_id"]
    turn = client.post(f"/api/calls/{call_id}/answer").json()
    for option in ("yes", *(f"time:{meals[meal]}" for meal in MEALS)):
        assert option in [o["id"] for o in turn["options"]], (option, turn["options"])
        res = client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": option, "expected_version": turn["version"]})
        assert res.status_code == 200, res.text
        turn = res.json()
    assert any(s["phrase_id"] == "setup_plan" for s in turn["say"]), turn["say"]
    return call_id, turn


def _minutes(hhmm: str) -> int:
    hours, minutes = hhmm.split(":")
    return int(hours) * 60 + int(minutes)


def _told(plan_text: str) -> set[tuple[int, frozenset[str], str]]:
    """The (time, medicine names, when) parts of the plan line."""
    told = set()
    for time, names, when in PART.findall(plan_text):
        told.add((_minutes(time), frozenset(n for n in KNOWN_NAMES if n in names), when))
    return told


def _rang(jumped_to: dict, medicine_line: str) -> tuple[int, frozenset[str], str]:
    """The (time, names, when) one dose call actually had: the ring time, the medicines named, the {when} said."""
    time = re.search(r"(\d+:\d\d) IST", jumped_to["at_label"]).group(1)
    names = frozenset(n for n in KNOWN_NAMES if n in medicine_line)
    before = re.match(r"(?:Hello|Good morning), this is Nadi\. Before your (\w+), please take", medicine_line)
    after_meal = re.search(r"Did you take your after-(\w+) medicines\?", medicine_line)
    if before:
        when = f"before {before.group(1)}"
    elif after_meal:
        when = f"after {after_meal.group(1)}"
    else:
        when = re.search(r", (after \w+|at bedtime)[.?]", medicine_line).group(1)
    return _minutes(time), names, when


def test_the_plan_line_told_on_the_setup_call_is_what_rings_wr08(rx_open):
    client = open_chat_client(rx_open)
    call_id, plan_turn = _to_plan_question(client, TOLD_TIMES)
    plan_text = next(s["text"] for s in plan_turn["say"] if s["phrase_id"] == "setup_plan")
    told = _told(plan_text)
    assert len(told) == 3, plan_text
    res = client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": "yes", "expected_version": plan_turn["version"]})
    assert res.status_code == 200 and res.json()["ended"] is True, res.text

    rings = set()
    for _ in range(3):
        ring = next_slot(client)
        assert ring["rang"] is True, ring
        turn = reach_meds(client, ring["call_id"])
        rings.add(_rang(ring["jumped_to"], " ".join(s["text"] for s in turn["say"])))
        done = dose_reply(client, ring["call_id"], "taken", turn["version"])
        assert done.status_code == 200, done.text

    assert rings == told, (rings, told)
    assert client.get("/api/patient").json()["patient"]["meal_times"]["breakfast"] == "08:30"


def test_the_yes_save_is_two_transactions_so_a_failed_second_write_leaves_the_schedule_wr09(rx_open, monkeypatch):
    """Known limit WR-09, accepted per D-P4 in 03-CONTEXT.md; the Yes path is two transactions.

    The schedule commits first (store.finalise); the patient's told meal times and the end of the call follow in a second
    transaction. If that second write fails, the prescription stays confirmed, the patient's meal times stay what the
    profile had, and the call stays active. This test pins that behaviour as the known limit; it is not a promise that the
    two writes are atomic.
    """
    import app.api.chat as chat_module

    client = open_chat_client(rx_open)
    call_id, plan_turn = _to_plan_question(client, TOLD_TIMES)
    real = chat_module._call_turn_rows

    def failing(conn, cid, says, *args, **kwargs):
        if any(s.phrase_id == "setup_agreed" for s in says):
            raise RuntimeError("the second write failed")
        return real(conn, cid, says, *args, **kwargs)

    monkeypatch.setattr(chat_module, "_call_turn_rows", failing)
    with pytest.raises(RuntimeError, match="the second write failed"):
        client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": "yes", "expected_version": plan_turn["version"]})
    monkeypatch.setattr(chat_module, "_call_turn_rows", real)

    assert [r["status"] for r in rows(client, "SELECT status FROM prescriptions WHERE status != 'superseded'")] == ["confirmed"]
    patient = rows(client, "SELECT breakfast FROM patients WHERE id = 1")[0]
    assert patient["breakfast"] == PROFILE_TIMES["breakfast"] and patient["breakfast"] != TOLD_TIMES["breakfast"]
    assert rows(client, f"SELECT state FROM calls WHERE id = {call_id}") == [{"state": "active"}]
