import sqlite3
import threading

import pytest
from fastapi.testclient import TestClient

VALID = {
    "name": "Kamla Devi",
    "phone": "9876543210",
    "language": "en",
    "caregiver_name": "Asha Rao",
    "caregiver_phone": "9123456780",
}


def _body(**over):
    return {**VALID, **over}


def _row_count(settings):
    conn = sqlite3.connect(settings.db_path)
    try:
        return conn.execute("SELECT COUNT(*) FROM patients").fetchone()[0]
    finally:
        conn.close()


def _locs(res):
    return [d["loc"][-1] for d in res.json()["detail"]]


@pytest.mark.parametrize("field", ["name", "caregiver_name"])
def test_blank_name_rejected_and_nothing_written(client, settings, field):
    res = client.put("/api/patient", json=_body(**{field: "  "}))
    assert res.status_code == 422
    assert field in _locs(res)
    assert client.get("/api/patient").json()["patient"] is None
    assert _row_count(settings) == 0


@pytest.mark.parametrize("bad", ["12345", "5123456789"])
def test_bad_phone_rejected(client, bad):
    res = client.put("/api/patient", json=_body(phone=bad))
    assert res.status_code == 422
    assert "phone" in _locs(res)


def test_bad_caregiver_phone_rejected(client):
    res = client.put("/api/patient", json=_body(caregiver_phone="12345"))
    assert res.status_code == 422
    assert "caregiver_phone" in _locs(res)


@pytest.mark.parametrize(
    "raw", ["+91 98765 43210", "09876543210", "919876543210", "98765-43210"]
)
def test_phone_formats_normalise(client, raw):
    res = client.put("/api/patient", json=_body(phone=raw))
    assert res.status_code == 200
    assert res.json()["patient"]["phone"] == "+919876543210"
    assert client.get("/api/patient").json()["patient"]["phone"] == "+919876543210"


def test_language_ta_rejected(client):
    assert client.put("/api/patient", json=_body(language="ta")).status_code == 422


def test_equal_adjacent_meal_times_rejected(client):
    res = client.put(
        "/api/patient",
        json=_body(meal_times={"dinner": "20:30", "bedtime": "20:30"}),
    )
    assert res.status_code == 422


def test_invalid_time_rejected(client):
    res = client.put("/api/patient", json=_body(meal_times={"breakfast": "25:00"}))
    assert res.status_code == 422


def test_unordered_meal_times_message(client):
    res = client.put(
        "/api/patient",
        json=_body(meal_times={"breakfast": "10:00", "lunch": "09:00"}),
    )
    assert res.status_code == 422
    assert "Meal times must be in order: breakfast, lunch, dinner, bedtime" in res.text


def test_default_meal_times_stored(client):
    patient = client.put("/api/patient", json=_body()).json()["patient"]
    assert patient["meal_times"] == {
        "breakfast": "08:00",
        "lunch": "13:30",
        "dinner": "20:30",
        "bedtime": "22:00",
    }


def test_devanagari_name_round_trips(client):
    name = "कमला देवी"
    assert client.put("/api/patient", json=_body(name=name)).status_code == 200
    assert client.get("/api/patient").json()["patient"]["name"] == name


def test_two_saves_leave_one_row_second_wins(client, settings):
    client.put("/api/patient", json=_body(name="First"))
    client.put("/api/patient", json=_body(name="Second"))
    assert _row_count(settings) == 1
    assert client.get("/api/patient").json()["patient"]["name"] == "Second"


def test_concurrent_saves_leave_one_row(client, settings):
    errors = []

    def worker(i):
        try:
            c = TestClient(client.app)
            res = c.put("/api/patient", json=_body(name=f"Thread {i}"))
            if res.status_code != 200:
                errors.append(res.status_code)
        except Exception as exc:  # pragma: no cover
            errors.append(repr(exc))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert _row_count(settings) == 1


def test_consents_stored_separately_with_version(client):
    patient = client.put(
        "/api/patient",
        json=_body(consent_calls=True, consent_caregiver_view=False),
    ).json()["patient"]
    assert patient["consent_calls"] is True
    assert patient["consent_caregiver_view"] is False
    assert patient["consent_recorded_at"]
    assert patient["consent_text_version"] == "2026-11-27.v1"


def test_consent_timestamp_changes_only_when_a_consent_changes(client):
    clock = client.app.state.clock
    clock.offset_seconds = 0
    first = client.put("/api/patient", json=_body(consent_calls=True)).json()["patient"]
    clock.offset_seconds = 100
    same = client.put(
        "/api/patient", json=_body(name="Renamed", consent_calls=True)
    ).json()["patient"]
    assert same["consent_recorded_at"] == first["consent_recorded_at"]
    clock.offset_seconds = 200
    changed = client.put(
        "/api/patient",
        json=_body(consent_calls=True, consent_caregiver_view=True),
    ).json()["patient"]
    assert changed["consent_recorded_at"] != first["consent_recorded_at"]


def test_get_before_save_has_null_patient_and_consent_texts(client):
    data = client.get("/api/patient").json()
    assert data["patient"] is None
    assert data["consent_texts"]["calls"]
    assert data["consent_texts"]["caregiver_view"]
    assert data["consent_texts"]["version"] == "2026-11-27.v1"


def test_consents_default_unchecked(client):
    patient = client.put("/api/patient", json=_body()).json()["patient"]
    assert patient["consent_calls"] is False
    assert patient["consent_caregiver_view"] is False


# ---- consent record keeps its timestamp and wording version together (review WR-08) ----


def test_first_save_with_no_consent_records_no_timestamp_or_version(client):
    patient = client.put("/api/patient", json=_body()).json()["patient"]
    assert patient["consent_calls"] is False and patient["consent_caregiver_view"] is False
    assert patient["consent_recorded_at"] is None
    assert patient["consent_text_version"] is None


def test_the_first_consent_given_later_is_stamped_with_the_current_version(client):
    client.put("/api/patient", json=_body())
    patient = client.put("/api/patient", json=_body(consent_calls=True)).json()["patient"]
    assert patient["consent_recorded_at"]
    assert patient["consent_text_version"] == "2026-11-27.v1"


def test_a_save_with_unchanged_consents_keeps_the_stored_version(client, settings):
    client.put("/api/patient", json=_body(consent_calls=True))
    conn = sqlite3.connect(settings.db_path)
    try:
        # Pretend the consent was recorded under older wording.
        conn.execute("UPDATE patients SET consent_text_version = 'old.v0' WHERE id = 1")
        conn.commit()
    finally:
        conn.close()
    before = client.get("/api/patient").json()["patient"]
    after = client.put("/api/patient", json=_body(name="Renamed", consent_calls=True)).json()["patient"]
    assert after["consent_text_version"] == "old.v0"
    assert after["consent_recorded_at"] == before["consent_recorded_at"]


def test_changing_a_consent_restamps_time_and_version_together(client, settings):
    client.put("/api/patient", json=_body(consent_calls=True))
    conn = sqlite3.connect(settings.db_path)
    try:
        conn.execute("UPDATE patients SET consent_text_version = 'old.v0' WHERE id = 1")
        conn.commit()
    finally:
        conn.close()
    client.app.state.clock.offset_seconds = 300
    changed = client.put(
        "/api/patient", json=_body(consent_calls=True, consent_caregiver_view=True)
    ).json()["patient"]
    assert changed["consent_text_version"] == "2026-11-27.v1"
    assert changed["consent_recorded_at"]


def test_saving_again_with_no_consent_stays_unrecorded(client):
    client.put("/api/patient", json=_body())
    again = client.put("/api/patient", json=_body(name="Renamed")).json()["patient"]
    assert again["consent_recorded_at"] is None and again["consent_text_version"] is None
