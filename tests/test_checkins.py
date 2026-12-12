"""Acknowledging a feeling in the moment, and the proactive check-in questions on a dose call (calls/checkins.py).

Fixed lines only: Nadi never diagnoses, never advises treatment, never calls a symptom normal or safe. The question rules are
pinned here: at most two a day, riding on a dose call that already happens, gated by the family switches, never twice,
never when the patient already said something on the topic, and never an alert for a walk or for water.
"""

import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.calls import checkins, dose, events
from app.clock import IST
from app.db.connection import connect, init_db
from app.refdata.loader import get_reference_data
from tests.test_dose_flow import agree_setup, dose_reply, next_slot, reach_meds, rows, said
from tests.test_setup_flow import open_chat_client
from tests.test_setup_voice import AUDIO, ScriptedSTT, use_stt

pytestmark = pytest.mark.checkins

DATA = Path(__file__).resolve().parent.parent / "data"
REF = get_reference_data(DATA)
PATIENT = {"id": 1, "name": "Asha", "language": "en"}
NOW = datetime(2026, 11, 28, 13, 0, tzinfo=IST)


def mem(feeling=1, walk_water=1):
    path = Path(tempfile.mkdtemp()) / "t.db"
    init_db(path)
    conn = connect(path)
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO patient_settings (patient_id, feeling, walk_water, updated_at) VALUES (1, ?, ?, 'x')", (feeling, walk_water)
    )
    return conn


# -- Task A: the acknowledgement lines ---------------------------------------------------------------------------

ACK_CASES = [
    ("I feel tired", "tired"),
    ("i am tired", "tired"),
    ("tired this morning", "tired"),
    ("my knee hurts", "pain"),
    ("back pain", "pain"),
    ("I feel weak", "weak"),
    ("my head hurts", "headache"),
    ("not feeling well", "other"),
    ("thakan lag rahi hai", "tired"),
    ("ghutne mein dard", "pain"),
    ("kamar mein dard", "pain"),
    ("kamzori lag rahi hai", "weak"),
    ("sir mein dard", "headache"),
    ("tabiyat kharab hai", "other"),
]
GOOD_CASES = ["I feel good", "feeling better", "main theek hoon", "achha lag raha hai"]
URGENT_CASES = ["I have chest pain", "I feel dizzy", "chakkar aa raha hai", "seene mein dard", "I can't breathe", "I took it but I feel dizzy"]
NOTHING_CASES = ["yes I took it", "haan", "what time is it", ""]


def base(ids):
    """Phrase ids without the variant suffix: ack_noted_2 -> ack_noted."""
    return [re.sub(r"_[2-9]$", "", i) for i in ids]


def ack(text, *, feeling=1, lang="en", seed=0):
    return checkins.ack_ids(mem(feeling=feeling), text, REF, lang, seed, DATA)


@pytest.mark.parametrize("text,category", ACK_CASES)
def test_a_feeling_gets_sympathy_a_note_and_a_nicety_when_the_note_is_recorded(text, category):
    ids = base(ack(text))
    assert ids[0] == f"ack_feeling_{category}" and ids[1] == "ack_noted" and ids[-1] == "ack_nicety"
    assert ("ack_see_doctor" in ids) == (category in ("pain", "weak", "dizzy", "headache"))


@pytest.mark.parametrize("text,category", ACK_CASES)
def test_with_the_feeling_switch_off_nothing_promises_a_note_or_the_family(text, category):
    ids = base(ack(text, feeling=0))
    assert "ack_noted" not in ids and ids[0] == f"ack_feeling_{category}" and ids[-1] == "ack_nicety"


@pytest.mark.parametrize("text", GOOD_CASES)
@pytest.mark.parametrize("feeling", [0, 1])
def test_a_good_mood_gets_the_one_warm_line_either_way(text, feeling):
    assert base(ack(text, feeling=feeling)) == ["ack_feeling_good"]


@pytest.mark.parametrize("text", URGENT_CASES)
def test_an_urgent_symptom_keeps_the_urgent_path_and_gets_no_acknowledgement(text):
    assert ack(text) == []


@pytest.mark.parametrize("text", NOTHING_CASES)
def test_words_about_nothing_get_no_acknowledgement(text):
    assert ack(text) == []


WIDER = [
    ("I'm having a lot of headache", "headache"),
    ("I am feeling very tired though", "tired"),
    ("I took it. I am feeling very tired though", "tired"),
    ("I did not take it, I'm feeling a lot of headache", "headache"),
    ("I have a headache", "headache"),
    ("I feel really weak", "weak"),
    ("mujhe bahut thakan lag rahi hai", "tired"),
    ("मुझे बहुत थकान लग रही है", "tired"),
    ("bahut sir mein dard hai", "headache"),
    ("मेरे सिर में बहुत दर्द है", "headache"),
]


@pytest.mark.parametrize("text,category", WIDER)
def test_very_and_a_lot_of_and_i_have_a_still_match_the_feeling(text, category):
    assert base(ack(text))[0] == f"ack_feeling_{category}"


def test_variants_rotate_with_the_seed_so_neighbouring_turns_never_repeat():
    first, second = ack("I feel tired", seed=4), ack("I feel tired", seed=5)
    assert first[0] != second[0] and first[1] != second[1]


@pytest.mark.parametrize("lang", ["en", "hi"])
def test_every_line_exists_in_both_languages_with_two_or_three_variants(lang):
    table = REF.phrases[lang]
    for category in ("good", "tired", "pain", "dizzy", "weak", "headache", "other"):
        assert table[f"ack_feeling_{category}"] and table[f"ack_feeling_{category}_2"]
    for key in ("ack_noted", "ack_nicety", "dose_ask_soft", "ack_see_doctor"):
        assert all(table.get(name) for name in (key, f"{key}_2", f"{key}_3"))
    assert table["dose_meal_ask_soft"] and table["dose_bridge_meds"] and table["dose_ask_again_2"]
    assert table["checkin_feeling"] and table["checkin_walk"] and table["checkin_water"]
    if lang == "en":
        assert all("family" not in table[f"ack_feeling_{c}"] for c in ("tired", "pain", "other"))


def test_no_acknowledgement_diagnoses_or_calls_anything_normal_or_safe():
    banned = re.compile(r"normal|safe|nothing to worry|don't worry|diagnos|take (a|some) (pill|tablet|medicine)|lie down|सामान्य|चिंता", re.I)
    for lang in ("en", "hi"):
        for key, text in REF.phrases[lang].items():
            if key.startswith(("ack_", "checkin_", "dose_ask_soft", "dose_meal_ask_soft", "dose_bridge")):
                assert not banned.search(text), (lang, key, text)


def test_the_generic_re_asks_are_kinder_than_please_say_yes_or_no():
    for key in ("dose_ask_again", "dose_meal_ask_again", "dose_confirm_taken"):
        assert "Please say" not in REF.phrases["en"][key]
    assert REF.phrases["en"]["dose_ask_again_2"] != REF.phrases["en"]["dose_ask_again"]


# -- over the API: the acknowledgement rides with the dose reply -------------------------------------------------


def ring(client, stt_text=None, *, lunch=None):
    agree_setup(client)
    if lunch:
        conn = connect(client.app.state.settings.db_path)
        conn.execute("UPDATE patients SET lunch = ?", (lunch,))
        conn.commit()
        conn.close()
    rang = next_slot(client)
    assert rang["rang"] is True
    return rang["call_id"], reach_meds(client, rang["call_id"])


def voice(client, call_id, version):
    return client.post(f"/api/calls/{call_id}/dose-voice", files=AUDIO, data={"expected_version": str(version)})


def alert_count(client):
    return rows(client, "SELECT COUNT(*) AS n FROM alerts")[0]["n"]


def test_took_it_but_my_knee_hurts_is_acknowledged_and_the_dose_is_recorded(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("I took it but my knee hurts"))
    call_id, turn = ring(client)
    # checkins are on in this module, so a question follows: the dose is already settled while the call stays open
    done = voice(client, call_id, turn["version"]).json()
    # the symptom is told to the caregiver (one fixed line), then the dose reply
    assert last_say(done)[:2] == ["sym_alert", "dose_taken"]
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "taken"
    quote = rows(client, "SELECT kind, value, label FROM activity_events WHERE kind = 'feeling'")
    assert quote and quote[0]["label"] == "knee_pain"
    assert rows(client, "SELECT 1 FROM alerts WHERE type = 'family_message' AND body LIKE '%knee pain%'")


def test_took_it_but_i_feel_dizzy_keeps_the_urgent_path_and_still_records_the_dose(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("I took it but I feel dizzy"))
    call_id, turn = ring(client)
    done = voice(client, call_id, turn["version"]).json()
    assert [s["phrase_id"] for s in done["say"]] == ["emergency_alerting"]
    assert done["ended"] is True
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "taken"
    assert alert_count(client) >= 1


def test_the_feeling_switch_off_gives_the_line_without_the_family_clause_and_records_nothing(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("I took it but I feel tired"))
    call_id, turn = ring(client)
    conn = connect(client.app.state.settings.db_path)
    conn.execute("INSERT OR REPLACE INTO patient_settings (patient_id, feeling, updated_at) VALUES (1, 0, 'x')")
    conn.commit()
    conn.close()
    done = voice(client, call_id, turn["version"]).json()
    assert last_say(done)[:3] == ["dose_taken", "ack_feeling_tired", "ack_nicety"]  # no "noted" line: nothing is recorded
    assert "family" not in " ".join(s["text"] for s in done["say"][:2])
    assert not rows(client, "SELECT 1 FROM activity_events WHERE kind = 'feeling'")


# -- Task B: which dose call gets which question -----------------------------------------------------------------


def last_say(turn):
    return base([s["phrase_id"] for s in turn["say"]])


def test_the_after_dinner_call_asks_feeling_then_walk_and_then_ends(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring(client)
    done = dose_reply(client, call_id, "taken", turn["version"]).json()
    assert done["ended"] is False and done["state"] == "active"
    assert last_say(done) == ["dose_taken", "checkin_feeling"]
    assert [o["id"] for o in done["options"]] == ["ci_yes", "ci_no", "skip"]
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "taken"  # the dose is settled before the question
    nxt = dose_reply(client, call_id, "ci_yes", done["version"]).json()
    assert last_say(nxt) == ["ack_feeling_good", "checkin_walk"] and nxt["ended"] is False
    end = dose_reply(client, call_id, "ci_no", nxt["version"]).json()
    assert last_say(end) == ["ack_walk_no", "checkin_end"] and end["ended"] is True
    activity = rows(client, "SELECT kind, value FROM activity_events ORDER BY id")
    assert [(a["kind"], a["value"]) for a in activity] == [("feeling", "good"), ("walk", "not_today")]
    assert alert_count(client) == 0  # a no to a walk is a plain note, never an alert
    assert rows(client, f"SELECT state, outcome FROM calls WHERE id = {call_id}")[0] == {"state": "ended", "outcome": "taken"}
    asked = rows(client, "SELECT kind FROM checkin_asked ORDER BY id")
    assert [a["kind"] for a in asked] == ["feeling", "walk"]


def test_a_spoken_walk_answer_is_recorded_like_a_volunteered_one(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("haan", "I'm fine", "I went for a walk"))
    call_id, turn = ring(client)
    done = voice(client, call_id, turn["version"]).json()
    assert last_say(done) == ["dose_taken", "checkin_feeling"]
    nxt = voice(client, call_id, done["version"]).json()
    assert last_say(nxt) == ["ack_feeling_good", "checkin_walk"]
    end = voice(client, call_id, nxt["version"]).json()
    assert last_say(end) == ["ack_walk_yes", "checkin_end"]
    kinds = [(a["kind"], a["value"]) for a in rows(client, "SELECT kind, value FROM activity_events ORDER BY id")]
    assert kinds == [("feeling", "good"), ("walk", "walked")]  # each recorded once


def test_a_bad_feeling_answer_is_logged_and_acknowledged_with_the_family_line(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring(client)
    done = dose_reply(client, call_id, "taken", turn["version"]).json()
    nxt = dose_reply(client, call_id, "ci_no", done["version"]).json()
    assert last_say(nxt)[:3] == ["ack_feeling_other", "ack_noted", "ack_nicety"]
    assert [(a["kind"], a["value"]) for a in rows(client, "SELECT kind, value FROM activity_events")] == [("feeling", "unwell")]


def test_skip_and_silence_end_the_call_without_recording(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring(client)
    done = dose_reply(client, call_id, "taken", turn["version"]).json()
    nxt = dose_reply(client, call_id, "skip", done["version"]).json()
    assert last_say(nxt) == ["checkin_walk"]
    end = dose_reply(client, call_id, dose.NO_SPEECH, nxt["version"]).json()
    assert end["ended"] is True and last_say(end) == ["checkin_end"]
    assert not rows(client, "SELECT 1 FROM activity_events")


def test_a_call_that_ends_not_yet_asks_nothing(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring(client)
    done = dose_reply(client, call_id, "not_yet", turn["version"]).json()
    assert done["ended"] is True and "checkin_feeling" not in last_say(done)
    assert not rows(client, "SELECT 1 FROM checkin_asked")


def test_three_slot_day_on_the_virtual_clock(rx_open):
    """Lunch at 08:00. Sat 21:00 (last call, after lunch) asks feeling then walk. The next day: 07:30 asks nothing (before
    lunch), 08:30 (first after lunch) asks feeling, 21:00 (last) asks the walk. Nothing is asked twice and nothing alerts."""
    client = open_chat_client(rx_open)
    agree_setup(client)
    conn = connect(client.app.state.settings.db_path)
    conn.execute("UPDATE patients SET lunch = '08:00'")
    conn.commit()
    conn.close()
    log = []
    for _ in range(4):
        rang = next_slot(client)
        assert rang["rang"] is True, rang
        turn = reach_meds(client, rang["call_id"])
        done = dose_reply(client, rang["call_id"], "taken", turn["version"]).json()
        asked = [p for p in last_say(done) if p.startswith("checkin_")]
        while not done["ended"]:
            done = dose_reply(client, rang["call_id"], "ci_yes", done["version"]).json()
            asked += [p for p in last_say(done) if p.startswith("checkin_") and p != "checkin_end"]
        log.append((rang["jumped_to"]["at_label"], asked))
    assert log == [
        ("Sat 21:00 IST", ["checkin_feeling", "checkin_walk"]),
        ("Sun 07:30 IST", []),
        ("Sun 08:30 IST", ["checkin_feeling"]),
        ("Sun 21:00 IST", ["checkin_walk"]),
    ], log
    assert [(a["kind"], a["value"]) for a in rows(client, "SELECT kind, value FROM activity_events ORDER BY id")] == [
        ("feeling", "good"), ("walk", "walked"), ("feeling", "good"), ("walk", "walked"),
    ]
    assert alert_count(client) == 0
    asked_rows = rows(client, "SELECT day, kind FROM checkin_asked ORDER BY id")
    assert len(asked_rows) == 4 and len({(a["day"], a["kind"]) for a in asked_rows}) == 4


# -- plan(): the rules, without a call -----------------------------------------------------------------------------


def plan_for(rx_open, *, switches=None, lunch="08:00", before=None, volunteered=None, heard=None, at_hour=21):
    """Agree the setup, make the 21:00 call, then ask checkins.plan what it would ask."""
    client = open_chat_client(rx_open)
    agree_setup(client)
    next_slot(client)
    db = connect(client.app.state.settings.db_path)
    try:
        db.execute("UPDATE patients SET lunch = ?", (lunch,))
        if switches is not None:
            db.execute(
                "INSERT OR REPLACE INTO patient_settings (patient_id, feeling, walk_water, updated_at) VALUES (1, ?, ?, 'x')", switches
            )
        for kind, day_offset in before or []:
            day = (client.app.state.clock.now().astimezone(IST).date() + timedelta(days=day_offset)).isoformat()
            db.execute("INSERT INTO checkin_asked (day, kind, call_id, asked_at) VALUES (?, ?, 1, 'x')", (day, kind))
        for kind, value in volunteered or []:
            db.execute(
                "INSERT INTO activity_events (patient_id, kind, value, at) VALUES (1, ?, ?, ?)",
                (kind, value, client.app.state.clock.now().isoformat()),
            )
        db.commit()
        row = db.execute("SELECT * FROM calls ORDER BY id DESC LIMIT 1").fetchone()
        patient = dict(db.execute("SELECT * FROM patients WHERE id = 1").fetchone())
        return checkins.plan(db, row, patient, client.app.state.clock.now(), heard, REF)
    finally:
        db.close()


def test_plan_asks_feeling_and_walk_on_the_last_call_after_lunch(rx_open):
    assert plan_for(rx_open) == ("feeling", "walk")


def test_water_is_asked_when_the_feeling_question_is_not(rx_open):
    assert plan_for(rx_open, volunteered=[("feeling", "good")]) == ("walk", "water")


def test_water_is_not_asked_two_days_running(rx_open):
    assert plan_for(rx_open, volunteered=[("feeling", "good")], before=[("water", -1)]) == ("walk",)


def test_one_already_asked_today_leaves_room_for_one(rx_open):
    assert plan_for(rx_open, before=[("feeling", 0)]) == ("walk",)


def test_two_already_asked_today_asks_nothing(rx_open):
    assert plan_for(rx_open, before=[("feeling", 0), ("walk", 0)]) == ()


def test_a_question_asked_today_is_never_asked_again(rx_open):
    assert plan_for(rx_open, before=[("walk", 0)]) == ("feeling",)


def test_the_feeling_switch_gates_only_the_feeling_question(rx_open):
    assert plan_for(rx_open, switches=(0, 1)) == ("walk", "water")


def test_the_walk_water_switch_gates_walk_and_water(rx_open):
    assert plan_for(rx_open, switches=(1, 0)) == ("feeling",)


def test_both_switches_off_asks_nothing(rx_open):
    assert plan_for(rx_open, switches=(0, 0)) == ()


def test_before_lunch_no_feeling_question(rx_open):
    assert plan_for(rx_open, lunch="22:00") == ("walk", "water")


def test_a_walk_volunteered_today_is_not_asked_again(rx_open):
    assert plan_for(rx_open, volunteered=[("walk", "walked")]) == ("feeling", "water")


def test_a_walk_said_in_the_very_reply_is_not_asked(rx_open):
    assert plan_for(rx_open, heard="I took it and I went for a walk") == ("feeling", "water")


def test_a_feeling_said_in_the_very_reply_is_not_asked(rx_open):
    assert plan_for(rx_open, heard="taken, I feel good") == ("walk", "water")


def test_no_call_consent_asks_nothing(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    next_slot(client)
    db = connect(client.app.state.settings.db_path)
    try:
        patient = dict(db.execute("SELECT * FROM patients WHERE id = 1").fetchone())
        patient["consent_calls"] = 0
        row = db.execute("SELECT * FROM calls ORDER BY id DESC LIMIT 1").fetchone()
        assert checkins.plan(db, row, patient, client.app.state.clock.now()) == ()
    finally:
        db.close()


def test_the_replay_survives_a_restart(rx_open):
    """The questions asked are read back from checkin_asked, so a reloaded call shows the same question."""
    client = open_chat_client(rx_open)
    call_id, turn = ring(client)
    done = dose_reply(client, call_id, "taken", turn["version"]).json()
    db = connect(client.app.state.settings.db_path)
    try:
        row = db.execute("SELECT * FROM calls WHERE id = ?", (call_id,)).fetchone()
        from app.calls import dose_store

        shown = dose_store.current_turn(db, row, REF)
    finally:
        db.close()
    assert [s.phrase_id for s in shown.say] == last_say(done)
    assert [o.id for o in shown.options] == ["ci_yes", "ci_no", "skip"]


def test_hindi_check_in_labels_and_lines_exist():
    for kind in ("feeling", "walk", "water"):
        assert REF.phrases["hi"][f"checkin_{kind}"] != REF.phrases["en"][f"checkin_{kind}"]
    assert [o.label for o in dose.step_options("checkin_walk", "hi")] == ["हाँ", "आज नहीं", "आगे बढ़ें"]


def test_the_plain_yes_no_reader():
    cases = [("feeling", "I'm fine", "ci_yes"), ("feeling", "I feel tired", "ci_no"), ("walk", "yes", "ci_yes"), ("walk", "no", "ci_no"),
             ("walk", "haan", "ci_yes"), ("water", "nahi", "ci_no"), ("water", "I drank water", "ci_yes"), ("walk", "hmm", "unclear")]
    for kind, text, want in cases:
        assert checkins.meaning(text, kind, REF, DATA) == want, (kind, text)


# -- caregiver-like replies at the dose questions -------------------------------------------------------------------


def test_a_headache_at_the_medicine_question_is_acknowledged_then_asked_again_gently(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("I'm having a lot of headache"))
    call_id, turn = ring(client)
    out = voice(client, call_id, turn["version"]).json()
    ids = last_say(out)
    assert ids == ["sym_alert", "in_escalate"], ids  # the caregiver is told; the dose question is not asked next
    assert out["ended"] is False and [o["id"] for o in out["options"]] == ["esc_doctor", "esc_hospital", "esc_no"]
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "calling"  # not a failed answer, not a dose
    feeling = rows(client, "SELECT kind, value, label FROM activity_events")
    assert [(f["kind"], f["value"], f["label"]) for f in feeling] == [("feeling", "unwell", "headache")]
    # the reply stored every spoken line as its own row
    nadi = rows(client, f"SELECT phrase_id FROM call_turns WHERE call_id = {call_id} AND speaker = 'nadi' ORDER BY seq")
    assert [base([n["phrase_id"]])[0] for n in nadi][-2:] == ["sym_alert", "in_escalate"]


def test_not_taken_and_a_headache_is_acknowledged_and_the_recall_still_happens(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("I did not take it, I'm feeling a lot of headache"))
    call_id, turn = ring(client)
    out = voice(client, call_id, turn["version"]).json()
    assert last_say(out)[0] == "sym_alert"  # the symptom comes first: the caregiver is told, the choice is offered
    assert ("feeling", "headache") in [(a["kind"], a["label"]) for a in rows(client, "SELECT kind, label FROM activity_events")]


def test_took_it_and_very_tired_records_both_the_dose_and_the_tiredness(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("I took it. I am feeling very tired though"))
    call_id, turn = ring(client)
    out = voice(client, call_id, turn["version"]).json()
    assert last_say(out)[:2] == ["dose_taken", "ack_feeling_tired"]  # the dose line first (calls/compose.py)
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] == "taken"
    assert [a["label"] for a in rows(client, "SELECT label FROM activity_events WHERE kind = 'feeling'")] == ["tired"]
    intents = [c["intent"] for c in rows(client, "SELECT intent FROM call_events")]
    assert "took_dose" in intents and "feeling" in intents


def test_a_second_mood_reply_in_one_call_never_repeats_a_sentence(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("I'm having a lot of headache", "my head hurts a lot"))
    call_id, turn = ring(client)
    first = voice(client, call_id, turn["version"]).json()
    second = voice(client, call_id, first["version"]).json()
    first_texts = {s["text"] for s in first["say"]}
    assert not first_texts & {s["text"] for s in second["say"]}


def test_hindi_mood_reply_is_acknowledged_in_hindi():
    ids = checkins.ack_ids(mem(), "mujhe bahut thakan lag rahi hai", REF, "hi", 0, DATA)
    assert base(ids)[:2] == ["ack_feeling_tired", "ack_noted"]
    assert all(REF.phrases["hi"][i] for i in ids)


# -- one reader, every line logged, silence ------------------------------------------------------------------------

READER_CASES = [
    # (reading the call derived, spoken words, expected call_event intents, expected (kind, value) activity)
    ("not_eaten", "I did not have my dinner", {"skipped_meal"}, [("meal", "skipped")]),
    ("not_eaten", "maine abhi dinner nahi kiya", {"skipped_meal"}, [("meal", "skipped")]),
    ("not_eaten", "मैंने अभी डिनर नहीं किया", {"skipped_meal"}, [("meal", "skipped")]),
    ("eaten", "Hi Nadi, I had my dinner", {"ate"}, [("meal", "ate")]),
    ("eaten", "haan maine khana kha liya", {"ate"}, [("meal", "ate")]),
    ("eaten", "हाँ खा लिया", {"ate"}, [("meal", "ate")]),
    ("taken", "I took it. I am feeling very tired though", {"took_dose", "feeling"}, [("feeling", "unwell")]),
    ("taken", "haan le li, bahut thakan lag rahi hai", {"took_dose", "feeling"}, [("feeling", "unwell")]),
    ("taken", "हाँ ले ली", {"took_dose"}, []),
    ("not_yet", "I did not take it, I'm feeling a lot of headache", {"missed_dose", "feeling"}, [("feeling", "unwell")]),
    ("not_yet", "abhi nahi", {"missed_dose"}, []),
]


@pytest.mark.parametrize("reading,text,intents,activity", READER_CASES)
def test_the_record_uses_the_meaning_the_call_derived(reading, text, intents, activity):
    conn = mem()
    out = events.process_transcript(conn, PATIENT, 1, text, "en", NOW, REF, DATA, reading=reading)
    got_intents = {r["intent"] for r in conn.execute("SELECT intent FROM call_events")}
    assert intents <= got_intents and "other" not in got_intents, got_intents
    got = [(r["kind"], r["value"]) for r in conn.execute("SELECT kind, value FROM activity_events")]
    assert got == activity
    assert out == [] and conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 0  # a not-eaten reading is no missed-meal alert


def test_a_plain_not_yet_is_not_a_skipped_meal_alert_but_the_patients_own_skip_words_still_alert():
    conn = mem()
    events.process_transcript(conn, PATIENT, 1, "aaj khana nahi khaya", "hi", NOW, REF, DATA, reading="not_eaten")
    assert conn.execute("SELECT COUNT(*) FROM alerts WHERE type = 'missed_meal'").fetchone()[0] == 1


def test_every_spoken_line_of_the_opening_is_its_own_row(rx_open):
    client = open_chat_client(rx_open)
    call_id, turn = ring(client)
    nadi = rows(client, f"SELECT seq, phrase_id FROM call_turns WHERE call_id = {call_id} AND speaker = 'nadi' ORDER BY seq")
    assert [n["phrase_id"] for n in nadi][:2] == ["dose_greet", "dose_meal_ask"]
    assert [n["seq"] for n in nadi][:2] == [1, 2]


def test_two_silences_at_the_meal_question_bridge_to_the_medicines(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    rang = next_slot(client)
    first = client.post(f"/api/calls/{rang['call_id']}/answer").json()
    one = dose_reply(client, rang["call_id"], dose.NO_SPEECH, first["version"]).json()
    two = dose_reply(client, rang["call_id"], dose.NO_SPEECH, one["version"]).json()
    assert [s["phrase_id"] for s in two["say"]] == ["dose_bridge_meds", "dose_meds"]
    assert two["say"][0]["text"] == "That's alright. Let me ask about your medicines instead."
    assert [o["id"] for o in two["options"]] == ["taken", "not_yet"]
