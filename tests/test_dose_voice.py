"""The patient answers a dose call by voice (plan 03-02, D-02, CALL-10, threat T-03-07).

A scripted fake STT stands in for Saaras and a fake live LLM proves no model is asked: these tests make no live call.
Only a plain "taken" is Taken; silence, hedges and noise are asked again and the taps are pointed out from the second.
Demo mode (no key) says plainly that voice is not available and changes nothing; taps always work.
"""

import dataclasses

import pytest

from app.calls.dose import ask_again, dose_meaning
from app.refdata.loader import get_reference_data
from tests.test_dose_flow import agree_setup, dose_reply, next_slot, reach_meds, rows, said
from tests.test_setup_flow import open_chat_client
from tests.test_setup_voice import AUDIO, DEMO_LINE, FAILED_LINE, ScriptedSTT, ring_and_answer, use_stt


def voice(client, call_id, version, **form):
    return client.post(f"/api/calls/{call_id}/dose-voice", files=AUDIO, data={"expected_version": str(version), **form})


def ring(client):
    """Agree the setup and ring the 21:00 dose call; returns (call_id, the medicine-question turn after answering)."""
    agree_setup(client)
    rang = next_slot(client)
    assert rang["rang"] is True
    return rang["call_id"], reach_meds(client, rang["call_id"])


def turns_of(client, call_id):
    return rows(client, f"SELECT speaker, phrase_id, intent, intent_source, text FROM call_turns WHERE call_id = {call_id} ORDER BY seq")


# -- (a) the tracer ---------------------------------------------------------------------------------------------------


def test_holding_the_mic_and_saying_haan_records_taken(rx_open):
    client = open_chat_client(rx_open)
    stt = use_stt(client, ScriptedSTT("haan"))
    call_id, turn = ring(client)

    res = voice(client, call_id, turn["version"])
    assert res.status_code == 200, res.text
    done = res.json()
    assert done["ended"] is True and done["voice"] == "ok" and done["heard"] == "haan"
    assert said(done) == "Thank you. Good night!"
    assert done["version"] == turn["version"] + 1

    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "taken"
    assert rows(client, f"SELECT outcome FROM calls WHERE id = {call_id}")[0]["outcome"] == "taken"
    patient_row = [t for t in turns_of(client, call_id) if t["speaker"] == "patient"][-1]  # after the meal chat's two taps
    assert (patient_row["intent"], patient_row["intent_source"], patient_row["text"]) == ("taken", "stt", None)
    # The transcript is returned once and is stored nowhere.
    assert not [t for t in turns_of(client, call_id) if t["text"] and "haan" in t["text"].lower()]
    # D-P7: Saaras is sent the slot's medicine names as keyterms.
    assert len(stt.calls) == 1 and stt.calls[0]["language_code"] == "unknown"
    assert stt.calls[0]["keyterms"] is not None and "Dolo 650" in stt.calls[0]["keyterms"]


# -- (b) the reply-meaning table --------------------------------------------------------------------------------------

TAKEN = [
    "haan", "haan ji", "ji haan", "le li", "le liya", "kha li", "maine le li", "yes", "yeah", "done", "taken",
    "I took it", "I have taken them", "yes please", "done, thanks", "haan, le li hai", "हाँ", "हां", "ले ली", "खा लिया",
    "जी हाँ", "Yes.",
    # fix(quick-confident): "lekin" and "maybe" are filler beside a real yes (they were pinned unclear before)
    "haan lekin", "yes maybe",
    # fix(quick-natural): a real yes word with no veto word is a plain yes (these three were pinned unclear by fix(quick-yes))
    "Yes, you can. Haan.", "haan ji bilkul", "हाँ जी ज़रूर",
]
NOT_YET = [
    "abhi nahi", "not yet", "later", "not now", "baad mein", "nahi li", "I have not taken it", "no", "nahi",
    "I haven't taken it", "I will take it later", "अभी नहीं", "बाद में", "haan abhi nahi",
]
UNCLEAR = [
    "ok", "okay", "theek hai", "okay wait", "maybe", "hmm", "", "   ", "repeat", "which one",
    "thank you", "ji", "ठीक है", "what", "hello", "kaun si", "ok ji",
    "you can go ahead", "sure, please do",  # an acknowledgement is not an answer: a bare "ok" is never Taken
]


@pytest.mark.parametrize("text", TAKEN)
def test_dose_meaning_taken(text):
    assert dose_meaning(text, get_reference_data("data")) == "taken"


@pytest.mark.parametrize("text", NOT_YET)
def test_dose_meaning_not_yet(text):
    assert dose_meaning(text, get_reference_data("data")) == "not_yet"


@pytest.mark.parametrize("text", UNCLEAR)
def test_dose_meaning_unclear_is_never_taken(text):
    assert dose_meaning(text, get_reference_data("data")) == "unclear"


def test_the_table_is_wide_enough():
    assert len(TAKEN) >= 12 and len(NOT_YET) >= 10 and len(UNCLEAR) >= 12


# -- (c) unclear is asked again ---------------------------------------------------------------------------------------


def test_two_unclear_replies_ask_again_and_point_out_the_taps(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("theek hai", "okay wait"))
    call_id, turn = ring(client)

    first = voice(client, call_id, turn["version"])
    assert first.status_code == 200, first.text
    first = first.json()
    assert first["ended"] is False and first["state"] == "active" and first["voice"] == "ok"
    assert [s["phrase_id"] for s in first["say"]] == ["dose_ask_again"]
    assert [o["id"] for o in first["options"]] == ["taken", "not_yet"]
    assert first["version"] == turn["version"] + 1

    second = voice(client, call_id, first["version"]).json()
    assert [s["phrase_id"] for s in second["say"]] == ["dose_ask_again_2", "dose_tap_hint"]
    assert second["version"] == first["version"] + 1 and second["ended"] is False
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "calling"  # nothing was recorded

    patients = [t for t in turns_of(client, call_id) if t["speaker"] == "patient"]
    assert [(t["intent"], t["intent_source"], t["text"]) for t in patients[-2:]] == [("unclear", "stt", None)] * 2

    done = dose_reply(client, call_id, "taken", second["version"])  # the Taken tap still works afterwards
    assert done.status_code == 200, done.text
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "taken"


def test_ask_again_adds_the_tap_hint_from_the_second_unclear_reply():
    ref = get_reference_data("data")
    assert [s.phrase_id for s in ask_again(1, "en", ref)] == ["dose_ask_again"]
    assert [s.phrase_id for s in ask_again(2, "hi", ref)] == ["dose_ask_again_2", "dose_tap_hint"]


# -- (d) not yet ------------------------------------------------------------------------------------------------------


def test_abhi_nahi_ends_not_yet_and_next_slot_rings_the_re_call(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("abhi nahi"))
    call_id, turn = ring(client)

    done = voice(client, call_id, turn["version"]).json()
    assert done["ended"] is True and done["heard"] == "abhi nahi"
    assert [s["phrase_id"] for s in done["say"]] == ["dose_not_yet"]
    assert rows(client, f"SELECT outcome FROM calls WHERE id = {call_id}")[0]["outcome"] == "not_yet"
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "waiting"

    recall = next_slot(client)
    assert recall["rang"] is True and recall["jumped_to"]["label"] == "Re-call"
    assert rows(client, f"SELECT attempt_no FROM calls WHERE id = {recall['call_id']}")[0]["attempt_no"] == 2


# -- (e) no key -------------------------------------------------------------------------------------------------------


def test_no_key_says_voice_is_unavailable_and_changes_nothing(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring(client)
    before = turns_of(client, call_id)

    res = voice(client, call_id, turn["version"])
    assert res.status_code == 200, res.text
    note = res.json()
    assert note["voice"] == "demo" and note["heard"] is None and said(note) == DEMO_LINE
    assert note["version"] == turn["version"] and note["ended"] is False
    assert [o["id"] for o in note["options"]] == ["taken", "not_yet"]
    assert turns_of(client, call_id) == before
    assert dose_reply(client, call_id, "taken", note["version"]).status_code == 200  # taps always work


def test_a_provider_error_or_an_empty_transcript_changes_nothing(rx_open):
    from app.providers.sarvam.client import SarvamError

    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("  "))
    call_id, turn = ring(client)
    before = turns_of(client, call_id)
    note = voice(client, call_id, turn["version"]).json()
    assert note["voice"] == "failed" and said(note) == FAILED_LINE and note["version"] == turn["version"]

    use_stt(client, ScriptedSTT(error=SarvamError(500, None, "boom")))
    note = voice(client, call_id, turn["version"]).json()
    assert note["voice"] == "failed" and said(note) == FAILED_LINE
    assert turns_of(client, call_id) == before


# -- (f) guards -------------------------------------------------------------------------------------------------------


def test_guards_ringing_mime_stale_and_wrong_kind(rx_open):
    client = open_chat_client(rx_open)
    stt = use_stt(client, ScriptedSTT("haan"))
    agree_setup(client)
    rang = next_slot(client)
    call_id = rang["call_id"]

    assert voice(client, call_id, 0).status_code == 409  # still ringing: refused before the body is read
    turn = reach_meds(client, call_id)

    bad = client.post(
        f"/api/calls/{call_id}/dose-voice",
        files={"audio": ("rec.mp3", b"abc" * 10, "text/plain")},
        data={"expected_version": str(turn["version"])},
    )
    assert bad.status_code == 415
    assert voice(client, call_id, turn["version"] + 1).status_code == 409  # stale: before any audio goes to STT
    assert stt.calls == []
    assert client.post(f"/api/calls/{call_id}/dose-voice", data={"expected_version": "0"}).status_code == 422
    assert client.post(f"/api/calls/{call_id}/dose-voice", files=AUDIO).status_code == 422
    assert client.post(f"/api/calls/{999}/dose-voice", files=AUDIO, data={"expected_version": "0"}).status_code == 404


def test_dose_routes_refuse_a_setup_call(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("haan"))
    call_id, turn = ring_and_answer(client)
    assert voice(client, call_id, turn["version"]).status_code == 409
    assert dose_reply(client, call_id, "taken", turn["version"]).status_code == 409


def test_dose_voice_after_the_call_ended_is_409(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("haan"))
    call_id, turn = ring(client)
    assert dose_reply(client, call_id, "not_yet", turn["version"]).status_code == 200
    assert voice(client, call_id, turn["version"] + 1).status_code == 409


# -- (g) no model decides a dose reply ----------------------------------------------------------------------------------


class CountingLLM:
    live = True
    name = "counting-llm"

    def __init__(self):
        self.calls = 0

    async def classify_json(self, *, system, text, schema, redact=()):
        self.calls += 1
        return {}


@pytest.mark.parametrize("spoken", ["haan", "abhi nahi"])
def test_no_llm_is_asked_for_a_reply_the_words_understand(rx_open, spoken):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT(spoken))
    llm = CountingLLM()
    client.app.state.providers = dataclasses.replace(client.app.state.providers, llm=llm)
    call_id, turn = ring(client)
    assert voice(client, call_id, turn["version"]).status_code == 200
    assert llm.calls == 0


# -- (h) the page script ----------------------------------------------------------------------------------------------


def test_phone_js_wires_the_mic_to_dose_voice(client):
    js = client.get("/static/js/phone.js").text
    assert '"/dose-voice"' in js
    assert "doseVoice(turn)" in js
    assert "wireMic(call, mic, countdown, card, lines, replies, doseVoice(turn))" in js
