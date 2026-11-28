"""The summary tells the truth: IST dose times per meal slot, dates, honesty labels, SOS and the rules (plan 02-06).

The API tests run the printed sample with the app clock at Sat 28 Nov 2026 15:00 IST (the rx_client
fixture) and default meal times. The reducer tests build small prescriptions straight from cards.
"""

from datetime import datetime
from pathlib import Path

import pytest

from app.calls.slots import DEFAULT_MEAL_TIMES
from app.clock import IST
from app.db.connection import connect
from app.refdata.loader import get_reference_data
from app.rx.machine import Ctx, apply_input, finalise_rows, new_session, start
from app.rx.matcher import BrandMatcher
from app.rx.model import Input
from app.samples import cards_from_response

HAND_WRITTEN = "Hand-written fixture (not recorded output)"
DATA = Path("data")
NOW = datetime(2026, 11, 28, 15, 0, tzinfo=IST)
DUP_PARACETAMOL = "Two medicines contain paracetamol — please confirm with your doctor."


def start_printed(client):
    res = client.post("/api/rx/sample/printed")
    assert res.status_code == 200, res.text
    return res.json()


def summary_of(client, walk):
    turn = walk(client, start_printed(client))
    assert turn["status"] == "summary"
    return turn, turn["view"]["summary"]


# -- Task 1: the summary over the printed sample ------------------------------------------


def test_the_printed_summary_groups_ist_dose_times_per_meal_slot(rx_client, rx_walk):
    _turn, summary = summary_of(rx_client, rx_walk)
    groups = {g["meal"]: g for g in summary["groups"]}
    assert [g["meal"] for g in summary["groups"]] == ["breakfast", "dinner"]

    breakfast = groups["breakfast"]
    assert breakfast["meal_label"] == "Breakfast"
    assert [(e["time"], e["phase_label"], e["names"]) for e in breakfast["entries"]] == [
        ("07:30", "before food", ["Pan 40"]),
        ("08:30", "after food", ["Dolo 650"]),
    ]
    dinner = groups["dinner"]
    assert [(e["time"], e["phase_label"], e["names"]) for e in dinner["entries"]] == [
        ("21:00", "after food", ["Dolo 650"]),
    ]


def test_each_summary_medicine_has_its_times_and_dates(rx_client, rx_walk):
    _turn, summary = summary_of(rx_client, rx_walk)
    by_name = {m["name"]: m for m in summary["medicines"]}
    assert set(by_name) == {"Dolo 650", "Pan 40", "Combiflam"}

    dolo = by_name["Dolo 650"]
    assert dolo["times_line"] == "08:30 after breakfast, 21:00 after dinner"
    assert dolo["dates_line"] == "from 28 Nov to 2 Dec"
    assert dolo["ingredients_line"] == "paracetamol"

    pan = by_name["Pan 40"]
    assert pan["times_line"] == "07:30 before breakfast"
    assert pan["dates_line"] == "from 29 Nov to 12 Dec"

    combiflam = by_name["Combiflam"]
    assert combiflam["times_line"] == "When needed — no reminder"
    assert combiflam["dates_line"] is None
    assert combiflam["kind"] == "sos"


def test_every_summary_card_of_a_hand_written_fixture_carries_the_label(rx_client, rx_walk):
    turn, summary = summary_of(rx_client, rx_walk)
    assert len(summary["medicines"]) == 3
    for card in summary["medicines"]:
        assert card["provenance_label"] == "Hand-written fixture (not recorded output)"
    assert turn["view"]["provenance"]["kind"] == "hand_written"


def test_the_saved_rows_have_the_same_dates_as_the_preview(rx_client, rx_walk):
    turn, summary = summary_of(rx_client, rx_walk)
    preview = {m["name"]: m["dates_line"] for m in summary["medicines"]}
    done = rx_client.post(f"/api/rx/{turn['prescription_id']}/confirm", json={"expected_version": turn["version"]})
    assert done.status_code == 200, done.text

    conn = connect(rx_client.app.state.settings.db_path)
    try:
        rows = {r["brand"]: r for r in conn.execute("SELECT * FROM medicines")}
    finally:
        conn.close()
    assert (rows["Dolo 650"]["start_date"], rows["Dolo 650"]["end_date"]) == ("2026-11-28", "2026-12-02")
    assert (rows["Pan 40"]["start_date"], rows["Pan 40"]["end_date"]) == ("2026-11-29", "2026-12-12")
    assert rows["Combiflam"]["start_date"] is None and rows["Combiflam"]["end_date"] is None
    assert preview["Dolo 650"] == "from 28 Nov to 2 Dec"
    assert preview["Pan 40"] == "from 29 Nov to 12 Dec"


def test_an_ongoing_medicine_says_no_end_date():
    # A small prescription through the reducer's own view (the same _plan the saved rows use).
    ctx = small_ctx()
    session, turn = run_to_summary(ctx, [{"brand": "Atorva 10", "strength": "10", "pattern": "HS", "food": None, "duration_days": "ongoing"}])
    card = turn.view["summary"]["medicines"][0]
    assert card["dates_line"] == "No end date (ongoing)"
    assert card["times_line"] == "22:00 at bedtime"
    row = finalise_rows(session, ctx)[0]
    assert row["ongoing"] == 1 and row["end_date"] is None


def test_a_recorded_sample_is_labelled_as_recorded_and_a_live_one_has_no_label():
    ctx = small_ctx()
    cards = cards_for({"brand": "Dolo 650", "strength": "650"})
    for kind, expected in (("recorded", "Recorded Sarvam Document AI output"), ("live", None)):
        session = new_session(
            prescription_id="a" * 32, lang="en", source="sample", sample_id="x",
            provenance_kind=kind, provenance_line="x", cards=cards, ctx=ctx,
        )  # fmt: skip
        session, turn = walk_reducer(session, ctx)
        assert turn.view["summary"]["medicines"][0]["provenance_label"] == expected


# -- reducer helpers -----------------------------------------------------------------------


def small_ctx():
    ref = get_reference_data(DATA)
    return Ctx(ref=ref, matcher=BrandMatcher(ref), now=NOW, meals=dict(DEFAULT_MEAL_TIMES))


def cards_for(*meds, conf=0.9):
    """Cards for small hand-made prescriptions; a field given as None is 'not read' with confidence 0."""
    items, annotations = [], []
    for med in meds:
        base = {"brand": None, "strength": None, "form": "tablet", "dose_count": 1, "pattern": "1-0-1", "food": "PC", "duration_days": 5}
        base.update(med)
        items.append(base)
        annotations.append({k: {"confidence": conf if v is not None else 0.0} for k, v in base.items()})
    return cards_from_response({"result": {"medicines": items}, "annotations": {"medicines": annotations}})


def walk_reducer(session, ctx, limit=60):
    """Start the dialog and answer by tap (Correct, Keep, the first option) until the summary."""
    session, turn = start(session, ctx)
    for _ in range(limit):
        aw = turn.awaiting
        if aw.kind == "summary":
            return session, turn
        ids = [o.id for o in aw.options]
        if aw.kind == "confirm":
            value = "correct" if "correct" in ids else "keep"
        elif aw.kind == "brand_free":
            value = "keep"
        else:
            value = ids[0]
        session, turn = apply_input(session, Input(type="choice", value=value, medicine_id=aw.medicine_id), ctx)
    raise AssertionError("never reached the summary")


def run_to_summary(ctx, meds, lang="en"):
    session = new_session(
        prescription_id="a" * 32, lang=lang, source="sample", sample_id="x",
        provenance_kind="hand_written", provenance_line="test", cards=cards_for(*meds), ctx=ctx,
    )  # fmt: skip
    return walk_reducer(session, ctx)

