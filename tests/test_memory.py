"""Recency memory (app/memory.py): what Nadi remembers for 72 hours from rows already stored, asked about once, never invented.

Unit tests read and write the real schema through the `client` fixture's database; the call tests drive the inbound call and
the dose call through the API. Demo mode, no key.
"""

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app import memory
from app.alerts.service import create_alert
from app.ask import ask as ask_nadi
from app.ask import router as ask_router
from app.calls import checkins, events
from app.clock import IST
from app.db.connection import connect
from app.refdata.loader import get_reference_data
from tests.test_dose_flow import agree_setup, next_slot, reach_meds
from tests.test_dose_flow import rows as dose_rows
from tests.test_dose_flow import said as dose_said
from tests.test_inbound_call import dial, rows, setup, talk
from tests.test_inbound_call import said
from tests.test_setup_flow import open_chat_client

REF = get_reference_data(Path("data"))
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=IST)
PATIENT = {"id": 1, "consent_caregiver_view": 1, "consent_calls": 1, "caregiver_name": "Ravi", "language": "en"}


def db(client):
    return connect(client.app.state.settings.db_path)


def seed_symptom(conn, hours_ago: float, label="headache", *, alert=True, status="open", call_id=None, now=NOW):
    """A symptom reported `hours_ago` before `now`: the feeling row, and (by default) the family note the call wrote."""
    at = now - timedelta(hours=hours_ago)
    conn.execute("INSERT INTO activity_events (patient_id, kind, value, call_id, at, label) VALUES (1, 'feeling', 'unwell', ?, ?, ?)",
                 (call_id, at.isoformat(), label))
    alert_id = None
    if alert:
        made = create_alert(conn, type="family_message", severity="warning", now_iso=at.isoformat(), subject=f"symptom:{label}",
                            title="t", body="b", kind="family_message")
        alert_id = made.id
        if status != "open":
            conn.execute("UPDATE alerts SET status = ? WHERE id = ?", (status, alert_id))
    conn.commit()
    return alert_id


def seed_call(conn, kind="inbound", state="ended", now=NOW) -> int:
    cur = conn.execute("INSERT INTO calls (patient_id, direction, kind, language, state, created_at) VALUES (1, 'inbound', ?, 'en', ?, ?)",
                       (kind, state, now.isoformat()))
    conn.commit()
    return int(cur.lastrowid)


# -- recency ------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("hours,weight", [(1, "fresh"), (23, "fresh"), (25, "aging"), (71, "aging")])
def test_recency_weights_inside_the_window(client, hours, weight):
    conn = db(client)
    seed_symptom(conn, hours)
    ctx = memory.recent_context(conn, PATIENT, NOW)
    assert [(i.symptom, i.weight) for i in ctx.items] == [("headache", weight)]
    assert ctx.items[0].caregiver_told is True and ctx.items[0].status == "open"


def test_an_item_older_than_72_hours_is_ignored_and_never_followed_up(client):
    conn = db(client)
    seed_symptom(conn, 73)
    ctx = memory.recent_context(conn, PATIENT, NOW)
    assert ctx.items == () and ctx.ignored_older >= 1
    assert memory.pick_followup(ctx) == memory.Choice(None, "no_items")


def test_no_items_means_no_followup_and_a_reason(client):
    ctx = memory.recent_context(db(client), PATIENT, NOW)
    choice = memory.pick_followup(ctx)
    assert choice.item is None and choice.reason == "no_items"


def test_items_carry_the_escalation_choice_the_patient_made(client):
    setup(client)
    conn = db(client)
    call_id = seed_call(conn)
    seed_symptom(conn, 2, call_id=call_id)
    conn.execute("INSERT INTO call_turns (call_id, seq, speaker, intent, created_at) VALUES (?, 1, 'patient', 'escalate_doctor', ?)", (call_id, NOW.isoformat()))
    conn.commit()
    assert memory.recent_context(conn, PATIENT, NOW).items[0].escalation == "doctor"


def test_without_an_alert_the_caregiver_is_not_told(client):
    conn = db(client)
    seed_symptom(conn, 3, alert=False)
    item = memory.recent_context(conn, PATIENT, NOW).items[0]
    assert item.caregiver_told is False and item.status is None


def test_urgent_and_mild_symptoms_are_not_followed_up_as_symptoms(client):
    conn = db(client)
    seed_symptom(conn, 3, "tired", alert=False)
    seed_symptom(conn, 3, "chest_pain", alert=False)
    assert memory.recent_context(conn, PATIENT, NOW).items == ()


def test_an_open_urgent_alert_is_never_followed_up_but_an_acknowledged_one_is(client):
    conn = db(client)
    made = create_alert(conn, type="urgent", severity="urgent", now_iso=(NOW - timedelta(hours=5)).isoformat(), title="u", body="b", subject="u1")
    conn.commit()
    ctx = memory.recent_context(conn, PATIENT, NOW)
    assert memory.pick_followup(ctx) == memory.Choice(None, "urgent_not_acknowledged")
    conn.execute("UPDATE alerts SET status = 'handled' WHERE id = ?", (made.id,))
    conn.commit()
    choice = memory.pick_followup(memory.recent_context(conn, PATIENT, NOW))
    assert choice.item is not None and choice.item.kind == "urgent" and choice.item.handled
    assert memory.followup_phrase_id(choice.item, 4, REF.phrases["en"]) == "fu_urgent"


def test_only_the_newest_item_of_a_symptom_is_asked_about(client):
    conn = db(client)
    seed_symptom(conn, 40)
    seed_symptom(conn, 3)
    ctx = memory.recent_context(conn, PATIENT, NOW)
    assert [i.superseded for i in ctx.items] == [False, True]
    assert memory.pick_followup(ctx).item is ctx.items[0]


def test_the_handled_variant_is_used_when_the_caregiver_has_acted(client):
    conn = db(client)
    seed_symptom(conn, 5, status="handled")
    item = memory.pick_followup(memory.recent_context(conn, PATIENT, NOW)).item
    assert item.handled and memory.followup_phrase_id(item, 0, REF.phrases["en"]) == "fu_handled"
    say = memory.followup_say(REF, "en", "fu_handled", item.symptom, item.when)
    assert "caregiver has seen" in say.text and "headache" in say.text


# -- asked once ---------------------------------------------------------------------------------------------------------


def test_a_followup_is_asked_once_per_item_and_once_per_call(client):
    setup(client)
    conn = db(client)
    seed_symptom(conn, 5)
    first, second = seed_call(conn), seed_call(conn)
    call_a = conn.execute("SELECT * FROM calls WHERE id = ?", (first,)).fetchone()
    call_b = conn.execute("SELECT * FROM calls WHERE id = ?", (second,)).fetchone()
    assert memory.plan_followup(conn, call_a, PATIENT, NOW, REF).item is not None
    assert memory.plan_followup(conn, call_a, PATIENT, NOW, REF).reason == "already_planned"  # one per call, idempotent
    other = memory.plan_followup(conn, call_b, PATIENT, NOW, REF)
    assert other.item is None and other.reason == "already_followed_up"  # one per item
    assert conn.execute("SELECT COUNT(*) FROM memory_followups").fetchone()[0] == 1


def test_the_variants_rotate_by_call_in_both_languages(client):
    conn = db(client)
    seed_symptom(conn, 5)
    item = memory.recent_context(conn, PATIENT, NOW).items[0]
    for lang in ("en", "hi"):
        ids = {memory.followup_phrase_id(item, n, REF.phrases[lang]) for n in range(6)}
        assert ids == {"fu_open", "fu_open_2", "fu_open_3"}
        texts = {memory.followup_say(REF, lang, i, "headache", item.when).text for i in ids}
        assert len(texts) == 3 and not any("{" in t for t in texts)


def test_every_symptom_and_time_word_fills_every_followup_phrase_in_both_languages():
    ids = [e.id for e in __import__("app.symptoms", fromlist=["entries"]).entries() if e.tier == "notify"]
    for lang in ("en", "hi"):
        for phrase_id in [k for k in REF.phrases[lang] if k.startswith(("fu_", "mem_"))]:
            for symptom in ids:
                for when in ("today_morning", "today_afternoon", "today_evening", "today_night", "yesterday", "days"):
                    text = memory.followup_say(REF, lang, phrase_id, symptom, when).text if phrase_id.startswith("fu_") else \
                        memory.fill(REF.phrases[lang][phrase_id], symptom=memory.spoken_symptom(symptom, lang), when=memory.spoken_when(when, lang))
                    assert "{" not in text, (lang, phrase_id, symptom, when, text)
    assert set(k for k in REF.phrases["en"] if k.startswith(("fu_", "mem_"))) == set(k for k in REF.phrases["hi"] if k.startswith(("fu_", "mem_")))


def test_relative_time_words():
    assert memory.when_key(NOW - timedelta(hours=1), NOW) == "today_morning"
    assert memory.when_key(NOW - timedelta(hours=20), NOW) == "yesterday"
    assert memory.when_key(NOW - timedelta(hours=60), NOW) == "days"
    assert memory.spoken_when("yesterday", "hi") == "कल"


# -- better versus worse answers ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("text,expected", [
    ("much better now", "better"), ("it is gone", "better"), ("yes I am fine", "better"), ("अब आराम है", "better"), ("bahut accha", "better"),
    ("still the same", "same"), ("it is worse", "same"), ("not better", "same"), ("abhi bhi waisa hi", "same"), ("वैसा ही है", "same"), ("no", "same"),
    ("hmm", "unclear"), ("", "unclear"),
])
def test_followup_answers_are_read_by_word_lists(text, expected):
    assert checkins.followup_meaning(text, REF) == expected


# -- the inbound call ---------------------------------------------------------------------------------------------------


def report_headache(client, lang="en"):
    """An inbound call where she reports a headache, says no to doctor/hospital, and says goodbye. Returns (call id, closing turn)."""
    call_id = dial(client)["call_id"]
    sym = talk(client, call_id, text="बहुत सिर दर्द" if lang == "hi" else "I have a headache")
    assert [o["id"] for o in sym["options"]] == ["doctor", "hospital", "no"]
    talk(client, call_id, option="no")
    return call_id, talk(client, call_id, text="Bye" if lang == "en" else "अलविदा")


def test_the_closing_line_after_a_symptom_says_the_caregiver_was_told(client):
    setup(client)
    _, bye = report_headache(client)
    assert said(bye) == "I have told your caregiver about your headache. Take care." and bye["ended"] is True


def test_the_closing_line_in_hindi(client):
    setup(client, "hi")
    _, bye = report_headache(client, "hi")
    assert said(bye) == "मैंने आपके देखभाल करने वाले को सिर दर्द के बारे में बता दिया है। अपना ध्यान रखिए।"


def test_consent_off_the_closing_line_never_claims_the_caregiver_was_told(client):
    setup(client)
    conn = db(client)
    conn.execute("UPDATE patients SET consent_caregiver_view = 0")
    conn.commit()
    _, bye = report_headache(client)
    assert "told your caregiver" not in said(bye) and said(bye) == "Okay. Take care. Goodbye."
    assert not rows(client, "SELECT 1 FROM alerts WHERE type = 'family_message'")


def test_a_followup_opens_the_next_inbound_call_then_goodbye_is_plain(client):
    setup(client)
    clock = client.app.state.clock
    clock.jump_to(NOW.astimezone().replace(hour=9))
    report_headache(client)
    clock.jump_to(clock.now() + timedelta(hours=28))  # the next day
    call_id = dial(client)["call_id"]
    opening = talk(client, call_id, silence=True)
    assert "your headache" in said(opening)
    assert opening["ended"] is False and said(opening).startswith("Hello") and opening["say"][1]["phrase_id"] in ("fu_open", "fu_open_2", "fu_open_3")
    before = len(rows(client, "SELECT id FROM alerts"))
    better = talk(client, call_id, text="it is much better now")
    assert said(better).startswith("I'm glad you're feeling good.") and "I am still here" in said(better)
    assert len(rows(client, "SELECT id FROM alerts")) == before  # better: no alert
    assert rows(client, "SELECT answer FROM memory_followups")[0]["answer"] == "better"
    talk(client, call_id, text="bye")
    again = dial(client)["call_id"]  # asked once only: the next call greets normally
    assert said(talk(client, again, silence=True)) == "Hello, this is Nadi. How can I help you?"


def test_a_followup_only_when_she_is_silent_first(client):
    setup(client)
    clock = client.app.state.clock
    report_headache(client)
    clock.jump_to(clock.now() + timedelta(hours=3))
    call_id = dial(client)["call_id"]
    heard = talk(client, call_id, text="what time is it")
    assert "headache" not in said(heard) and not rows(client, "SELECT 1 FROM memory_followups")


def test_same_answer_the_same_day_does_not_make_a_second_alert_and_says_so(client):
    setup(client)
    clock = client.app.state.clock
    report_headache(client)
    count = len(rows(client, "SELECT id FROM alerts WHERE type = 'family_message'"))
    clock.jump_to(clock.now() + timedelta(minutes=30))
    call_id = dial(client)["call_id"]
    opening = talk(client, call_id, silence=True)
    assert "headache" in said(opening)
    again = talk(client, call_id, text="still the same")
    assert said(again).startswith("I have already told your caregiver about your headache.")
    assert [o["id"] for o in again["options"]] == ["doctor", "hospital", "no"]
    assert len(rows(client, "SELECT id FROM alerts WHERE type = 'family_message'")) == count
    assert rows(client, "SELECT count FROM alerts WHERE type = 'family_message'")[0]["count"] == 2  # the existing note was bumped
    talk(client, call_id, option="no")
    assert said(talk(client, call_id, text="bye")) == "I have told your caregiver about your headache. Take care."


def test_worse_the_next_day_raises_a_new_note_and_asks_the_doctor_question(client):
    setup(client)
    clock = client.app.state.clock
    clock.jump_to(NOW.astimezone().replace(hour=9))
    report_headache(client)
    clock.jump_to(clock.now() + timedelta(hours=28))
    call_id = dial(client)["call_id"]
    talk(client, call_id, silence=True)
    worse = talk(client, call_id, text="it is worse")
    assert said(worse).startswith("I am sorry you feel that way. I am letting your caregiver know right now.")
    assert len(rows(client, "SELECT id FROM alerts WHERE type = 'family_message'")) == 2
    assert [o["id"] for o in worse["options"]] == ["doctor", "hospital", "no"]


def test_the_followup_in_hindi(client):
    setup(client, "hi")
    clock = client.app.state.clock
    clock.jump_to(NOW.astimezone().replace(hour=9))
    report_headache(client, "hi")
    clock.jump_to(clock.now() + timedelta(hours=28))
    call_id = dial(client)["call_id"]
    opening = talk(client, call_id, silence=True)
    assert "सिर दर्द" in said(opening) and opening["say"][0]["phrase_id"] == "dose_greet"
    better = talk(client, call_id, text="अब आराम है")
    assert said(better).startswith("मुझे खुशी है कि आप अच्छा महसूस कर रहे हैं।")


def test_an_unclear_answer_moves_on_and_marks_it_asked(client):
    setup(client)
    clock = client.app.state.clock
    report_headache(client)
    clock.jump_to(clock.now() + timedelta(hours=3))
    call_id = dial(client)["call_id"]
    talk(client, call_id, silence=True)
    assert rows(client, "SELECT COUNT(*) AS n FROM memory_followups")[0]["n"] == 1
    reply = talk(client, call_id, text="what is the date today")
    assert "headache" not in said(reply)
    assert rows(client, "SELECT answer FROM memory_followups")[0]["answer"] == "unclear"


# -- Ask Nadi answers from the alert rows -------------------------------------------------------------------------------


@pytest.mark.parametrize("text,leaf", [
    ("did you tell my son", "memory.told_family"), ("have you informed my family", "memory.told_family"),
    ("kya aapne bete ko bataya", "memory.told_family"), ("क्या आपने बेटे को बताया", "memory.told_family"),
    ("what did I tell you", "memory.what_told"), ("maine kya bataya tha", "memory.what_told"), ("मैंने क्या बताया था", "memory.what_told"),
    ("have you informed the doctor", "memory.told_doctor"), ("doctor ko bataya kya", "memory.told_doctor"),
    ("tell my son to call me", "reach_family"),  # the old family relay is untouched
])
def test_the_router_knows_the_memory_questions(text, leaf):
    assert ask_router.route(text, REF).intent == leaf


def ask_line(conn, text, lang="en", patient=None, now=NOW):
    patient = {**PATIENT, "language": lang, **(patient or {})}
    return ask_nadi(conn, patient, text, now=now, ref=REF).text


def test_did_you_tell_my_son_is_answered_from_the_alert_row(client):
    conn = db(client)
    seed_symptom(conn, 2)
    assert ask_line(conn, "did you tell my son") == "Yes, I told Ravi this morning about your headache."
    assert ask_line(conn, "kya aapne bete ko bataya", "hi") == "हाँ, मैंने Ravi को आज सुबह सिर दर्द के बारे में बताया था।"


def test_the_handled_answer_says_the_caregiver_has_seen_it(client):
    conn = db(client)
    seed_symptom(conn, 26, status="handled")
    assert ask_line(conn, "did you tell my family") == "Yes, I told Ravi yesterday about your headache. They have seen it."


def test_nothing_told_means_i_have_not_told_anyone(client):
    conn = db(client)
    assert ask_line(conn, "did you tell my son") == "I have not told anyone about that."
    assert ask_line(conn, "did you tell my son", "hi") == "मैंने इस बारे में अभी तक किसी को नहीं बताया है।"


def test_consent_off_never_claims_the_caregiver_was_told(client):
    conn = db(client)
    seed_symptom(conn, 2, alert=False)  # no caregiver-view consent: no note exists
    assert ask_line(conn, "did you tell my son", patient={"consent_caregiver_view": 0}) == "I have not told anyone about that."
    seed_symptom(conn, 3)  # even with a stale note on file, consent off means it is not claimed
    assert ask_line(conn, "did you tell my son", patient={"consent_caregiver_view": 0}) == "I have not told anyone about that."


def test_what_did_i_tell_you(client):
    conn = db(client)
    assert ask_line(conn, "what did I tell you") == "I do not have anything recent from you."
    seed_symptom(conn, 30, "knee_pain")
    assert ask_line(conn, "what did I tell you") == "You told me yesterday about your knee pain."
    assert ask_line(conn, "मैंने क्या बताया था", "hi") == "आपने मुझे कल घुटने का दर्द के बारे में बताया था।"


def test_have_you_informed_the_doctor_never_claims_a_doctor_was_called(client):
    conn = db(client)
    assert "I have not contacted your doctor" in ask_line(conn, "have you informed the doctor")
    create_alert(conn, type="family_message", severity="warning", now_iso=(NOW - timedelta(hours=2)).isoformat(), subject="doctor:9", title="d",
                 body="d", kind="family_message")
    conn.commit()
    assert ask_line(conn, "have you informed the doctor") == "I asked Ravi this morning to contact your doctor. I cannot call a doctor myself."


def test_old_items_are_not_remembered_by_ask_nadi(client):
    conn = db(client)
    seed_symptom(conn, 80)
    assert ask_line(conn, "did you tell my son") == "I have not told anyone about that."


def test_the_ask_page_route_answers_memory_questions(client):
    setup(client)
    res = client.post("/api/app/ask", json={"text": "did you tell my son"})
    assert res.status_code == 200, res.text
    assert res.json()["answer"] == "I have not told anyone about that."


# -- the dose call ------------------------------------------------------------------------------------------------------


def seed_before_dose(client, status="open"):
    """A headache reported at 10:00 on the day of the dose call (the app clock starts at 15:00, the next slot is in the evening)."""
    conn = db(client)
    now = client.app.state.clock.now()
    return seed_symptom(conn, 5, now=now, status=status)


def test_a_dose_call_opens_with_the_followup_before_the_first_routine_question(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    seed_before_dose(client)
    call_id = next_slot(client)["call_id"]
    turn = client.post(f"/api/calls/{call_id}/answer").json()
    texts = [s["text"] for s in turn["say"]]
    assert texts[0].startswith("Hello") and "your headache" in " ".join(texts) and turn["say"][1]["phrase_id"].startswith("fu_")
    assert [o["id"] for o in turn["options"]] == ["fu_better", "fu_same"]
    assert not any("Have you taken" in t or "Did you have" in t for t in texts)  # the routine question waits
    # better: a glad line, no alert, and now the routine question
    alerts_before = len(dose_rows(client, "SELECT id FROM alerts"))
    nxt = client.post(f"/api/calls/{call_id}/dose-reply", json={"option_id": "fu_better", "expected_version": turn["version"]}).json()
    assert dose_said(nxt).startswith("I'm glad you're feeling good.")
    assert [o["id"] for o in nxt["options"]] in (["eaten", "not_eaten"], ["taken", "not_yet"])
    assert len(dose_rows(client, "SELECT id FROM alerts")) == alerts_before
    assert dose_rows(client, "SELECT answer FROM memory_followups")[0]["answer"] == "better"


def test_a_replayed_dose_call_says_the_same_followup_line(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    seed_before_dose(client)
    call_id = next_slot(client)["call_id"]
    first = client.post(f"/api/calls/{call_id}/answer").json()
    phone = client.get("/api/phone/state").json()["call"]["turn"]
    assert [s["text"] for s in phone["say"]] == [s["text"] for s in first["say"]]


def test_dose_followup_same_is_not_a_second_alert_and_the_close_names_the_symptom(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    seed_before_dose(client)
    count = len(dose_rows(client, "SELECT id FROM alerts WHERE type = 'family_message'"))
    call_id = next_slot(client)["call_id"]
    turn = client.post(f"/api/calls/{call_id}/answer").json()
    same = client.post(f"/api/calls/{call_id}/dose-reply", json={"option_id": "fu_same", "expected_version": turn["version"]}).json()
    assert dose_said(same).startswith("I have already told your caregiver about your headache.")
    assert [o["id"] for o in same["options"]] == ["esc_doctor", "esc_hospital", "esc_no"]
    assert len(dose_rows(client, "SELECT id FROM alerts WHERE type = 'family_message'")) == count
    back = client.post(f"/api/calls/{call_id}/dose-reply", json={"option_id": "esc_no", "expected_version": same["version"]}).json()
    assert "Your caregiver knows" in dose_said(back) and [o["id"] for o in back["options"]] != ["fu_better", "fu_same"]
    version = back["version"]
    if [o["id"] for o in back["options"]] == ["eaten", "not_eaten"]:
        back = client.post(f"/api/calls/{call_id}/dose-reply", json={"option_id": "eaten", "expected_version": version}).json()
        version = back["version"]
    if [o["id"] for o in back["options"]] == ["skip"]:
        back = client.post(f"/api/calls/{call_id}/dose-reply", json={"option_id": "skip", "expected_version": version}).json()
        version = back["version"]
    done = client.post(f"/api/calls/{call_id}/dose-reply", json={"option_id": "not_yet", "expected_version": version}).json()
    assert done["ended"] is True
    assert "I have told your caregiver about your headache. Take care." in dose_said(done)
    assert "Goodbye" not in dose_said(done)


def test_a_dose_call_without_recent_symptoms_is_unchanged(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    call_id = next_slot(client)["call_id"]
    turn = client.post(f"/api/calls/{call_id}/answer").json()
    assert [o["id"] for o in turn["options"]] in (["eaten", "not_eaten"], ["taken", "not_yet"])
    assert not dose_rows(client, "SELECT 1 FROM memory_followups")


def test_the_dose_closing_never_claims_a_caregiver_who_cannot_see_alerts(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    conn = db(client)
    conn.execute("UPDATE patients SET consent_caregiver_view = 0")
    conn.commit()
    call_id = next_slot(client)["call_id"]
    turn = reach_meds(client, call_id)
    done = client.post(f"/api/calls/{call_id}/dose-reply", json={"option_id": "not_yet", "expected_version": turn["version"]}).json()
    assert "told your caregiver" not in dose_said(done)


# -- the trace ----------------------------------------------------------------------------------------------------------


def test_the_trace_records_the_items_considered_and_why_none(client, monkeypatch):
    from app import debug_trace

    setup(client)
    conn = db(client)
    seen = {}
    monkeypatch.setattr(debug_trace, "reading", lambda **fields: seen.update(fields))
    call_id = seed_call(conn)
    call = conn.execute("SELECT * FROM calls WHERE id = ?", (call_id,)).fetchone()
    memory.plan_followup(conn, call, PATIENT, NOW, REF)
    assert seen["memory"]["followup"] is None and seen["memory"]["why"] == "no_items"
    seed_symptom(conn, 4)
    second = conn.execute("SELECT * FROM calls WHERE id = ?", (seed_call(conn),)).fetchone()
    memory.plan_followup(conn, second, PATIENT, NOW, REF)
    assert seen["memory"]["why"] == "chosen" and seen["memory"]["items"][0]["symptom"] == "headache"


def seed_urgent(conn, hours_ago: float, label="chest_pain", *, now=NOW, quote=None):
    """An urgent report `hours_ago` before `now`: the urgent alert, and the feeling row the call records with its symptom label."""
    at = now - timedelta(hours=hours_ago)
    conn.execute("INSERT INTO activity_events (patient_id, kind, value, at, label) VALUES (1, 'feeling', 'unwell', ?, ?)", (at.isoformat(), label))
    create_alert(conn, type="urgent", severity="urgent", now_iso=at.isoformat(), subject="urgent", title="u", body="b", kind="urgent", quote=quote)
    conn.commit()


def test_a_chest_pain_just_reported_is_named_before_an_older_knee_pain(client):
    conn = db(client)
    seed_symptom(conn, 48, "knee_pain")  # the old story from the demo history
    seed_urgent(conn, 0.2)  # chest pain a few minutes ago
    ctx = memory.recent_context(conn, PATIENT, NOW)
    assert ctx.items[0].kind == "urgent" and ctx.items[0].symptom == "chest_pain"
    assert ask_line(conn, "what did I tell you") == "You told me this morning about your chest pain."
    assert "chest pain" in ask_line(conn, "did you tell my son")
    assert "knee" not in ask_line(conn, "did you tell my son")
    assert "सीने में दर्द" in ask_line(conn, "what did I tell you", "hi")


def test_an_urgent_alert_without_a_feeling_row_is_named_from_its_quote(client):
    conn = db(client)
    seed_urgent_quote = "I have chest pain"
    at = NOW - timedelta(hours=1)
    create_alert(conn, type="urgent", severity="urgent", now_iso=at.isoformat(), subject="urgent", title="u", body="b", kind="urgent",
                 quote=seed_urgent_quote)
    conn.commit()
    ctx = memory.recent_context(conn, PATIENT, NOW)
    assert ctx.items[0].symptom == "chest_pain"
