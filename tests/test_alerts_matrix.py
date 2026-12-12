"""The alert matrix: every alert type through the one writer, the routes and the tabs (docs/ALERTS.md is the readable table).

Table-driven over ALERT_TYPES: creation, dedup count bump, routing tab, the three actions persisting, the status filter on
both GET endpoints, consent gating, Hindi text, and the family's settings toggles. The realistic flows (a call, a heartbeat
tick, a settings save) are the second half of the file and use the virtual clock.
"""

import asyncio
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from app import profile_flags
from app.alerts import rules
from app.alerts.service import ACTIONS, ALERT_TYPES, create_alert, tab_for
from app.calls import events as call_events
from app.calls.orchestrator import RING_TIMEOUT, tick
from app.clock import IST
from app.refdata.loader import get_reference_data
from tests.conftest import RX_PROFILE
from tests.test_alerts_api import db as rx_db
from tests.test_caregiver_app_api import NOW, db, iso, make_client, seed_meds
from tests.test_dose_flow import agree_setup, next_slot, rows
from tests.test_dose_tick import tick_now
from tests.test_dose_voice import ring, voice
from tests.test_setup_flow import open_chat_client
from tests.test_setup_profile import PROFILE, put
from tests.test_setup_voice import ScriptedSTT, use_stt

PATIENT = {"id": 1, "name": "Test Patient", "language": "en"}
NEEDS = ("urgent", "missed_meal", "refill", "profile_flag", "family_message")  # the Alerts tab "needs you now" list
EARLIER = ("missed_dose", "pattern")  # the Alerts tab "earlier today" list
DATA = "data"
REF = get_reference_data(DATA)


# -- makers: each type produced by its real writer (not by a bare create_alert) -------------------------------------------


def _flag(conn, now_iso):
    flag = profile_flags.profile_rules.Flag("drug_allergy", "warning", "allergy_penicillin", "Augmentin", "Check this.", "जाँच लें।", "demo")
    return profile_flags._write(conn, flag, now_iso)[0]


def _missed_dose(conn, now_iso):
    return create_alert(conn, type="missed_dose", severity="warning", title="Missed doses", body="b", now_iso=now_iso,
                        subject="incident-0", kind="missed_doses", title_hi="दवाइयाँ छूटीं", body_hi="हिंदी").id


def _pattern(conn, now_iso):
    ids = seed_meds_ids(conn)
    for day in (8, 9, 10):
        at = datetime(2026, 12, day, 21, 0, tzinfo=IST).astimezone(timezone.utc).isoformat()
        conn.execute("INSERT INTO dose_events (medicine_id, scheduled_at, status) VALUES (?, ?, 'missed')", (ids[0], at))
    rules.scan(conn, PATIENT, NOW)
    return conn.execute("SELECT id FROM alerts WHERE type = 'pattern'").fetchone()["id"]


def seed_meds_ids(conn) -> list[int]:
    return [r["id"] for r in conn.execute("SELECT id FROM medicines ORDER BY id")]


MAKERS = {
    "urgent": lambda c, n: rules.urgent_alert(c, n, "seene mein dard", "hi", "chest pain")[0],
    "missed_meal": lambda c, n: rules.skipped_meal_alert(c, n, "khana nahi khaya", "hi", "did not eat"),
    "missed_dose": _missed_dose,
    "refill": lambda c, n: (rules.scan(c, PATIENT, NOW), c.execute("SELECT id FROM alerts WHERE type = 'refill' ORDER BY id").fetchone()["id"])[1],
    "refill_request": lambda c, n: rules.refill_request_alert(c, PATIENT, n, "dawai khatam", "hi", "medicine over"),
    "pattern": _pattern,
    "profile_flag": _flag,
    "family_message": lambda c, n: create_alert(c, type="family_message", severity="info", title="Amma asked", body='Amma asked: "x"',
                                                now_iso=n, subject="ask:abc", quote="x", quote_lang="en", quote_en="x", title_hi="Amma ने पूछा", body_hi="Amma ने कहा: x").id,
}


@pytest.fixture
def seeded(settings):
    """A client with consent on, five medicines, and one alert of every type made by its own writer."""
    c = make_client(settings)
    seed_meds(c)
    conn = db(c)
    made = {}
    for typ in ALERT_TYPES:
        made[typ] = MAKERS[typ](conn, iso(NOW))
    conn.commit()
    conn.close()
    return c, made


def test_every_alert_type_has_a_maker():
    assert set(MAKERS) == set(ALERT_TYPES)


# -- service level: creation, dedup, routing ------------------------------------------------------------------------------


@pytest.mark.parametrize("typ", ALERT_TYPES)
def test_create_dedup_bump_new_day_and_after_handled(typ):
    from tests.test_alerts_service import mem

    conn = mem()
    a = create_alert(conn, type=typ, title="t", body="b", now_iso="2026-11-28T06:00:00+05:30", subject="s")
    b = create_alert(conn, type=typ, title="t", body="b", now_iso="2026-11-28T09:00:00+05:30", subject="s")
    assert a.created and not b.created and a.id == b.id
    assert conn.execute("SELECT count, status, type FROM alerts").fetchone()[:] == (2, "open", typ)
    other = create_alert(conn, type=typ, title="t", body="b", now_iso="2026-11-28T09:00:00+05:30", subject="other")
    assert other.created  # a different medicine/meal is its own card
    nextday = create_alert(conn, type=typ, title="t", body="b", now_iso="2026-11-29T09:00:00+05:30", subject="s")
    assert nextday.created  # the dedup key carries the IST date
    conn.execute("UPDATE alerts SET status = 'handled' WHERE id = ?", (a.id,))
    again = create_alert(conn, type=typ, title="t", body="b", now_iso="2026-11-28T10:00:00+05:30", subject="s")
    assert again.created and again.id != a.id  # a handled card is not reopened: a repeat is a new card


@pytest.mark.parametrize("typ", ALERT_TYPES)
def test_routing_tab(typ):
    assert tab_for(typ) == ("medicines" if typ == "refill_request" else "alerts")


def test_dedup_key_uses_the_ist_date_not_utc():
    from tests.test_alerts_service import mem

    conn = mem()
    late = "2026-11-28T20:00:00+00:00"  # 01:30 IST on the 29th
    early = "2026-11-29T01:00:00+00:00"  # 06:30 IST on the 29th: same IST day
    assert create_alert(conn, type="missed_meal", title="t", body="b", now_iso=late, subject="x").id == \
        create_alert(conn, type="missed_meal", title="t", body="b", now_iso=early, subject="x").id


def test_unknown_type_and_severity_are_refused():
    from tests.test_alerts_service import mem

    with pytest.raises(ValueError):
        create_alert(mem(), type="nope", title="t", body="b", now_iso=iso(NOW))
    with pytest.raises(ValueError):
        create_alert(mem(), type="urgent", severity="loud", title="t", body="b", now_iso=iso(NOW))


# -- writers: what each real writer stores ----------------------------------------------------------------------------------


@pytest.mark.parametrize("typ", ALERT_TYPES)
def test_writer_output_has_english_and_hindi_text(seeded, typ):
    c, made = seeded
    conn = db(c)
    row = conn.execute("SELECT * FROM alerts WHERE id = ?", (made[typ],)).fetchone()
    assert row["type"] == typ and row["status"] == "open" and row["title"] and row["body"]
    assert row["title_hi"] and row["body_hi"], f"{typ} card has no Hindi text"
    assert any("ऀ" <= ch <= "ॿ" for ch in row["title_hi"] + row["body_hi"]), f"{typ}: Hindi text is not Devanagari"
    conn.close()


@pytest.mark.parametrize("typ", ["urgent", "missed_meal", "refill_request"])
def test_call_alerts_keep_the_quote_and_an_english_line(seeded, typ):
    c, made = seeded
    conn = db(c)
    row = conn.execute("SELECT * FROM alerts WHERE id = ?", (made[typ],)).fetchone()
    assert row["quote"] and row["quote_lang"] == "hi" and row["quote_en"]
    conn.close()


@pytest.mark.parametrize("typ", ALERT_TYPES)
def test_alerts_api_carries_type_severity_tab_and_hindi(seeded, typ):
    c, made = seeded
    listed = {a["id"]: a for a in c.get("/api/alerts").json()["alerts"]}
    a = listed[made[typ]]
    assert a["type"] == typ and a["tab"] == tab_for(typ) and a["status"] == "open" and a["count"] == 1
    assert a["severity"] in ("urgent", "warning", "info") and a["title_hi"] and a["body_hi"]


# -- the Alerts screen: which list a card is in ---------------------------------------------------------------------------


def test_alerts_screen_lists_by_type(seeded):
    c, made = seeded
    out = c.get("/api/app/alerts-screen").json()
    assert {a["type"] for a in out["needs_now"]} == set(NEEDS)
    assert {a["type"] for a in out["earlier_today"]["alerts"]} == set(EARLIER)
    assert out["needs_now"][0]["type"] == "urgent"
    shown = {a["id"] for a in out["needs_now"]} | {a["id"] for a in out["earlier_today"]["alerts"]}
    assert made["refill_request"] not in shown  # a refill request lives on the Medicines tab
    med = c.get("/api/medicines").json()["refill_request"]
    assert med["id"] == made["refill_request"] and med["quote_en"] == "medicine over"


# -- actions persist, and the status filters -----------------------------------------------------------------------------------


@pytest.mark.parametrize("typ", ALERT_TYPES)
@pytest.mark.parametrize("action,status", [("handled", "handled"), ("approve", "approved"), ("skip", "skipped")])
def test_action_persists_and_filters(seeded, typ, action, status):
    c, made = seeded
    alert_id = made[typ]
    res = c.post(f"/api/alerts/{alert_id}/action", json={"action": action})
    assert res.status_code == 200, res.text
    assert res.json()["status"] == status and res.json()["acknowledged"] is True
    conn = db(c)
    row = conn.execute("SELECT status, acknowledged_at FROM alerts WHERE id = ?", (alert_id,)).fetchone()
    conn.close()
    assert row["status"] == status and row["acknowledged_at"]  # persisted
    # a second action never changes it (open -> one final status)
    other = {"handled": "skip", "approve": "handled", "skip": "approve"}[action]
    assert c.post(f"/api/alerts/{alert_id}/action", json={"action": other}).json()["status"] == status
    # GET /api/alerts: closed today stays listed with its status
    listed = {a["id"]: a for a in c.get("/api/alerts").json()["alerts"]}
    assert listed[alert_id]["status"] == status
    # the Alerts screen: a closed card is out of "needs you now"; only the earlier list keeps some of them
    out = c.get("/api/app/alerts-screen").json()
    assert alert_id not in {a["id"] for a in out["needs_now"]}
    earlier = {a["id"] for a in out["earlier_today"]["alerts"]}
    kept = typ in EARLIER or (typ == "refill" and status in ("approved", "skipped"))
    assert (alert_id in earlier) is kept


@pytest.mark.parametrize("typ", ALERT_TYPES)
def test_yesterdays_closed_card_is_not_listed_but_an_open_one_is(seeded, typ):
    c, made = seeded
    c.post(f"/api/alerts/{made[typ]}/action", json={"action": "handled"})
    conn = db(c)
    old = iso(NOW - timedelta(days=2))
    conn.execute("UPDATE alerts SET acknowledged_at = ?, created_at = ? WHERE id = ?", (old, old, made[typ]))
    conn.commit()
    conn.close()
    assert made[typ] not in {a["id"] for a in c.get("/api/alerts").json()["alerts"]}
    out = c.get("/api/app/alerts-screen").json()
    assert made[typ] not in {a["id"] for a in out["needs_now"] + out["earlier_today"]["alerts"]}


def test_took_is_for_missed_dose_only(seeded):
    c, made = seeded
    for typ in ALERT_TYPES:
        res = c.post(f"/api/alerts/{made[typ]}/action", json={"action": "took"})
        assert res.status_code == (200 if typ == "missed_dose" else 422), (typ, res.text)
    assert set(ACTIONS) == {"handled", "approve", "skip", "took"}


def test_a_bad_action_or_id(seeded):
    c, made = seeded
    assert c.post(f"/api/alerts/{made['urgent']}/action", json={"action": "nope"}).status_code == 422
    assert c.post("/api/alerts/99999/action", json={"action": "handled"}).status_code == 404


# -- consent gating ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("typ", ALERT_TYPES)
def test_without_caregiver_view_consent_only_urgent_is_visible_and_actionable(settings, typ):
    c = make_client(settings, consent=False)
    conn = db(c)
    seed_meds_in(conn)
    alert_id = MAKERS[typ](conn, iso(NOW))
    conn.commit()
    conn.close()
    plain = c.get("/api/alerts").json()
    assert plain["hidden_by_consent"] is True
    visible = alert_id in {a["id"] for a in plain["alerts"]}
    screen = c.get("/api/app/alerts-screen").json()
    assert screen["hidden_by_consent"] is True
    on_screen = alert_id in {a["id"] for a in screen["needs_now"] + screen["earlier_today"]["alerts"]}
    res = c.post(f"/api/alerts/{alert_id}/action", json={"action": "handled"})
    if typ == "urgent":
        assert visible and on_screen and res.status_code == 200
    else:
        assert not visible and not on_screen and res.status_code == 403
        conn = db(c)
        assert conn.execute("SELECT status FROM alerts WHERE id = ?", (alert_id,)).fetchone()[0] == "open"
        conn.close()


def seed_meds_in(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO prescriptions (id, patient_id, source, provenance_kind, status, created_at, updated_at, confirmed_at) "
                 "VALUES ('rx1', 1, 'typed', 'live', 'confirmed', ?, ?, ?)", (iso(NOW), iso(NOW), iso(NOW)))
    for pos, (brand, stock) in enumerate((("Amlodipine 5", 7.0), ("Pantoprazole", 0))):
        conn.execute(
            "INSERT INTO medicines (prescription_id, patient_id, position, brand, strength, slots_json, food, origin, provenance_kind, "
            "active, created_at, stock_left, confirmed_by_voice) VALUES ('rx1', 1, ?, ?, '5 mg', '[[\"breakfast\", 1]]', 'PC', 'extracted', 'live', 1, ?, ?, 1)",
            (pos, brand, iso(NOW), stock))


# -- the family's settings toggles (setup step 4) ---------------------------------------------------------------------------


def _rules(client, **changes):
    put(client, rules={**PROFILE["rules"], **changes})
    return rx_db(client)


def _say(client, text, lang="en"):
    conn = rx_db(client)
    out = call_events.process_transcript(conn, PATIENT, None, text, lang, NOW, REF, DATA)
    conn.commit()
    conn.close()
    return out


SAYINGS = {  # alert type -> (what the patient says, the rule that gates it, the alert type written)
    "missed_meal": ("I skipped lunch today", "meals"),
    "urgent": ("I have chest pain", "urgent_words"),
}


@pytest.mark.parametrize("typ", sorted(SAYINGS))
def test_the_toggle_switches_a_call_alert_off_and_on(client, typ):
    text, rule = SAYINGS[typ]
    _rules(client, **{rule: False})
    assert _say(client, text) == [] or typ == "missed_meal"
    assert rows(client, f"SELECT * FROM alerts WHERE type = '{typ}'") == []
    _rules(client, **{rule: True})
    assert _say(client, text)
    assert len(rows(client, f"SELECT * FROM alerts WHERE type = '{typ}'")) == 1


def test_the_refill_request_has_no_toggle_it_always_alerts(client):
    _rules(client, meals=False, urgent_words=False, reminders=False, feeling=False, walk_water=False)
    assert _say(client, "medicines khatam ho rahe hain", "hi")
    assert len(rows(client, "SELECT * FROM alerts WHERE type = 'refill_request'")) == 1


def test_meals_off_is_a_hindi_skip_too(client):
    _rules(client, meals=False)
    _say(client, "aaj khana nahi khaya", "hi")
    assert rows(client, "SELECT * FROM alerts") == []


def test_missed_dose_retry_off_means_one_call_per_dose_but_a_missed_dose_alert_still_follows(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    body = client.get("/api/setup/profile").json()
    body["rules"]["missed_dose_retry"] = False
    assert client.put("/api/setup/profile", json=body).status_code == 200
    for _ in range(2):
        first = next_slot(client)
        assert first["rang"] is True
        assert client.post(f"/api/calls/{first['call_id']}/decline").status_code == 200
    next_slot(client)
    assert rows(client, "SELECT COUNT(*) AS n FROM calls WHERE kind='dose' AND attempt_no = 2")[0]["n"] == 0
    [alert] = rows(client, "SELECT * FROM alerts WHERE type = 'missed_dose'")
    assert alert["status"] == "open" and alert["title_hi"]


def test_reminders_off_rings_nothing_and_so_raises_no_missed_dose_alert(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    body = client.get("/api/setup/profile").json()
    body["rules"]["reminders"] = False
    assert client.put("/api/setup/profile", json=body).status_code == 200
    for hours in (6, 16, 30):
        now = datetime(2026, 11, 28, 15, 0, tzinfo=IST) + timedelta(hours=hours)
        client.app.state.clock.jump_to(now)
        assert tick_now(client, now).reason == "reminders_off"
    assert rows(client, "SELECT COUNT(*) AS n FROM calls WHERE kind = 'dose'")[0]["n"] == 0
    assert rows(client, "SELECT COUNT(*) AS n FROM alerts WHERE type = 'missed_dose'")[0]["n"] == 0


# -- end to end with the virtual clock --------------------------------------------------------------------------------------


def _types(client, where="1=1"):
    return [r["type"] for r in rows(client, f"SELECT type FROM alerts WHERE {where} ORDER BY id")]


def test_e2e_missed_dose_escalation_ring_no_answer_retry_at_15_minutes_then_caregiver_alert(rx_open):
    """Two doses each: ring, nobody answers (30 s), re-call 15 minutes after the ring ended, nobody answers: No response.
    The second such dose raises ONE missed_dose alert (urgent routing: Alerts tab, earlier list), in Hindi and English."""
    client = open_chat_client(rx_open)
    agree_setup(client)
    state = client.app.state

    def go(at):
        state.clock.jump_to(at)
        return tick_now(client, at)

    def miss_one_dose(ring_at):
        first = go(ring_at)
        assert first.rang is True
        ended = ring_at + RING_TIMEOUT + timedelta(seconds=1)
        go(ended)  # the ring expires: no_answer, the slot waits for its one re-call
        assert rows(client, "SELECT status FROM dose_slots ORDER BY id DESC LIMIT 1")[0]["status"] == "waiting"
        before = ended + timedelta(minutes=14, seconds=50)
        assert go(before).rang is False  # not before 15 minutes
        recall_at = ended + timedelta(minutes=15, seconds=1)
        again = go(recall_at)
        assert again.rang is True
        assert rows(client, "SELECT COUNT(*) AS n FROM calls WHERE kind = 'dose' AND attempt_no = 2")[0]["n"] >= 1
        go(recall_at + RING_TIMEOUT + timedelta(seconds=1))

    miss_one_dose(datetime(2026, 11, 28, 21, 0, tzinfo=IST))
    assert rows(client, "SELECT status FROM dose_slots ORDER BY id")[-1]["status"] == "no_response"
    assert _types(client, "type = 'missed_dose'") == []  # one missed dose is not yet an alert
    miss_one_dose(datetime(2026, 11, 29, 7, 30, tzinfo=IST))
    assert _types(client, "type = 'missed_dose'") == ["missed_dose"]
    out = client.get("/api/app/alerts-screen").json()
    earlier = [a for a in out["earlier_today"]["alerts"] if a["type"] == "missed_dose"]
    assert len(earlier) == 1 and earlier[0]["tab"] == "alerts" and earlier[0]["title_hi"]
    # more ticks never raise it again
    go(datetime(2026, 11, 29, 9, 0, tzinfo=IST))
    assert _types(client, "type = 'missed_dose'") == ["missed_dose"]


def test_e2e_dil_mein_dard_on_a_dose_call_is_one_urgent_alert_at_once_with_the_quote(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("dil mein dard"))
    call_id, turn = ring(client)
    queue = client.app.state.bus.subscribe()
    done = voice(client, call_id, turn["version"]).json()
    assert done["ended"] is True
    urgent = rows(client, "SELECT * FROM alerts")
    assert len(urgent) == 1 and urgent[0]["type"] == "urgent" and urgent[0]["severity"] == "urgent" and urgent[0]["status"] == "open"
    assert urgent[0]["quote"] == "dil mein dard" and urgent[0]["quote_en"]  # the warning card also carries her words
    assert urgent[0]["title_hi"]
    kinds = []
    while not queue.empty():
        kinds.append(queue.get_nowait()["type"])
    assert kinds.count("alert.created") == 1  # announced once, not twice
    screen = client.get("/api/app/alerts-screen").json()
    assert [a["type"] for a in screen["needs_now"]] == ["urgent"] and screen["needs_now"][0]["quote"] == "dil mein dard"


def test_e2e_urgent_words_off_on_a_call_writes_no_alert(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("dil mein dard"))
    call_id, turn = ring(client)
    body = client.get("/api/setup/profile").json()
    body["rules"]["urgent_words"] = False
    assert client.put("/api/setup/profile", json=body).status_code == 200
    assert voice(client, call_id, turn["version"]).json()["ended"] is True  # the 108 line is still spoken
    assert rows(client, "SELECT * FROM alerts") == []


def test_e2e_medicines_khatam_on_a_call_is_a_refill_request_on_the_medicines_tab(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("medicines khatam ho rahe hain", "medicines khatam ho rahe hain"))
    call_id, turn = ring(client)
    voice(client, call_id, turn["version"])
    found = rows(client, "SELECT * FROM alerts")
    assert [a["type"] for a in found] == ["refill_request"]
    assert found[0]["quote"] == "medicines khatam ho rahe hain" and found[0]["title_hi"] and found[0]["body_hi"]
    refill = client.get("/api/medicines").json()["refill_request"]
    assert refill["id"] == found[0]["id"] and refill["count"] == 1
    assert client.get("/api/app/alerts-screen").json()["needs_now"] == []  # not on the Alerts tab
    assert [a["tab"] for a in client.get("/api/alerts").json()["alerts"]] == ["medicines"]
    # asking again the same day bumps the count, never a second card
    conn = rx_db(client)
    call_events.process_transcript(conn, PATIENT, call_id, "medicines khatam ho rahe hain", "hi", client.app.state.clock.now(), REF, DATA)
    conn.commit()
    conn.close()
    assert len(rows(client, "SELECT * FROM alerts")) == 1 and client.get("/api/medicines").json()["refill_request"]["count"] == 2
    # approve from the Medicines tab closes it
    done = client.post(f"/api/alerts/{found[0]['id']}/action", json={"action": "approve"}).json()
    assert done["status"] == "approved" and client.get("/api/medicines").json()["refill_request"] is None


def test_e2e_a_skipped_meal_said_on_the_call_is_a_missed_meal_alert(rx_open):
    client = open_chat_client(rx_open)
    use_stt(client, ScriptedSTT("I skipped dinner"))
    agree_setup(client)
    rang = next_slot(client)
    assert rang["rang"] is True
    turn = client.post(f"/api/calls/{rang['call_id']}/answer").json()
    assert [o["id"] for o in turn["options"]] == ["eaten", "not_eaten"]  # the meal question
    voice(client, rang["call_id"], turn["version"])
    [alert] = rows(client, "SELECT * FROM alerts")
    assert alert["type"] == "missed_meal" and "dinner" in alert["body"] and alert["quote"] == "I skipped dinner"
    assert alert["title_hi"] and "रात का खाना" in alert["body_hi"]
    screen = client.get("/api/app/alerts-screen").json()
    assert [a["type"] for a in screen["needs_now"]] == ["missed_meal"]
    tiles = {t["key"]: t for t in client.get("/api/activity").json()["tiles"]}
    assert tiles["dinner"]["alerted"] is True


def test_e2e_three_misses_in_seven_days_raise_one_pattern_alert_on_the_heartbeat_and_approve_moves_bedtime(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    conn = rx_db(client)
    med = conn.execute("SELECT id FROM medicines WHERE active = 1 ORDER BY id").fetchone()["id"]
    for day in (25, 26):
        at = datetime(2026, 11, day, 21, 0, tzinfo=IST).astimezone(timezone.utc).isoformat()
        conn.execute("INSERT INTO dose_events (medicine_id, scheduled_at, status) VALUES (?, ?, 'missed')", (med, at))
    conn.commit()
    client.app.state.clock.jump_to(datetime(2026, 11, 28, 15, 0, tzinfo=IST))
    tick_now(client)
    assert _types(client, "type = 'pattern'") == []  # two days is not a pattern
    at = datetime(2026, 11, 27, 21, 0, tzinfo=IST).astimezone(timezone.utc).isoformat()
    conn.execute("INSERT INTO dose_events (medicine_id, scheduled_at, status) VALUES (?, ?, 'missed')", (med, at))
    conn.commit()
    conn.close()
    tick_now(client)
    tick_now(client)
    [alert] = rows(client, "SELECT * FROM alerts WHERE type = 'pattern'")
    assert alert["title_hi"] and alert["body_hi"] and alert["status"] == "open"
    screen = client.get("/api/app/alerts-screen").json()
    assert [a["type"] for a in screen["earlier_today"]["alerts"]] == ["pattern"]
    assert screen["earlier_today"]["alerts"][0]["pattern_change"]["mode"] == "shift"
    done = client.post(f"/api/alerts/{alert['id']}/action", json={"action": "approve"}).json()
    assert done["status"] == "approved" and done["pattern_change"]["mode"] == "shift"
    assert rows(client, "SELECT bedtime FROM patients WHERE id = 1")[0]["bedtime"] == done["pattern_change"]["to"]


def test_e2e_low_stock_on_the_heartbeat_is_one_refill_alert_with_a_pending_order(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    conn = rx_db(client)
    conn.execute("UPDATE medicines SET stock_left = 3 WHERE brand LIKE 'Dolo%'")
    conn.commit()
    conn.close()
    tick_now(client)
    tick_now(client)
    [alert] = rows(client, "SELECT * FROM alerts WHERE type = 'refill'")
    assert alert["title"].startswith("Refill") and alert["title_hi"] and alert["body_hi"]
    assert rows(client, f"SELECT status FROM orders WHERE alert_id = {alert['id']}") == [{"status": "pending"}]
    screen = client.get("/api/app/alerts-screen").json()
    assert [a["type"] for a in screen["needs_now"]] == ["refill"] and screen["needs_now"][0]["details"]["pharmacy"]
    done = client.post(f"/api/alerts/{alert['id']}/action", json={"action": "approve"}).json()
    assert done["status"] == "approved" and done["result_text"] == "Order placed · DEMO ORDER"
    tick_now(client)  # approving does not make the next tick raise it afresh
    assert len(rows(client, "SELECT * FROM alerts WHERE type = 'refill'")) == 1


def test_e2e_saving_the_profile_flags_a_clashing_medicine_once_and_a_resave_bumps_the_count(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    conn = rx_db(client)
    conn.execute(
        "INSERT INTO medicines (prescription_id, patient_id, position, brand, matched_brand, generic_ingredients, slots_json, "
        "origin, provenance_kind, active, created_at) SELECT prescription_id, 1, 99, 'Augmentin', 'Augmentin', 'amoxicillin + clavulanic acid', "
        "'[]', 'caregiver', 'live', 1, 'x' FROM medicines LIMIT 1")
    conn.commit()
    conn.close()
    body = {**PROFILE, "patient": {**PROFILE["patient"], "language": "en"}}
    queue = client.app.state.bus.subscribe()
    assert client.put("/api/setup/profile", json=body).status_code == 200
    created = []
    while not queue.empty():
        event = queue.get_nowait()
        if event["type"] == "alert.created":
            created.append(event["data"])
    assert len(created) == 1
    assert client.put("/api/setup/profile", json=body).status_code == 200
    [alert] = rows(client, "SELECT * FROM alerts WHERE type = 'profile_flag'")
    assert alert["count"] == 2 and alert["title_hi"] and alert["body_hi"] and alert["severity"] == "warning"
    screen = client.get("/api/app/alerts-screen").json()
    assert [a["type"] for a in screen["needs_now"]] == ["profile_flag"]
