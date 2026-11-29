"""The patient's thread after the plan is saved and after each call (plan 03.1-02, D-05, D-06, CALL-10).

Demo mode, the app clock at Sat 28 Nov 2026 15:00 IST. Everything is tapped; no provider is called except the scripted
STT of the one voice test. A summary line is a fixed template filled with the call time and the medicine names of the
call's own dose slot: nothing the patient said ever reaches it.
"""

from tests.test_dose_flow import agree_setup, dose_reply, next_slot, reach_meds
from tests.test_dose_voice import voice
from tests.test_patient_app import app_state, texts
from tests.test_setup_flow import open_chat_client
from tests.test_setup_voice import ScriptedSTT, ring_and_answer, use_stt

PLAN_EN = (
    "Here is your plan:\n"
    "Morning\n"
    "7:30 AM: Pan 40, before breakfast\n"
    "8:30 AM: Dolo 650, after breakfast\n"
    "Night\n"
    "9:00 PM: Dolo 650, after dinner\n"
    "Combiflam: only when needed, no call."
)
INVITE_EN = "What is Pan 40 for?"


def ring(client) -> int:
    """Agree the setup and ring the 21:00 dose call; returns its id."""
    agree_setup(client)
    rang = next_slot(client)
    assert rang["rang"] is True
    return rang["call_id"]


def summaries(state) -> list[dict]:
    return [m for m in state["messages"] if m["kind"] == "summary"]


# -- the plan bubble and the invitation -----------------------------------------------------------------------------


def test_after_the_yes_the_thread_ends_with_the_saved_line_the_plan_and_the_invitation(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    state = app_state(client)
    assert state["stage"] == "agreed"
    saved, plan, invite = state["messages"][-3:]
    assert saved["id"].endswith(":app_saved") and saved["kind"] == "text"
    assert plan["id"].endswith(":app_plan") and plan["kind"] == "plan" and plan["who"] == "nadi"
    assert invite["id"].endswith(":app_invite") and invite["kind"] == "invite"
    assert INVITE_EN in invite["text"]
    assert plan["text"] == PLAN_EN
    assert summaries(state) == []  # a saved plan is reported by the saved line and the plan, not by a setup summary


def test_the_plan_bubble_is_the_saved_schedule_at_the_meal_times_the_patient_agreed(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    plan = app_state(client)["messages"][-2]["text"]
    lines = plan.split("\n")
    # 08:00 breakfast was agreed on the call: Pan 40 rings half an hour before it, Dolo 650 half an hour after
    assert lines[1] == "Morning"
    assert lines[2] == "7:30 AM: Pan 40, before breakfast"
    assert lines[3].endswith("Dolo 650, after breakfast")
    assert lines[3] == "8:30 AM: Dolo 650, after breakfast"
    assert lines[4] == "Night" and lines[5] == "9:00 PM: Dolo 650, after dinner"


def test_the_plan_and_the_invitation_are_in_hindi_for_a_hindi_profile(rx_open):
    client = open_chat_client(rx_open, language="hi")
    agree_setup(client)
    state = app_state(client)
    plan, invite = state["messages"][-2:]
    assert plan["lang"] == "hi" and plan["text"].split("\n")[0] == "यह आपकी योजना है:"
    assert "सुबह" in plan["text"] and "रात" in plan["text"] and "Pan 40" in plan["text"]
    assert "Pan 40" in invite["text"] and invite["lang"] == "hi"


def test_no_plan_bubble_before_the_plan_is_saved(rx_open):
    client = open_chat_client(rx_open)
    client.post("/api/chat/sample/printed")
    state = app_state(client)
    assert not [m for m in state["messages"] if m["kind"] in ("plan", "invite", "summary")]


# -- one summary line per ended dose call -----------------------------------------------------------------------------


def test_taken_gives_you_took_and_it_is_not_read_aloud(rx_open):
    client = open_chat_client(rx_open)
    call_id = ring(client)
    turn = reach_meds(client, call_id)
    assert dose_reply(client, call_id, "taken", turn["version"]).status_code == 200
    last = app_state(client)["messages"][-1]
    assert last["id"] == f"call:{call_id}" and last["kind"] == "summary" and last["who"] == "nadi"
    assert last["text"] == "9:00 PM — you took Dolo 650."
    assert last["audio_url"] is None and last["label"] is None


def test_not_yet_says_not_yet_and_never_took(rx_open):
    client = open_chat_client(rx_open)
    call_id = ring(client)
    turn = reach_meds(client, call_id)
    assert dose_reply(client, call_id, "not_yet", turn["version"]).status_code == 200
    summary = summaries(app_state(client))[-1]
    assert summary["text"] == "9:00 PM — you said not yet for Dolo 650."
    assert "took" not in summary["text"]


def test_a_declined_ring_is_a_missed_call_about_the_medicine(rx_open):
    client = open_chat_client(rx_open)
    call_id = ring(client)
    assert client.post(f"/api/calls/{call_id}/decline").status_code == 200
    summary = summaries(app_state(client))[-1]
    assert summary["id"] == f"call:{call_id}"
    assert summary["text"] == "9:00 PM — missed call about Dolo 650."


def test_a_hindi_profile_gets_the_hindi_summary_with_the_name_and_the_time(rx_open):
    client = open_chat_client(rx_open, language="hi")
    call_id = ring(client)
    turn = reach_meds(client, call_id)
    assert dose_reply(client, call_id, "taken", turn["version"]).status_code == 200
    summary = summaries(app_state(client))[-1]
    assert summary["lang"] == "hi" and "Dolo 650" in summary["text"] and "9:00 PM" in summary["text"]
    assert summary["text"] != "9:00 PM — you took Dolo 650."


def test_a_call_still_ringing_or_active_has_no_summary_yet(rx_open):
    client = open_chat_client(rx_open)
    call_id = ring(client)
    assert summaries(app_state(client)) == []
    reach_meds(client, call_id)
    assert summaries(app_state(client)) == []


# -- the setup call ------------------------------------------------------------------------------------------------------


def test_a_not_now_setup_call_gives_a_summary_before_the_stage_line(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring_and_answer(client)
    res = client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": "not_now", "expected_version": turn["version"]})
    assert res.status_code == 200, res.text
    state = app_state(client)
    assert state["stage"] == "not_now"
    ids = [m["id"] for m in state["messages"]]
    assert f"call:{call_id}" in ids
    summary = state["messages"][ids.index(f"call:{call_id}")]
    assert summary["kind"] == "summary" and summary["text"].endswith("you asked me to call another time.")
    assert ids.index(f"call:{call_id}") == len(ids) - 2  # directly before the stage line
    assert state["messages"][-1]["kind"] == "text"


# -- reload and reset -----------------------------------------------------------------------------------------------------


def test_two_reads_give_the_same_ids_in_the_same_order(rx_open):
    client = open_chat_client(rx_open)
    call_id = ring(client)
    turn = reach_meds(client, call_id)
    dose_reply(client, call_id, "taken", turn["version"])
    first = [m["id"] for m in app_state(client)["messages"]]
    second = [m["id"] for m in app_state(client)["messages"]]
    assert first == second and len(set(first)) == len(first)


def test_reset_clears_the_summaries_with_the_calls(rx_open):
    client = open_chat_client(rx_open)
    call_id = ring(client)
    turn = reach_meds(client, call_id)
    dose_reply(client, call_id, "taken", turn["version"])
    assert summaries(app_state(client))
    assert client.post("/api/demo/reset").status_code == 200
    state = app_state(client)
    assert state["stage"] == "empty"
    assert [m["id"] for m in state["messages"]] == ["greeting"]


# -- honesty (T-03.1-08) -----------------------------------------------------------------------------------------------------


def test_nothing_the_patient_said_reaches_the_thread(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("haan, maine le li"))
    call_id = ring(client)
    turn = reach_meds(client, call_id)
    res = voice(client, call_id, turn["version"])
    assert res.status_code == 200 and res.json()["heard"] == "haan, maine le li"
    state = app_state(client)
    assert summaries(state)[-1]["text"] == "9:00 PM — you took Dolo 650."
    assert not [t for t in texts(state) if "haan" in t.lower() or "maine" in t.lower()]


def test_only_a_dose_slot_snapshot_names_a_medicine_in_a_summary(rx_open):
    client = open_chat_client(rx_open)
    call_id = ring(client)
    assert client.post(f"/api/calls/{call_id}/decline").status_code == 200
    # The Pan 40 and Combiflam of the plan are not in the 21:00 slot, so they are not in its summary.
    text = summaries(app_state(client))[-1]["text"]
    assert "Pan" not in text and "Combiflam" not in text


def test_the_state_read_stays_read_only_and_uncached(rx_open):
    client = open_chat_client(rx_open)
    ring(client)
    res = client.get("/api/app/state")
    assert res.headers["cache-control"] == "no-store"

