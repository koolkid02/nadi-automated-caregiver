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



# -- Task 2: SOS once, unsupported never daily, the duplicate caution is the only advice ----------

from app.rx.machine import reopen  # noqa: E402
from app.samples import load_fixture, normalize_fixture  # noqa: E402

SOS_LINE = "Medicines marked 'when needed' get no reminder — Nadi will not call for them."
SUMMARY_LINE = "Here is the full list. Please check it and confirm the schedule."
UNSUPPORTED_ASK = "Keep it without reminders, or remove it?"


def texts(turn):
    return [s.text for s in turn.say]


def printed_session(ctx, lang="en"):
    view = normalize_fixture(load_fixture(DATA, "printed"), "printed")
    return new_session(
        prescription_id="a" * 32, lang=lang, source="sample", sample_id="printed",
        provenance_kind="hand_written", provenance_line=view.provenance.line, cards=view.medicines, ctx=ctx,
    )  # fmt: skip


def answer_until(session, turn, ctx, stop, limit=60):
    """Tap Correct, Keep or the first option until `stop(turn)`; returns (session, turn, [every turn's say texts])."""
    spoken = []
    for _ in range(limit):
        if stop(turn):
            return session, turn, spoken
        aw = turn.awaiting
        ids = [o.id for o in aw.options]
        value = "correct" if "correct" in ids else "keep" if "keep" in ids else ids[0]
        if aw.kind == "field" and aw.field == "strength" and "strength:650" in ids:
            value = "strength:650"
        session, turn = apply_input(session, Input(type="choice", value=value, medicine_id=aw.medicine_id), ctx)
        spoken.append(texts(turn))
    raise AssertionError("did not stop")


def test_the_printed_sample_says_sos_then_the_paracetamol_caution_once_then_the_summary():
    ctx = small_ctx()
    session, turn = start(printed_session(ctx), ctx)
    session, turn, spoken = answer_until(session, turn, ctx, lambda t: t.status == "summary")
    assert texts(turn) == ["Got it.", SOS_LINE, DUP_PARACETAMOL, SUMMARY_LINE]
    # Neither line was said at any earlier turn.
    for earlier in spoken[:-1]:
        assert SOS_LINE not in earlier and DUP_PARACETAMOL not in earlier
    assert session.sos_explained is True and session.dup_cautioned is True
    summary = turn.view["summary"]
    assert summary["sos_note"] == SOS_LINE
    assert [c["text"] for c in summary["dup_cautions"]] == [DUP_PARACETAMOL]


def test_reopening_and_reconfirming_a_card_does_not_repeat_either_line():
    ctx = small_ctx()
    session, turn = start(printed_session(ctx), ctx)
    session, turn, _ = answer_until(session, turn, ctx, lambda t: t.status == "summary")
    session, turn = reopen(session, "m1", ctx)
    session, turn, spoken = answer_until(session, turn, ctx, lambda t: t.status == "summary")
    assert texts(turn) == ["Got it.", SUMMARY_LINE]
    for said in spoken:
        assert SOS_LINE not in said and DUP_PARACETAMOL not in said
    # The summary still carries both, so they are never lost.
    assert turn.view["summary"]["sos_note"] == SOS_LINE
    assert len(turn.view["summary"]["dup_cautions"]) == 1


def test_the_caution_is_the_filled_template_and_nothing_else():
    ctx = small_ctx()
    session, turn = start(printed_session(ctx), ctx)
    session, turn, _ = answer_until(session, turn, ctx, lambda t: t.status == "summary")
    caution = next(s for s in turn.say if s.phrase_id == "dup_caution")
    assert caution.text == DUP_PARACETAMOL
    assert caution.text.count(".") == 1 and caution.text.endswith("doctor.")
    assert not any(word in caution.text.lower() for word in ("avoid", "stop", "should not", "do not", "dose", "safe"))


def test_the_caution_in_hindi_is_the_hindi_template_filled():
    ctx = small_ctx()
    session, turn = start(printed_session(ctx, "hi"), ctx)
    session, turn, _ = answer_until(session, turn, ctx, lambda t: t.status == "summary")
    caution = next(s for s in turn.say if s.phrase_id == "dup_caution")
    assert caution.text == "दो दवाओं में paracetamol है — कृपया अपने डॉक्टर से पूछ लें।"
    assert caution.lang == "hi"


def test_pan_40_and_pan_d_share_pantoprazole():
    ctx = small_ctx()
    session, turn = run_to_summary(
        ctx,
        [
            {"brand": "Pan 40", "strength": "40", "pattern": "1-0-0", "food": "AC"},
            {"brand": "Pan-D", "strength": "40", "form": "capsule", "pattern": "1-0-0", "food": "AC"},
        ],
    )
    assert [c["text"] for c in turn.view["summary"]["dup_cautions"]] == [
        "Two medicines contain pantoprazole — please confirm with your doctor."
    ]
    assert turn.view["summary"]["sos_note"] is None


def test_medicines_with_no_shared_ingredient_get_no_caution():
    ctx = small_ctx()
    session, turn = run_to_summary(
        ctx,
        [
            {"brand": "Dolo 650", "strength": "650"},
            {"brand": "Pan 40", "strength": "40", "pattern": "1-0-0", "food": "AC"},
        ],
    )
    assert turn.view["summary"]["dup_cautions"] == []
    assert not any(s.phrase_id == "dup_caution" for s in turn.say)
    assert session.dup_cautioned is False


def test_an_unmatched_medicine_never_takes_part_in_the_caution():
    ctx = small_ctx()
    # "Paracetamol Forte Zed" is not on Nadi's list: kept as written, its ingredients are unknown.
    session, turn = run_to_summary(
        ctx,
        [
            {"brand": "Dolo 650", "strength": "650"},
            {"brand": "Zzyqx Forte", "strength": "500"},
        ],
    )
    assert turn.view["summary"]["dup_cautions"] == []
    assert session.dup_cautioned is False


def only_medicine(ctx, med, lang="en"):
    session = new_session(
        prescription_id="a" * 32, lang=lang, source="sample", sample_id="x",
        provenance_kind="hand_written", provenance_line="test", cards=cards_for(med), ctx=ctx,
    )  # fmt: skip
    return start(session, ctx)


@pytest.mark.parametrize(
    ("med", "brand", "reason"),
    [
        ({"brand": "Dolo 650", "strength": "650", "pattern": "once weekly"}, "Dolo 650", "weekly"),
        ({"brand": "Ascoril LS", "strength": "30", "form": "syrup", "pattern": "1-0-1"}, "Ascoril LS", "syrup"),
        ({"brand": "Lantus", "strength": "100", "form": "injection", "pattern": "HS"}, "Lantus", "insulin"),
        ({"brand": "Lantus", "strength": "100", "form": "tablet", "pattern": "HS"}, "Lantus", "insulin"),
    ],
)
def test_an_unsupported_medicine_is_flagged_and_can_only_be_kept_without_reminders_or_removed(med, brand, reason):
    ctx = small_ctx()
    session, turn = only_medicine(ctx, med)
    # Walk past any doubt questions that come before the unsupported reason shows (none should block it).
    assert turn.awaiting.reason == "unsupported", (texts(turn), turn.awaiting)
    assert session.medicines[0].unsupported_reason == reason
    assert texts(turn)[-2:] == [f"{brand}: I can't schedule this — please ask your doctor or pharmacist.", UNSUPPORTED_ASK]
    assert [o.id for o in turn.awaiting.options] == ["keep", "remove"]
    assert [o.label for o in turn.awaiting.options] == ["Keep without reminders", "Remove"]
    # No duration, timing or dose question is ever asked, and a bare yes does not keep it.
    again, reply = apply_input(session, Input(type="intent", value="yes", medicine_id="m1"), ctx)
    assert again.medicines[0].status == "pending"
    assert texts(reply)[0].startswith("Please choose one")

    kept, turn = apply_input(session, Input(type="choice", value="keep", medicine_id="m1"), ctx)
    assert turn.status == "summary"
    row = finalise_rows(kept, ctx)[0]
    assert row["slots_json"] == "[]" and row["start_date"] is None and row["end_date"] is None
    assert row["unsupported_reason"] == reason
    card = turn.view["summary"]["medicines"][0]
    assert card["kind"] == "unsupported" and card["times_line"] == "Not scheduled — no reminder"
    assert card["dates_line"] is None
    assert turn.view["summary"]["groups"] == []

    removed, turn = apply_input(session, Input(type="choice", value="remove", medicine_id="m1"), ctx)
    assert removed.medicines[0].status == "removed"


def test_a_pattern_cannot_be_chosen_for_a_clinical_reason_such_as_weekly():
    ctx = small_ctx()
    session, turn = only_medicine(ctx, {"brand": "Dolo 650", "strength": "650", "pattern": "once weekly"})
    with pytest.raises(Exception):  # noqa: B017 - InvalidInput: the option was not offered
        apply_input(session, Input(type="choice", value="pattern:OD", medicine_id="m1"), ctx)


def test_an_unreadable_pattern_can_be_corrected_and_then_reads_back_normally():
    ctx = small_ctx()
    session, turn = only_medicine(ctx, {"brand": "Dolo 650", "strength": "650", "pattern": "1-0-l"})
    assert turn.awaiting.reason == "unsupported"
    assert session.medicines[0].unsupported_reason == "pattern_unreadable"
    ids = [o.id for o in turn.awaiting.options]
    assert ids[:2] == ["keep", "remove"] and "pattern:1-0-1" in ids
    assert texts(turn)[-2].startswith("Dolo 650: I can't schedule this")

    session, turn = apply_input(session, Input(type="choice", value="pattern:1-0-1", medicine_id="m1"), ctx)
    med = session.medicines[0]
    assert med.unsupported_reason is None
    assert med.fields["pattern"].value == "1-0-1" and med.fields["pattern"].source == "caregiver_tap"
    assert turn.awaiting.kind == "confirm" and turn.awaiting.reason is None
    assert texts(turn)[-1] == "Dolo 650, one tablet, in the morning and at night, after food, for 5 days. Is that correct?"


def test_an_sos_medicine_is_never_asked_a_duration_and_is_not_unsupported():
    ctx = small_ctx()
    session, turn = only_medicine(ctx, {"brand": "Combiflam", "strength": None, "pattern": "SOS", "duration_days": None})
    assert turn.awaiting.kind == "confirm" and turn.awaiting.reason is None
    assert session.medicines[0].is_sos is True
