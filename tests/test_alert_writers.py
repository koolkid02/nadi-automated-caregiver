"""Task 2 writers: dose_events and stock, call/activity events by intent (en + hi), alert rules, orders and guardrails."""

import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.alerts import orders, rules
from app.alerts.service import create_alert
from app.calls import dose_store, events
from app.clock import IST
from app.db.connection import connect, init_db
from app.refdata.loader import get_reference_data
from tests.test_alerts_api import add_slot, db, settle_now, with_profile
from tests.test_setup_flow import open_chat_client

DATA = Path(__file__).resolve().parent.parent / "data"
REF = get_reference_data(DATA)
NOW = datetime(2026, 11, 28, 13, 0, tzinfo=IST)
PATIENT = {"id": 1, "name": "Asha", "language": "en"}
ZERO = "2026-11-28T00:00:00+00:00"


def mem():
    path = Path(tempfile.mkdtemp()) / "t.db"
    init_db(path)
    conn = connect(path)
    conn.execute("PRAGMA foreign_keys = OFF")  # no patient or prescription rows are needed for these writers
    return conn


def add_med(conn, brand="Dolo 650", stock=None, daily=None, slots=(("lunch", 1),), active=1, is_sos=0) -> int:
    cur = conn.execute(
        "INSERT INTO medicines (prescription_id, patient_id, position, brand, slots_json, origin, provenance_kind, active, "
        "created_at, stock_left, daily_qty, is_sos, dose_count) VALUES ('rx1', 1, 0, ?, ?, 'caregiver', 'live', ?, 'x', ?, ?, ?, 1)",
        (brand, json.dumps([list(s) for s in slots]), active, stock, daily, is_sos),
    )
    return int(cur.lastrowid)


def slot_row(conn, items, ring="2026-11-28T09:30:00+00:00"):
    conn.execute(
        "INSERT INTO dose_slots (patient_id, group_key, day, meal, phase, ring_at, items_json, status, created_at) "
        "VALUES (1, ?, '2026-11-28', 'lunch', 'after', ?, ?, 'calling', 'x')",
        (f"k|{ring}", ring, json.dumps(items)),
    )
    return conn.execute("SELECT * FROM dose_slots ORDER BY id DESC LIMIT 1").fetchone()


# -- 1. dose_events and stock -------------------------------------------------------------------------------


def test_taken_writes_dose_event_and_decrements_stock_never_below_zero():
    conn = mem()
    med = add_med(conn, stock=1.5)
    slot = slot_row(conn, [{"name": "Dolo 650", "count": 1, "medicine_id": med}])
    dose_store.record_dose_events(conn, slot, "taken")
    row = conn.execute("SELECT * FROM dose_events").fetchone()
    assert (row["medicine_id"], row["status"], row["scheduled_at"]) == (med, "taken", slot["ring_at"])
    assert conn.execute("SELECT stock_left FROM medicines").fetchone()[0] == 0.5
    other = slot_row(conn, [{"name": "Dolo 650", "count": 1, "medicine_id": med}], ring="2026-11-28T15:30:00+00:00")
    dose_store.record_dose_events(conn, other, "taken")
    assert conn.execute("SELECT stock_left FROM medicines").fetchone()[0] == 0


def test_unknown_stock_stays_unknown_and_old_snapshots_match_by_name():
    conn = mem()
    med = add_med(conn, stock=None)
    dose_store.record_dose_events(conn, slot_row(conn, [{"name": "Dolo 650", "count": 1}]), "taken")
    assert conn.execute("SELECT medicine_id FROM dose_events").fetchone()[0] == med
    assert conn.execute("SELECT stock_left FROM medicines").fetchone()[0] is None


def test_pending_row_becomes_missed_and_missed_does_not_touch_stock():
    conn = mem()
    med = add_med(conn, stock=10)
    slot = slot_row(conn, [{"name": "Dolo 650", "count": 1, "medicine_id": med}])
    dose_store.record_dose_events(conn, slot, "pending")
    dose_store.record_dose_events(conn, slot, "missed")
    assert [r["status"] for r in conn.execute("SELECT status FROM dose_events")] == ["missed"]
    assert conn.execute("SELECT stock_left FROM medicines").fetchone()[0] == 10


def test_settle_finishing_a_slot_writes_dose_events(rx_open):
    client = open_chat_client(rx_open)
    with_profile(client)
    conn = db(client)
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        med = add_med(conn, stock=5)
        conn.commit()
    finally:
        conn.close()
    slot_id = add_slot(client, 1, outcome="taken")
    conn = db(client)
    try:
        conn.execute("UPDATE dose_slots SET items_json = ? WHERE id = ?", (json.dumps([{"name": "Dolo 650", "count": 2, "medicine_id": med}]), slot_id))
        conn.commit()
    finally:
        conn.close()
    settle_now(client)
    settle_now(client)  # a repeat settle changes nothing
    conn = db(client)
    try:
        assert [r["status"] for r in conn.execute("SELECT status FROM dose_events")] == ["taken"]
        assert conn.execute("SELECT stock_left FROM medicines WHERE id = ?", (med,)).fetchone()[0] == 3
    finally:
        conn.close()


# -- 2. intent -> rows -------------------------------------------------------------------------------------

CASES = [
    ("took_dose", "I took my medicine", "dawai le li"),
    ("missed_dose", "I forgot to take my medicine", "dawai nahi li"),
    ("ate", "I had lunch", "khana kha liya"),
    ("skipped_meal", "I did not eat today", "aaj khana nahi khaya"),
    ("walked", "I went for a walk", "tahalne gaya"),
    ("feeling", "I feel fine", "main theek hoon"),
    ("order_request", "my medicine is finished", "dawai khatam ho gayi, mangwani hai"),
    ("stop", "stop calling me", "band karo"),
    ("urgent_symptom", "I have chest pain", "seene mein dard"),
]


@pytest.mark.parametrize("intent,en,hi", CASES)
def test_classify_each_intent_en_and_hi(intent, en, hi):
    assert intent in events.classify(en, REF, DATA)
    assert intent in events.classify(hi, REF, DATA)


def test_nothing_matched_is_other():
    assert events.classify("hmm", REF, DATA) == ["other"]


def test_negation_pairs_keep_only_the_negative():
    assert "ate" not in events.classify("aaj khana nahi khaya", REF, DATA)
    assert "took_dose" not in events.classify("dawai nahi li", REF, DATA)


@pytest.mark.parametrize(
    "text,lang,kind",
    [("I went for a walk", "en", "walk"), ("tahalne gaya", "hi", "walk"), ("I drank water", "en", "water"),
     ("paani piya", "hi", "water"), ("I had lunch", "en", "meal"), ("khana kha liya", "hi", "meal"),
     ("feeling weak", "en", "feeling"), ("thakan lag rahi hai", "hi", "feeling")],
)
def test_activity_rows_for_meal_walk_water_feeling(text, lang, kind):
    conn = mem()
    events.process_transcript(conn, PATIENT, 7, text, lang, NOW, REF, DATA)
    row = conn.execute("SELECT * FROM activity_events").fetchone()
    assert (row["kind"], row["said_quote"], row["call_id"]) == (kind, text, 7)
    assert conn.execute("SELECT COUNT(*) FROM call_events").fetchone()[0] >= 1


def test_call_event_row_keeps_intent_and_quote():
    conn = mem()
    events.process_transcript(conn, PATIENT, 3, "dawai khatam ho gayi, mangwani hai", "hi", NOW, REF, DATA)
    row = conn.execute("SELECT * FROM call_events WHERE intent = 'order_request'").fetchone()
    assert row["quote"] == "dawai khatam ho gayi, mangwani hai" and row["call_id"] == 3


def test_record_functions_reject_unknown_values():
    conn = mem()
    with pytest.raises(ValueError):
        events.record_call_event(conn, PATIENT, 1, "chatter", None, "x")
    with pytest.raises(ValueError):
        events.record_activity(conn, PATIENT, "sleep", None, None, "x")


# -- 3. alerts ---------------------------------------------------------------------------------------------


def alert_types(conn) -> list[str]:
    return [r["type"] for r in conn.execute("SELECT type FROM alerts ORDER BY id")]


def test_only_a_skipped_meal_alerts_the_rest_only_log():
    conn = mem()
    for text in ("I went for a walk", "I drank water", "I had lunch", "I feel fine", "I took my medicine"):
        events.process_transcript(conn, PATIENT, 1, text, "en", NOW, REF, DATA)
    assert alert_types(conn) == []
    out = events.process_transcript(conn, PATIENT, 1, "aaj khana nahi khaya", "hi", NOW, REF, DATA)
    assert alert_types(conn) == ["missed_meal"] and out[0][0] == "alert.created"
    row = conn.execute("SELECT * FROM alerts").fetchone()
    assert row["quote"] == "aaj khana nahi khaya" and row["quote_en"] and row["title"] == "Missed meal"


@pytest.mark.parametrize(
    "text,lang", [("I have chest pain", "en"), ("seene mein dard", "hi"), ("saans nahi aa rahi", "hi"), ("I fell down", "en")]
)
def test_urgent_symptom_alerts_immediately_with_quote_and_english(text, lang):
    conn = mem()
    events.process_transcript(conn, PATIENT, 1, text, lang, NOW, REF, DATA)
    row = conn.execute("SELECT * FROM alerts").fetchone()
    assert (row["type"], row["severity"], row["status"]) == ("urgent", "urgent", "open")
    assert row["quote"] == text and row["quote_en"] and row["quote_lang"] == lang
    if lang == "en":
        assert row["quote_en"] == text


def test_urgent_quote_goes_onto_the_warning_alert_already_raised():
    conn = mem()
    first = create_alert(conn, type="urgent", severity="urgent", title="Warning sign", body="b",
                         now_iso=NOW.astimezone(timezone.utc).isoformat(), subject="warning@x", kind="warning")
    events.process_transcript(conn, PATIENT, 1, "seene mein dard", "hi", NOW, REF, DATA)
    assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 1
    assert conn.execute("SELECT quote FROM alerts WHERE id = ?", (first.id,)).fetchone()[0] == "seene mein dard"


def test_order_request_makes_refill_request_with_quote_naming_empty_medicines():
    conn = mem()
    add_med(conn, "Dolo 650", stock=0, daily=1)
    add_med(conn, "Amlong", stock=60, daily=1)
    events.process_transcript(conn, PATIENT, 1, "dawai khatam ho gayi, mangwani hai", "hi", NOW, REF, DATA)
    row = conn.execute("SELECT * FROM alerts").fetchone()
    assert row["type"] == "refill_request" and "Dolo 650" in row["body"] and "Amlong" not in row["body"]
    assert row["quote"] == "dawai khatam ho gayi, mangwani hai" and row["quote_en"]
    pending = conn.execute("SELECT * FROM orders").fetchall()
    assert len(pending) == 1 and pending[0]["status"] == "pending" and pending[0]["alert_id"] == row["id"]


def test_refill_alert_at_seven_days_or_less_not_above():
    conn = mem()
    add_med(conn, "Dolo 650", stock=7, daily=1)
    add_med(conn, "Amlong", stock=8, daily=1)
    add_med(conn, "Unknown", stock=None, daily=1)
    out = rules.scan(conn, PATIENT, NOW)
    rows = conn.execute("SELECT * FROM alerts").fetchall()
    assert [r["type"] for r in rows] == ["refill"] and "Dolo 650" in rows[0]["title"] and len(out) == 1
    assert rules.scan(conn, PATIENT, NOW) == []  # nothing new on the next tick
    conn.execute("UPDATE alerts SET status = 'handled'")
    assert rules.scan(conn, PATIENT, NOW) == []  # handling a card does not raise it again the same day
    assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 1


def test_days_left_uses_the_schedule_when_daily_qty_is_missing():
    conn = mem()
    add_med(conn, "Twice", stock=12, daily=None, slots=(("breakfast", 1), ("dinner", 2)))
    assert [r["brand"] for r in rules.low_stock(conn)] == ["Twice"]  # 12 / 3 per day = 4 days


def add_event(conn, med, day: int, hour: int, status="missed"):
    at = datetime(2026, 11, day, hour, 0, tzinfo=IST).astimezone(timezone.utc).isoformat()
    conn.execute("INSERT INTO dose_events (medicine_id, scheduled_at, status) VALUES (?, ?, ?)", (med, at, status))


def test_pattern_three_misses_in_seven_days_alerts_two_does_not():
    conn = mem()
    med = add_med(conn, stock=100, daily=1)
    for day in (25, 26):
        add_event(conn, med, day, 21)
    assert rules.scan(conn, PATIENT, NOW) == []
    add_event(conn, med, 27, 21)
    add_event(conn, med, 27, 9, status="taken")
    out = rules.scan(conn, PATIENT, NOW)
    row = conn.execute("SELECT * FROM alerts WHERE type = 'pattern'").fetchone()
    assert len(out) == 1 and row["title"] == "Pattern: night doses missed" and "3 of the last 7" in row["body"]


def test_pattern_ignores_misses_older_than_seven_days():
    conn = mem()
    med = add_med(conn, stock=100, daily=1)
    for day in (10, 11, 12):
        add_event(conn, med, day, 21)
    assert rules.scan(conn, PATIENT, NOW) == []


def test_scan_without_a_patient_does_nothing():
    assert rules.scan(mem(), None, NOW) == []


# -- 4. orders: guardrails, modes, action endpoint ---------------------------------------------------------


def test_guardrail_non_prescribed_and_inactive_medicines_rejected():
    conn = mem()
    add_med(conn, "Dolo 650", stock=0)
    add_med(conn, "Old", stock=0, active=0)
    for bad in ("Crocin", "Old", 9999):
        with pytest.raises(orders.OrderRejected):
            orders.create_order_request(conn, PATIENT, bad, 10, ZERO)
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


def test_guardrail_quantity_cap_and_positive():
    conn = mem()
    add_med(conn, "Dolo 650")
    for qty in (0, -3, orders.ORDER_QTY_CAP + 1):
        with pytest.raises(orders.OrderRejected):
            orders.create_order_request(conn, PATIENT, "Dolo 650", qty, ZERO)
    ok = orders.create_order_request(conn, PATIENT, "dolo 650", orders.ORDER_QTY_CAP, ZERO, mode="approval")
    assert ok["status"] == "pending"


def test_default_qty_is_capped():
    conn = mem()
    add_med(conn, "Big", daily=10)
    assert orders.default_qty(conn.execute("SELECT * FROM medicines").fetchone()) == orders.ORDER_QTY_CAP


def test_auto_mode_places_at_once_and_still_tells_the_caregiver():
    conn = mem()
    add_med(conn, "Dolo 650")
    out = orders.create_order_request(conn, PATIENT, "Dolo 650", 10, ZERO, mode="auto")
    order = conn.execute("SELECT * FROM orders").fetchone()
    assert out["status"] == "placed" and order["status"] == "placed" and order["partner"] == "DEMO" and order["amount"]
    alert = conn.execute("SELECT * FROM alerts").fetchone()
    assert alert["type"] == "refill" and alert["severity"] == "info" and "DEMO ORDER" in alert["body"]


def test_mode_defaults_to_approval_and_validates():
    conn = mem()
    assert orders.get_mode(conn) == "approval"
    orders.set_mode(conn, "auto")
    assert orders.get_mode(conn) == "auto"
    with pytest.raises(ValueError):
        orders.set_mode(conn, "yolo")


def test_mock_partner_is_always_demo():
    from app.adapters.pharmacy import MockPartner

    partner = MockPartner()
    receipt = partner.place_order("Dolo 650", 10)
    assert receipt.partner == "DEMO" and partner.order_status(receipt.reference) == "placed"
    assert partner.order_status("nope") == "unknown"


def make_refill_alert(client) -> tuple[int, int]:
    conn = db(client)
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        med = add_med(conn, "Dolo 650", stock=2, daily=1)
        now = client.app.state.clock.now().astimezone(timezone.utc).isoformat()
        alert_id = rules.refill_request_alert(conn, {"id": 1}, now, "dawai khatam", "hi", "ran out")
        conn.commit()
        return alert_id, med
    finally:
        conn.close()


def test_approve_places_a_demo_order_through_the_action_endpoint(rx_open):
    client = open_chat_client(rx_open)
    with_profile(client)
    alert_id, med = make_refill_alert(client)
    res = client.post(f"/api/alerts/{alert_id}/action", json={"action": "approve"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "approved" and body["result_text"] == "Order placed · DEMO ORDER" and body["tab"] == "medicines"
    conn = db(client)
    try:
        order = conn.execute("SELECT * FROM orders").fetchone()
        assert (order["status"], order["partner"], order["medicine_id"]) == ("placed", "DEMO", med)
    finally:
        conn.close()


def test_skip_marks_the_order_skipped(rx_open):
    client = open_chat_client(rx_open)
    with_profile(client)
    alert_id, _ = make_refill_alert(client)
    res = client.post(f"/api/alerts/{alert_id}/action", json={"action": "skip"})
    assert res.status_code == 200 and res.json()["status"] == "skipped" and res.json().get("result_text") is None
    conn = db(client)
    try:
        assert conn.execute("SELECT status FROM orders").fetchone()[0] == "skipped"
    finally:
        conn.close()


def test_approving_twice_places_only_once(rx_open):
    client = open_chat_client(rx_open)
    with_profile(client)
    alert_id, _ = make_refill_alert(client)
    client.post(f"/api/alerts/{alert_id}/action", json={"action": "approve"})
    client.post(f"/api/alerts/{alert_id}/action", json={"action": "approve"})
    conn = db(client)
    try:
        assert conn.execute("SELECT COUNT(*) FROM orders WHERE status = 'placed'").fetchone()[0] == 1
    finally:
        conn.close()


@pytest.mark.parametrize("text,lang,reason", [
    ("medicines khatam ho rahe hain", "hi", "ran out"),
    ("दवाइयाँ खत्म हो रही हैं", "hi", "ran out"),
    ("I need to order medicines", "en", "ran out"),
    ("my tablets are finishing", "en", "ran out"),
    ("the medicine box fell and broke", "en", "damaged or lost"),
    ("dabba gir gaya, toot gaya", "hi", "damaged or lost"),
    ("डब्बा गिर गया टूट गया", "hi", "damaged or lost"),
    ("I lost my tablets", "en", "damaged or lost"),
])
def test_running_out_and_damaged_make_one_refill_request_with_reason(text, lang, reason):
    from app.alerts.service import tab_for
    conn = mem()
    out = events.process_transcript(conn, PATIENT, 1, text, lang, NOW, REF, DATA)
    rows = conn.execute("SELECT * FROM alerts").fetchall()
    assert len(rows) == 1 and out[0][0] == "alert.created"
    row = rows[0]
    assert row["type"] == "refill_request" and tab_for(row["type"]) == "medicines"
    assert row["quote"] == text and row["quote_en"] and f"Reason: {reason}." in row["body"]
    assert conn.execute("SELECT COUNT(*) FROM orders WHERE status != 'pending'").fetchone()[0] == 0
