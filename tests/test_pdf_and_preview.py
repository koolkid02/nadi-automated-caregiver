"""PDF prescriptions become a page-1 JPEG; the setup voice preview returns the welcome line."""
from pathlib import Path

import pytest

from app.rx.photo import prepare_photo

CORPUS = Path(__file__).resolve().parents[1] / "data" / "eval" / "rx_corpus"


def test_pdf_becomes_a_jpeg():
    if not (CORPUS / "pdf_text_01.pdf").is_file():
        pytest.skip("the sample prescription corpus is not in this checkout")
    for name in ("pdf_text_01.pdf", "pdf_scan_01.pdf"):
        assert prepare_photo((CORPUS / name).read_bytes())[:3] == b"\xff\xd8\xff"


def test_voice_preview_returns_the_welcome_line(client):
    for lang in ("en", "hi"):
        body = client.get(f"/api/setup/voice-preview?lang={lang}").json()
        assert body["lang"] == lang and "Nadi" in body["text"]


def test_bracketed_tags_after_a_grid_are_read():
    import json

    from app.schedule.patterns import parse_pattern

    short = json.load(open(Path(__file__).resolve().parents[1] / "data" / "shorthand.json"))
    assert parse_pattern("1-0-0 (OD)", short).slots == (("breakfast", 1.0),)
    assert parse_pattern("1-0-0 (AC)", short).status == "ok"
    assert parse_pattern("0-0-1 (HS)", short).slots == (("bedtime", None),)


def test_a_meal_named_in_the_food_field_becomes_the_timing():
    import json

    from app.schedule.patterns import parse_pattern

    short = json.load(open(Path(__file__).resolve().parents[1] / "data" / "shorthand.json"))
    assert parse_pattern("with evening meal", short).slots == (("dinner", None),)
    assert parse_pattern("after lunch", short).slots == (("lunch", None),)
    assert parse_pattern("with breakfast and dinner", short).status == "unsupported"


def test_pattern_left_empty_by_the_reader_is_taken_from_the_food_text(client):
    from app.rx.machine import _timing_from_food_text
    from app.samples import cards_from_response

    response = {"result": {"medicines": [{"brand": "Demoformin", "strength": "500 mg", "form": "tablet", "dose_count": 1,
                                          "pattern": None, "food": "with evening meal", "duration_days": 5}]}}
    cards = cards_from_response(response)
    ctx = type("C", (), {"ref": client.app.state.ref})()
    _timing_from_food_text(cards, ctx)
    assert cards[0].fields["pattern"].value == "with evening meal"
    assert cards[0].fields["food"].value is None


def test_running_out_is_heard_in_many_wordings():
    from app.calls import events
    from app.config import Settings
    from app.refdata.loader import get_reference_data

    ref = get_reference_data(Settings().nadi_data_dir)
    out = [
        "I did take the medicines, but they are over right now.",
        "My medicines are over",
        "the tablets got finished",
        "my pills are empty",
        "no more tablets left",
        "dawai khatam ho gayi",
        "दवाई खत्म हो गई",
    ]
    for text in out:
        assert "order_request" in events.matched(text, ref), text
    fine = ["I took them over dinner", "my medicines are not over", "I am over the fever", "I took my medicines"]
    for text in fine:
        assert "order_request" not in events.matched(text, ref), text
