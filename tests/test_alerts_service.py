"""Alerts service: dedup, tab routing, meal-only activity alerts, escalation, urgent bypass, migration, action endpoint."""

import sqlite3
from datetime import datetime, time, timedelta

from fastapi.testclient import TestClient

from app.alerts import escalation as esc
from app.alerts.service import activity_may_alert, create_alert, tab_for
from app.db.connection import connect, init_db
from tests.test_alerts_api import db, with_profile
from tests.test_setup_flow import open_chat_client

NOW = "2026-11-28T06:00:00+05:30"
LATER = "2026-11-28T09:00:00+05:30"
NEXT_DAY = "2026-11-29T09:00:00+05:30"


def mem() -> sqlite3.Connection:
    import tempfile, pathlib
    path = pathlib.Path(tempfile.mkdtemp()) / "t.db"
    init_db(path)
    return connect(path)


def test_dedup_bumps_count_instead_of_new_row():
    conn = mem()
    a = create_alert(conn, type="missed_meal", title="t", body="b", now_iso=NOW, subject="lunch")
    b = create_alert(conn, type="missed_meal", title="t", body="b", now_iso=LATER, subject="lunch")
    assert a.created and not b.created and a.id == b.id
    assert conn.execute("SELECT count, status FROM alerts").fetchall()[0]["count"] == 2
    c = create_alert(conn, type="missed_meal", title="t", body="b", now_iso=LATER, subject="dinner")
    d = create_alert(conn, type="missed_meal", title="t", body="b", now_iso=NEXT_DAY, subject="lunch")
    assert c.created and d.created
    assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 3


def test_handled_alert_is_not_reopened_by_a_repeat():
    conn = mem()
    a = create_alert(conn, type="pattern", title="t", body="b", now_iso=NOW, subject="x")
    conn.execute("UPDATE alerts SET status = 'handled' WHERE id = ?", (a.id,))
    b = create_alert(conn, type="pattern", title="t", body="b", now_iso=LATER, subject="x")
    assert b.created and b.id != a.id


def test_routing_by_tab():
    assert tab_for("refill_request") == "medicines"
    for t in ("urgent", "missed_meal", "missed_dose", "refill", "pattern"):
        assert tab_for(t) == "alerts"


def test_only_a_missed_meal_may_alert_among_activities():
    assert activity_may_alert("meal")
    for k in ("walk", "water", "feeling"):
        assert not activity_may_alert(k)


def test_escalation_timing():
    m = timedelta(minutes=1)
    assert esc.next_step(False, 1, 5 * m) == esc.WAIT
    assert esc.next_step(False, 1, 15 * m) == esc.RETRY
    assert esc.next_step(False, 2, 10 * m) == esc.WAIT
    assert esc.next_step(False, 2, 15 * m) == esc.ALERT_CAREGIVER
    assert esc.next_step(True, 2, 60 * m) == esc.WAIT


def test_urgent_bypasses_quiet_hours_and_limits():
    at = datetime(2026, 11, 28, 23, 30)
    q = (time(22), time(7))
    assert esc.in_quiet_hours(at.time(), *q)
    assert esc.may_notify("urgent", "urgent", at, *q, sent_today=99, daily_limit=3)
    assert esc.may_notify("missed_dose", "urgent", at, *q, sent_today=99, daily_limit=3)
    assert not esc.may_notify("missed_dose", "warning", at, *q, sent_today=0, daily_limit=3)
    noon = datetime(2026, 11, 28, 12)
    assert esc.may_notify("pattern", "info", noon, *q, sent_today=0, daily_limit=3)
    assert not esc.may_notify("pattern", "info", noon, *q, sent_today=3, daily_limit=3)


def test_old_alert_rows_migrate_in_place(tmp_path):
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path)
    raw.executescript(
        "CREATE TABLE alerts (id INTEGER PRIMARY KEY AUTOINCREMENT, patient_id INTEGER NOT NULL, kind TEXT NOT NULL,"
        " message TEXT NOT NULL, created_at TEXT NOT NULL, acknowledged_at TEXT);"
        "INSERT INTO alerts (patient_id, kind, message, created_at, acknowledged_at) VALUES"
        " (1,'missed_doses','m1','2026-11-28T00:00:00+00:00',NULL),"
        " (1,'warning','w1','2026-11-28T00:01:00+00:00','2026-11-28T00:02:00+00:00');"
        "CREATE TABLE medicines (id INTEGER PRIMARY KEY, prescription_id TEXT, patient_id INTEGER, position INTEGER,"
        " brand TEXT, active INTEGER, slots_json TEXT, origin TEXT, provenance_kind TEXT, created_at TEXT);"
    )
    raw.commit()
    raw.close()
    init_db(path)
    init_db(path)  # idempotent
    conn = connect(path)
    rows = {r["kind"]: r for r in conn.execute("SELECT * FROM alerts")}
    assert rows["missed_doses"]["type"] == "missed_dose" and rows["missed_doses"]["status"] == "open"
    assert rows["missed_doses"]["body"] == "m1" and rows["missed_doses"]["severity"] == "warning"
    assert rows["warning"]["status"] == "handled" and rows["warning"]["count"] == 1
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(medicines)")}
    assert {"stock_left", "daily_qty", "source_rx_id", "confirmed_by_voice"} <= cols
    for table in ("dose_events", "activity_events", "call_events", "orders"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def _seed(client) -> int:
    conn = db(client)
    try:
        out = create_alert(conn, type="refill_request", title="Refill", body="b", now_iso=client.app.state.clock.now().isoformat(),
                           subject="Dolo", severity="info")
        conn.commit()
        return out.id
    finally:
        conn.close()


def test_action_endpoint_stores_status_and_acknowledge_aliases_handled(rx_open):
    client = open_chat_client(rx_open)
    with_profile(client)
    a, b, c = _seed(client), None, None
    conn = db(client)
    b = create_alert(conn, type="pattern", title="p", body="b", now_iso=client.app.state.clock.now().isoformat(), subject="1").id
    c = create_alert(conn, type="pattern", title="p", body="b", now_iso=client.app.state.clock.now().isoformat(), subject="2").id
    conn.commit()
    conn.close()
    listed = {x["id"]: x for x in client.get("/api/alerts").json()["alerts"]}
    assert listed[a]["tab"] == "medicines" and listed[b]["tab"] == "alerts"
    assert client.post(f"/api/alerts/{a}/action", json={"action": "approve"}).json()["status"] == "approved"
    assert client.post(f"/api/alerts/{b}/action", json={"action": "skip"}).json()["status"] == "skipped"
    assert client.post(f"/api/alerts/{c}/acknowledge").json()["status"] == "handled"
    assert client.post(f"/api/alerts/{c}/action", json={"action": "nope"}).status_code == 422
    assert client.post("/api/alerts/9999/action", json={"action": "handled"}).status_code == 404
    still = {x["id"]: x for x in client.get("/api/alerts").json()["alerts"]}
    assert still[a]["status"] == "approved"  # handled today stays listed
