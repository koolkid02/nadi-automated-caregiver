"""The demo seed: idempotent, rows present, English and Hindi only, alerts routed to the right tab, startup wiring."""

import re
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.alerts.service import tab_for
from app.clock import IST
from app.config import Settings
from app.db import repo
from app.db.connection import connect, init_db
from app.demo_seed import DEMO_RX_ID, seed_demo
from app.main import create_app

# Before every "today" event of the seed, so only the 30 past days are in the history.
EARLY = datetime(2026, 12, 11, 7, 0, tzinfo=IST)
# After every "today" event, so the activity and alert rows of today are present too.
LATE = datetime(2026, 12, 11, 19, 0, tzinfo=IST)

TAMIL_SCRIPT = re.compile(r"[஀-௿]")
TAMIL_WORDS = (
    "nenju", "vali", "illa", "pasikkala", "theernthu", "pochu", "pannanum", "maathirai", "muttu", "sorvaa",
    "kaalai", "kaalaila", "saapte", "saapadu", "nadakka", "kovil", "idli", "tamil", "kulambu", "pannu",
)


@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "seed.sqlite3"
    init_db(path)
    connection = connect(path)
    yield connection
    connection.close()


def _count(conn, sql, *args):
    return conn.execute(sql, args).fetchone()[0]


def _med(conn, brand):
    return conn.execute("SELECT * FROM medicines WHERE brand = ?", (brand,)).fetchone()


# -- idempotent and safe ------------------------------------------------------------------------------------------


def test_first_run_seeds_second_run_does_nothing(conn):
    assert seed_demo(conn, EARLY) is True
    before = {
        table: _count(conn, f"SELECT COUNT(*) FROM {table}")
        for table in ("patients", "medicines", "dose_events", "activity_events", "call_events", "alerts", "orders")
    }
    assert seed_demo(conn, EARLY) is False
    after = {table: _count(conn, f"SELECT COUNT(*) FROM {table}") for table in before}
    assert before == after


def test_never_touches_a_real_patient(conn):
    repo.upsert_patient(
        conn,
        {"name": "Real Person", "phone": "+919876543210", "language": "en", "caregiver_name": "Carer",
         "caregiver_phone": "+919123456780", "breakfast": "08:00", "lunch": "13:30", "dinner": "20:30",
         "bedtime": "22:00", "consent_calls": False, "consent_caregiver_view": False, "consent_text_version": None},
        "2026-12-01T00:00:00+00:00",
    )
    assert seed_demo(conn, EARLY) is False
    assert _count(conn, "SELECT COUNT(*) FROM medicines") == 0
    assert _count(conn, "SELECT COUNT(*) FROM alerts") == 0
    assert conn.execute("SELECT name FROM patients WHERE id = 1").fetchone()[0] == "Real Person"


def test_demo_patient_reuses_the_patient_row(conn):
    seed_demo(conn, EARLY)
    patient = repo.get_patient(conn)
    assert patient["name"] == "Kamala Rao"
    assert patient["language"] == "hi"
    assert patient["bedtime"] == "21:00"
    assert _count(conn, "SELECT COUNT(*) FROM patients") == 1


# -- medicines ------------------------------------------------------------------------------------------------------


def test_four_medicines_with_design_stock(conn):
    seed_demo(conn, EARLY)
    expected = {
        "Amlodipine": (6, 1, "PC", "[[\"breakfast\", 1]]"),
        "Metformin": (38, 2, "PC", "[[\"breakfast\", 1], [\"lunch\", 1]]"),
        "Pantoprazole": (0, 1, "AC", "[[\"breakfast\", 1]]"),
        "Amitriptyline": (12, 1, "PC", "[[\"bedtime\", 1]]"),
    }
    rows = conn.execute("SELECT * FROM medicines WHERE prescription_id = ? ORDER BY position", (DEMO_RX_ID,)).fetchall()
    assert [r["brand"] for r in rows] == list(expected)
    for row in rows:
        stock, daily, food, slots = expected[row["brand"]]
        assert (row["stock_left"], row["daily_qty"], row["food"]) == (stock, daily, food)
        assert row["slots_json"].replace(" ", "") == slots.replace(" ", "")
        assert row["source_rx_id"] == "demo-seed"
        assert row["provenance_kind"] == "hand_written"
        assert row["active"] == 1


# -- dose history --------------------------------------------------------------------------------------------------


def _taken_missed(conn, brand):
    med_id = _med(conn, brand)["id"]
    total = _count(conn, "SELECT COUNT(*) FROM dose_events WHERE medicine_id = ?", med_id)
    taken = _count(conn, "SELECT COUNT(*) FROM dose_events WHERE medicine_id = ? AND status = 'taken'", med_id)
    return taken, total


def test_thirty_day_history_matches_visit_summary_counts(conn):
    seed_demo(conn, EARLY)  # before today's events, so the window is exactly the 30 past days
    assert _taken_missed(conn, "Amlodipine") == (27, 30)
    assert _taken_missed(conn, "Pantoprazole") == (24, 30)
    assert _taken_missed(conn, "Amitriptyline") == (22, 30)
    assert _taken_missed(conn, "Metformin") == (52, 60)


def test_night_doses_missed_three_of_last_seven(conn):
    seed_demo(conn, EARLY)
    med_id = _med(conn, "Amitriptyline")["id"]
    last_seven = conn.execute(
        "SELECT scheduled_at, status FROM dose_events WHERE medicine_id = ? ORDER BY scheduled_at DESC LIMIT 7", (med_id,)
    ).fetchall()
    assert sum(1 for r in last_seven if r["status"] == "missed") == 3


# -- activity and calls ---------------------------------------------------------------------------------------------


def test_activity_and_call_rows_present(conn):
    seed_demo(conn, LATE)
    feelings = dict(conn.execute(
        "SELECT value, COUNT(*) FROM activity_events WHERE kind = 'feeling' GROUP BY value").fetchall())
    assert feelings == {"knee pain": 4, "tired": 3, "chest pain": 1}
    assert _count(conn, "SELECT COUNT(*) FROM activity_events WHERE kind = 'walk'") == 19  # 18 past days + today
    today_meals = conn.execute(
        "SELECT value FROM activity_events WHERE kind = 'meal' AND at LIKE '2026-12-11%' ORDER BY at").fetchall()
    assert [r[0] for r in today_meals] == ["ate", "skipped"]
    assert _count(conn, "SELECT COUNT(*) FROM call_events WHERE intent = 'urgent_symptom'") == 1
    assert _count(conn, "SELECT COUNT(*) FROM call_events") > 0


# -- alerts --------------------------------------------------------------------------------------------------------


def test_six_open_alerts_by_type(conn):
    seed_demo(conn, LATE)
    rows = conn.execute("SELECT type, severity, status FROM alerts ORDER BY id").fetchall()
    assert sorted(r["type"] for r in rows) == sorted(
        ["urgent", "missed_meal", "refill", "missed_dose", "pattern", "refill_request"]
    )
    assert all(r["status"] == "open" for r in rows)
    assert {r["type"]: r["severity"] for r in rows}["urgent"] == "urgent"


def test_alerts_route_to_the_right_tab(conn):
    seed_demo(conn, LATE)
    routes = {r["type"]: tab_for(r["type"]) for r in conn.execute("SELECT type FROM alerts")}
    assert routes["refill_request"] == "medicines"
    assert {t: v for t, v in routes.items() if t != "refill_request"} == {
        "urgent": "alerts", "missed_meal": "alerts", "refill": "alerts", "missed_dose": "alerts", "pattern": "alerts",
    }


def test_pantoprazole_refill_request_has_quote_and_pending_demo_order(conn):
    seed_demo(conn, LATE)
    alert = conn.execute("SELECT * FROM alerts WHERE type = 'refill_request'").fetchone()
    assert alert["quote"] == "dawai khatam ho gayi, mangwani hai"
    assert alert["quote_lang"] == "hi"
    assert alert["quote_en"]
    order = conn.execute("SELECT * FROM orders WHERE alert_id = ?", (alert["id"],)).fetchone()
    assert order["status"] == "pending"
    assert order["partner"] == "DEMO"
    assert order["amount"] is None  # no price is ever stored, only placeholders in text
    assert _med(conn, "Pantoprazole")["id"] == order["medicine_id"]


def test_quotes_are_english_or_hindi_only(conn):
    seed_demo(conn, LATE)
    langs = {r[0] for r in conn.execute("SELECT DISTINCT quote_lang FROM alerts WHERE quote_lang IS NOT NULL")}
    assert langs == {"hi"}


# -- language rule: never Tamil ------------------------------------------------------------------------------------


def _all_text(conn):
    tables = ("patients", "prescriptions", "medicines", "dose_events", "activity_events", "call_events", "alerts", "orders")
    for table in tables:
        columns = [r[1] for r in conn.execute(f"PRAGMA table_info({table})") if r[2] in ("TEXT", "")]
        for column in columns:
            for (value,) in conn.execute(f"SELECT {column} FROM {table}"):
                if isinstance(value, str):
                    yield table, column, value


def test_no_tamil_anywhere_in_seeded_rows(conn):
    seed_demo(conn, LATE)
    offenders = []
    for table, column, value in _all_text(conn):
        lowered = value.lower()
        if TAMIL_SCRIPT.search(value) or any(re.search(rf"\b{word}\b", lowered) for word in TAMIL_WORDS):
            offenders.append((table, column, value))
    assert offenders == []


# -- startup wiring ------------------------------------------------------------------------------------------------


def _settings(tmp_path, **overrides):
    return Settings(
        nadi_runtime_dir=tmp_path / "runtime",
        sarvam_api_key="",
        nadi_scheduler_enabled=False,
        **overrides,
    )


def test_startup_seeds_in_demo_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("ALLOWED_HOSTS", "testserver")
    settings = _settings(tmp_path, nadi_seed_demo="1")
    with TestClient(create_app(settings)):
        pass
    assert connect(settings.db_path).execute("SELECT COUNT(*) FROM medicines").fetchone()[0] == 4


def test_startup_skips_seed_when_flag_is_zero(tmp_path, monkeypatch):
    monkeypatch.setenv("ALLOWED_HOSTS", "testserver")
    settings = _settings(tmp_path, nadi_seed_demo="0")
    with TestClient(create_app(settings)):
        pass
    assert connect(settings.db_path).execute("SELECT COUNT(*) FROM medicines").fetchone()[0] == 0


def test_startup_skips_seed_when_a_sarvam_key_is_set(tmp_path, monkeypatch):
    from app.main import run_demo_seed

    monkeypatch.setenv("ALLOWED_HOSTS", "testserver")
    settings = _settings(tmp_path, nadi_seed_demo="1")
    init_db(settings.db_path)

    class _Clock:
        def now(self):
            return EARLY

    class _State:
        clock = _Clock()

    class _App:
        state = _State()

    live = settings.model_copy(update={"sarvam_api_key": "a-real-looking-key-123"})
    run_demo_seed(_App(), live)
    assert connect(settings.db_path).execute("SELECT COUNT(*) FROM medicines").fetchone()[0] == 0


def test_seed_has_doctor_and_two_english_questions(conn):
    seed_demo(conn, EARLY)
    assert conn.execute("SELECT doctor FROM prescriptions WHERE id = ?", (DEMO_RX_ID,)).fetchone()[0] == "Dr. Iyer"
    texts = [r[0] for r in conn.execute("SELECT text FROM family_questions ORDER BY id")]
    assert len(texts) == 2 and texts[0].startswith("She often skips lunch")
    seed_demo(conn, EARLY)
    assert _count(conn, "SELECT COUNT(*) FROM family_questions") == 2


def test_an_already_seeded_database_gets_doctor_and_questions_once(conn):
    seed_demo(conn, EARLY)
    conn.execute("UPDATE prescriptions SET doctor = NULL")
    conn.execute("DELETE FROM family_questions")
    conn.execute("DELETE FROM app_state WHERE key = 'demo_seed_questions'")
    conn.commit()
    meds = _count(conn, "SELECT COUNT(*) FROM dose_events")
    assert seed_demo(conn, EARLY) is False
    assert conn.execute("SELECT doctor FROM prescriptions").fetchone()[0] == "Dr. Iyer"
    assert _count(conn, "SELECT COUNT(*) FROM family_questions") == 2
    conn.execute("DELETE FROM family_questions")  # the family cleared them: they stay cleared
    conn.commit()
    seed_demo(conn, EARLY)
    assert _count(conn, "SELECT COUNT(*) FROM family_questions") == 0
    assert _count(conn, "SELECT COUNT(*) FROM dose_events") == meds


# -- review fixes: names, pattern scan, stored translations --------------------------------------------------------


def test_medicine_names_do_not_contain_the_strength(conn):
    seed_demo(conn, LATE)
    for row in conn.execute("SELECT brand, strength FROM medicines"):
        assert row["strength"] not in row["brand"]


def test_scan_after_seed_adds_no_pattern_or_refill_card(conn):
    from app.alerts import rules
    seed_demo(conn, LATE)
    patient = dict(repo.get_patient(conn)) if hasattr(repo, "get_patient") else {"id": 1}
    before = _count(conn, "SELECT COUNT(*) FROM alerts WHERE type = 'pattern'")
    refills = _count(conn, "SELECT COUNT(*) FROM alerts WHERE type = 'refill'")
    rules.scan(conn, patient, LATE)
    assert _count(conn, "SELECT COUNT(*) FROM alerts WHERE type = 'pattern'") == before == 1
    assert _count(conn, "SELECT COUNT(*) FROM alerts WHERE type = 'pattern' AND title LIKE '%morning%'") == 0
    assert _count(conn, "SELECT COUNT(*) FROM alerts WHERE type = 'refill'") == refills


def test_activity_quotes_store_a_real_translation(conn):
    seed_demo(conn, LATE)
    rows = conn.execute("SELECT said_quote, quote_en FROM activity_events WHERE said_quote IS NOT NULL").fetchall()
    assert rows and all(r["quote_en"] and r["quote_en"] != r["said_quote"] for r in rows)
    assert not any("reported" in r["quote_en"] for r in rows)
