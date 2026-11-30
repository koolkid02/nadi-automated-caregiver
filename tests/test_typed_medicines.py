"""What a caregiver types, what Nadi reads from it, and what it still asks (plan 02.1-04, SETUP-01, SETUP-02).

The table is hand-written from how a caregiver would type a prescription, before the parser it tests. Pure and offline:
the real data directory and a fixed IST `now`. A row's expected fields are the typed text `machine.validate_edit`
expects; its expected doubts are what the doubt policy still asks once the medicine is in a chat session.
"""

import ast
from datetime import datetime
from pathlib import Path

import pytest

from app.calls.slots import DEFAULT_MEAL_TIMES
from app.clock import IST
from app.refdata.loader import get_reference_data
from app.rx.machine import Ctx, InvalidInput, apply_input, finalise_rows, new_session, start, typed_medicine
from app.rx.matcher import BrandMatcher
from app.rx.model import Input
from app.rx.typed import MAX_TYPED_CHARS, parse_medicine, split_medicines

DATA = Path("data")
NOW = datetime(2026, 11, 28, 15, 0, tzinfo=IST)


@pytest.fixture(scope="module")
def ctx():
    ref = get_reference_data(DATA)
    return Ctx(ref=ref, matcher=BrandMatcher(ref), now=NOW, meals=dict(DEFAULT_MEAL_TIMES))


def read(text, ctx):
    """Every medicine a typed message states: the parsed fields of each chunk that has a name."""
    fields = [parse_medicine(chunk, ctx) for chunk in split_medicines(text, ctx)]
    return [f for f in fields if "brand" in f]


# (what is typed, the fields of each medicine read from it)
PARSE = [
    # the shape the plan is built around
    ("Dolo 650 1-0-1 after food 5 days", [{"brand": "Dolo", "strength": "650", "pattern": "1-0-1", "food": "PC", "duration": "5"}]),
    (
        "Tab. Pan 40 OD before food 14 days",
        [{"brand": "Pan", "strength": "40", "form": "tablet", "pattern": "OD", "food": "AC", "duration": "14"}],
    ),
    # one medicine or two: a comma starts a new medicine only where a brand name starts
    (
        "Dolo 650 BD 5 days, Pan 40 OD before food 14 days",
        [
            {"brand": "Dolo", "strength": "650", "pattern": "BD", "duration": "5"},
            {"brand": "Pan", "strength": "40", "pattern": "OD", "food": "AC", "duration": "14"},
        ],
    ),
    ("Dolo 650, 1-0-1, after food", [{"brand": "Dolo", "strength": "650", "pattern": "1-0-1", "food": "PC"}]),
    ("Dolo 650 1-0-1\nPan 40 OD", [{"brand": "Dolo", "strength": "650", "pattern": "1-0-1"}, {"brand": "Pan", "strength": "40", "pattern": "OD"}]),
    ("Dolo 650 1-0-1; Pan 40 OD", [{"brand": "Dolo", "strength": "650", "pattern": "1-0-1"}, {"brand": "Pan", "strength": "40", "pattern": "OD"}]),
    # as needed, ongoing: no duration, or no pattern, is not invented
    ("Combiflam SOS", [{"brand": "Combiflam", "pattern": "SOS"}]),
    ("Combiflam as needed", [{"brand": "Combiflam", "pattern": "SOS"}]),
    ("Telma 40 ongoing", [{"brand": "Telma", "strength": "40", "duration": "ongoing"}]),
    # an unsupported form or pattern is carried through, never turned into a daily schedule
    ("Ascoril LS syrup 2 tsp TDS", [{"brand": "Ascoril LS", "form": "syrup", "pattern": "TDS"}]),
    ("Vitamin D weekly", [{"brand": "Vitamin D", "pattern": "weekly"}]),
    ("Dolo 650 once a week", [{"brand": "Dolo", "strength": "650", "pattern": "once a week"}]),
    ("Dolo 650 1-0-1 5 days then 0-0-1", [{"brand": "Dolo", "strength": "650", "pattern": "then", "duration": "5"}]),
    # a name is kept as typed: the matcher and the doubt policy decide what it is
    ("Glucomet 500 1-0-1", [{"brand": "Glucomet", "strength": "500", "pattern": "1-0-1"}]),
    ("Zerodol P 1-0-1 5 days", [{"brand": "Zerodol P", "pattern": "1-0-1", "duration": "5"}]),
    ("Pan-D 40 OD", [{"brand": "Pan-D", "strength": "40", "pattern": "OD"}]),
    ("Augmentin 625 Duo 1-0-1 5 days", [{"brand": "Augmentin 625 Duo", "pattern": "1-0-1", "duration": "5"}]),
    ("Pan 40 mg OD", [{"brand": "Pan", "strength": "40", "pattern": "OD"}]),
    ("Tab Dolo650 1-0-1", [{"brand": "Dolo", "strength": "650", "form": "tablet", "pattern": "1-0-1"}]),
    # tablets per dose
    ("Dolo 650 BD 2 tablets 5 days", [{"brand": "Dolo", "strength": "650", "pattern": "BD", "dose_count": "2", "duration": "5"}]),
    ("Dolo 650 half tablet OD", [{"brand": "Dolo", "strength": "650", "pattern": "OD", "dose_count": "0.5"}]),
    ("Dolo 650 ½ OD", [{"brand": "Dolo", "strength": "650", "pattern": "OD", "dose_count": "0.5"}]),
    # ways of writing a course length
    ("Dolo 650 for 10 days 1-0-1", [{"brand": "Dolo", "strength": "650", "pattern": "1-0-1", "duration": "10"}]),
    ("Dolo 650 1-0-1 1 week", [{"brand": "Dolo", "strength": "650", "pattern": "1-0-1", "duration": "7"}]),
    ("Dolo 650 1-0-1 5d", [{"brand": "Dolo", "strength": "650", "pattern": "1-0-1", "duration": "5"}]),
    ("Atorva 10 HS ongoing", [{"brand": "Atorva", "strength": "10", "pattern": "HS", "duration": "ongoing"}]),
    # Devanagari digits and Hindi food and duration words read as their English forms
    ("Dolo ६५० १-०-१ खाने के बाद ५ दिन", [{"brand": "Dolo", "strength": "650", "pattern": "1-0-1", "food": "PC", "duration": "5"}]),
    ("Dolo 650 1-0-1 khane ke baad 5 din", [{"brand": "Dolo", "strength": "650", "pattern": "1-0-1", "food": "PC", "duration": "5"}]),
    ("Pan 40 OD khali pet 14 din", [{"brand": "Pan", "strength": "40", "pattern": "OD", "food": "AC", "duration": "14"}]),
    # text with no name in front of the timing is not a medicine
    ("1-0-1 after food 5 days", []),
    ("after food", []),
    ("", []),
]


@pytest.mark.parametrize(("text", "expected"), PARSE, ids=[row[0][:40] or "empty" for row in PARSE])
def test_what_is_typed_is_read_into_the_edit_fields(ctx, text, expected):
    assert read(text, ctx) == expected


def test_a_comma_only_splits_where_a_known_brand_starts(ctx):
    assert split_medicines("Dolo 650 BD 5 days, Pan 40 OD", ctx) == ["Dolo 650 BD 5 days", "Pan 40 OD"]
    assert split_medicines("Dolo 650, 1-0-1, after food", ctx) == ["Dolo 650, 1-0-1, after food"]
    assert split_medicines("Dolo 650 1-0-1\n\n  Pan 40 OD;  ", ctx) == ["Dolo 650 1-0-1", "Pan 40 OD"]


# What the doubt policy still asks once the typed medicines are in a chat session: (medicine, question) in order.
# A name that is near or a sound-alike, a missing timing or duration, the tablets per dose for a letter pattern, an
# unlisted name and an unsupported form or pattern are all asked; nothing typed is asked again.
DOUBTS = [
    ("Dolo 650 1-0-1 after food 5 days", []),
    ("Dolo 650 BD 2 tablets 5 days", []),
    ("Combiflam SOS", []),
    ("Glucomet 500 1-0-1 after food 5 days", [("m1", "brand")]),  # near Glycomet: a closed choice
    ("Pan 40 BD 1 tablet 14 days", [("m1", "brand")]),  # Pan-D is a sound-alike: always confirmed
    ("Telma 40 ongoing", [("m1", "brand"), ("m1", "pattern")]),  # Telma H is a sound-alike; no timing typed
    ("Dolo 650 1-0-1 after food", [("m1", "duration")]),
    ("Dolo 650 after food 5 days", [("m1", "pattern")]),
    ("Dolo 650 OD 5 days", [("m1", "dose_count")]),  # OD does not say how many tablets
    ("Ascoril LS syrup 2 tsp TDS", [("m1", "confirm")]),  # Nadi will not schedule a syrup
    ("Vitamin D weekly", [("m1", "confirm")]),  # weekly is not scheduled: kept without reminders or removed, nothing more to ask
    ("Zorbex 1-0-1 5 days", []),  # an unlisted but readable name is kept as written without a question; its form defaults to tablet
    ("Dolo 650 BD 5 days, Pan 40 OD before food 14 days", [("m1", "dose_count"), ("m2", "brand"), ("m2", "dose_count")]),
]


def session_of(text, ctx):
    medicines = []
    for fields in read(text, ctx):
        try:
            medicines.append(typed_medicine(len(medicines) + 1, fields, ctx))
        except InvalidInput:
            continue
    session = new_session(
        prescription_id="a" * 32,
        lang="en",
        source="typed",
        sample_id=None,
        provenance_kind="live",
        provenance_line="Typed by you, not read from a photo",
        cards=[],
        ctx=ctx,
        mode="chat",
    )
    return start(session.model_copy(update={"medicines": medicines}), ctx)


def settle(text, ctx):
    """Answer every question (the first option; Keep at an unlisted name or an unsupported medicine); return the questions."""
    session, turn = session_of(text, ctx)
    asked = []
    for _ in range(40):
        aw = turn.awaiting
        if aw.kind == "summary":
            return session, asked
        ids = [o.id for o in aw.options]
        asked.append((aw.medicine_id, aw.field if aw.kind == "field" else aw.kind))
        pick = "keep" if "keep" in ids else ("correct" if "correct" in ids else ids[0])
        session, turn = apply_input(session, Input(type="choice", value=pick, medicine_id=aw.medicine_id, source="tap"), ctx)
    raise AssertionError("did not reach the summary")


@pytest.mark.parametrize(("text", "expected"), DOUBTS, ids=[row[0][:40] for row in DOUBTS])
def test_the_doubt_policy_asks_exactly_what_was_not_typed_or_is_not_sure(ctx, text, expected):
    _session, asked = settle(text, ctx)
    assert asked == expected


def test_typed_values_are_the_senders_own_and_the_card_says_so(ctx):
    session, _asked = settle("Dolo 650 1-0-1 after food 5 days", ctx)
    med = session.medicines[0]
    assert med.origin == "caregiver" and med.status == "confirmed"
    for name in ("brand", "strength", "pattern", "food", "duration_days"):
        assert med.fields[name].source == "caregiver_text", name
        assert med.fields[name].original is None  # never recorded as extracted from a photo
    assert session.source == "typed" and session.provenance_line == "Typed by you, not read from a photo"


def test_a_near_name_is_not_settled_by_typing_it(ctx):
    med = typed_medicine(1, {"brand": "Glucomet", "strength": "500"}, ctx)
    assert med.fields["brand"].source == "typed" and med.matched_family is None  # still asked as a closed choice
    sound_alike = typed_medicine(1, {"brand": "Pan", "strength": "40"}, ctx)
    assert sound_alike.fields["brand"].source == "typed"  # Pan-D exists: always confirmed


def test_a_field_that_fails_its_check_is_dropped_and_asked_not_guessed(ctx):
    med = typed_medicine(1, {"brand": "Dolo", "strength": "999", "duration": "soon", "food": "whenever", "pattern": "1-0-1"}, ctx)
    assert med.fields["strength"].value is None  # not a Dolo strength
    assert med.fields["duration_days"].value is None  # not a number of days
    assert med.fields["food"].value is None  # not AC, PC or none
    assert med.fields["pattern"].value == "1-0-1"
    # A timing Nadi cannot read is kept as typed and sent to the unsupported turn: never turned into a daily schedule.
    unreadable = typed_medicine(1, {"brand": "Dolo", "pattern": "whenever"}, ctx)
    assert unreadable.unsupported_reason == "pattern_unreadable"
    with pytest.raises(InvalidInput):
        typed_medicine(1, {"pattern": "OD"}, ctx)  # no name, no medicine


def test_nothing_unsupported_becomes_a_daily_schedule(ctx):
    for text, reason in (("Ascoril LS syrup 2 tsp TDS", "syrup"), ("Vitamin D weekly", "weekly"), ("Dolo 650 1-0-1 5 days then 0-0-1", "taper")):
        session, _asked = settle(text, ctx)
        (row,) = finalise_rows(session, ctx)
        assert row["unsupported_reason"] == reason, text
        assert row["slots_json"] == "[]" and row["start_date"] is None, text


def test_an_open_question_blocks_the_schedule(ctx):
    session, turn = session_of("Telma 40 ongoing", ctx)
    assert turn.awaiting.kind == "field"  # the sound-alike name is asked before anything is saved
    with pytest.raises(Exception, match="not confirmed"):
        finalise_rows(session, ctx)


def test_typed_py_is_pure_and_bounded():
    source = Path("app/rx/typed.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    modules = [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module]
    modules += [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    assert [m for m in modules if m.startswith(("app.db", "app.api", "app.providers"))] == []
    assert not [m for m in modules if m in ("datetime", "time", "requests", "httpx", "sqlite3")]
    assert MAX_TYPED_CHARS == 1000


def test_an_unlisted_readable_name_is_kept_as_written_without_a_question_and_the_form_defaults_to_tablet(ctx):
    session, turn = session_of("Zorbex 1-0-1 5 days", ctx)
    said = {s.phrase_id for s in turn.say}
    assert not {"rb_unmatched", "ask_unmatched_next", "ask_form"} & said
    med = session.medicines[0]
    assert text_of_brand(med).lower().startswith("zorbex") and med.matched_family is None
    assert med.fields["form"].value == "tablet"
    assert all("medicine 1" not in s.text for s in turn.say)


def text_of_brand(med):
    return str(med.fields["brand"].value)
