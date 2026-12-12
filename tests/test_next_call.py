"""Demo control: Next call jumps the demo clock to just before the next scheduled dose slot."""

from tests.test_dose_flow import agree_setup
from tests.test_setup_flow import open_chat_client


def test_next_call_says_there_are_no_slots_without_a_schedule(client):
    body = client.post("/api/demo/next-call").json()
    assert body["jumped"] is False and "no more scheduled" in body["message"]


def test_next_call_jumps_to_just_before_the_next_slot(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    before = client.get("/api/clock").json()["now_iso"]
    body = client.post("/api/demo/next-call").json()
    assert body["jumped"] is True and body["slot"] and "rings in a few seconds" in body["message"]
    assert client.get("/api/clock").json()["now_iso"] != before
    assert client.post("/api/demo/reset-clock").status_code == 200  # Reset clock still works


def test_the_phone_page_has_the_next_call_button(client):
    assert "Next call" in client.get("/static/js/phone_main.js").text
