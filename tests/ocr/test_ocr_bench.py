"""The corpus is well formed, the scoring counts what it says, and the pipeline feeds the existing flow."""

import json
from pathlib import Path

import pytest
from tests.ocr.conftest import CORPUS, need_engine  # noqa: F401

from app.config import Settings
from app.rx.ocr import consensus, pipeline
from app.rx.ocr.bench import Tally, align, applicable, field_correct, load_corpus
from app.rx.ocr.parse import FIELDS, ParsedField, ParsedRow, ParseResult
from app.samples import cards_from_response


def row(brand, strength=None, dose=None, pattern=None, food=None, days=None, status="ok", questions=()):
    fields = {name: ParsedField() for name in FIELDS}
    for name, value in zip(FIELDS, (brand, strength, None, dose, pattern, food, days)):
        fields[name] = ParsedField(value, 0.95 if value is not None else None)
    return ParsedRow(fields, status, questions=list(questions))


TRUTH = {"brand": "Dolo 650", "strength": "650 mg", "dose_count": None, "pattern": "1-0-1", "food": "PC", "duration_days": 5}


def test_corpus_has_at_least_25_wellformed_cases():
    cases = load_corpus(CORPUS)
    assert len(cases) >= 25
    categories = {c["category"] for c in cases}
    assert {"printed_list", "letterhead", "handwriting_font", "shorthand", "hindi", "noisy", "two_column", "pdf_text", "real_style"} <= categories
    for c in cases:
        assert Path(c["_path"]).is_file(), c["id"]
        assert c["medicines"], c["id"]
        for m in c["medicines"]:
            assert set(m) == {"brand", "strength", "dose_count", "pattern", "food", "duration_days"}, c["id"]
        assert json.loads((CORPUS / f"{c['id']}.json").read_text(encoding="utf-8"))["id"] == c["id"]


def test_the_real_style_sample_has_the_ground_truth_the_user_gave():
    truth = json.loads((CORPUS / "real_citycare.json").read_text(encoding="utf-8"))["medicines"]
    assert [(m["brand"], m["strength"], m["pattern"], m["food"], m["duration_days"]) for m in truth] == [
        ("Paracetamol", "500 mg", "SOS", None, 5), ("Amoxicillin", "500 mg", "BD", "PC", 5), ("Cetirizine", "10 mg", "HS", None, 5),
    ]  # fmt: skip


def test_field_scoring_compares_names_by_base_strengths_by_number_and_schedules_by_meaning(ref):
    ok = field_correct(TRUTH, row("Dolo", "650", None, "1-0-1", "PC", 5), ref)
    assert all(ok.values()), ok
    assert field_correct({**TRUTH, "pattern": "BD"}, row("Dolo 650", "650 mg", None, "twice daily", "PC", 5), ref)["schedule"]
    assert not field_correct(TRUTH, row("Dolo 650", "500 mg", None, "1-0-1", "PC", 5), ref)["strength"]
    assert not field_correct(TRUTH, row("Dolo 650", "650 mg", None, "1-0-1", None, 5), ref)["food"]


def test_tally_separates_flagged_from_wrong_but_confident(ref):
    truth = [TRUTH, {**TRUTH, "brand": "Pan 40", "strength": "40 mg"}, {**TRUTH, "brand": "Cetzine 10", "strength": "10 mg"}, {**TRUTH, "brand": "Telma 40"}]
    result = ParseResult(
        [
            row("Dolo 650", "650 mg", None, "1-0-1", "PC", 5),  # right, confident
            row("Pan 40", "40 mg", None, "1-0-1", "PC", 7),  # wrong days, confident: dangerous
            row("Cetzine 10", "10 mg", None, "1-0-1", "PC", 7, status="needs_check"),  # wrong, flagged
            row("Invented 5", "5 mg", None, "OD", None, 3),  # a row that matches nothing, confident
        ],
        [],
    )
    t = Tally()
    t.add_case(truth, result, ref, 10)
    assert (t.exact_ok, t.wrong_confident, t.wrong_flagged, t.missed, t.spurious_ok) == (1, 1, 1, 1, 1)
    assert t.dangerous == 2 and t.truth_rows == 4


def test_a_missing_duration_the_flow_asks_about_counts_as_flagged_not_dangerous(ref):
    t = Tally()
    t.add_case([TRUTH], ParseResult([row("Dolo 650", "650 mg", None, "1-0-1", "PC", None, questions=["duration_days"])], []), ref, 1)
    assert t.wrong_flagged == 1 and t.wrong_confident == 0


def test_alignment_pairs_by_name_similarity_not_order():
    mapping = align([{"brand": "Pan 40"}, {"brand": "Dolo 650"}], [row("Dolo 650"), row("Pan 40")])
    assert mapping == {0: 1, 1: 0}


def test_pdf_text_is_applied_to_pdfs_only():
    engine = need_engine("pdf_text")
    cases = {c["id"]: c for c in load_corpus(CORPUS)}
    assert applicable(engine, cases["pdf_text_01"]) and not applicable(engine, cases["print_01"])


def test_the_text_pdf_corpus_cases_parse_to_their_truth_with_no_ocr(ref, parser):
    engine = need_engine("pdf_text")
    for case in load_corpus(CORPUS):
        if case["category"] != "pdf_text":
            continue
        rows = parser.parse(engine.read(Path(case["_path"]).read_bytes()).lines).rows
        t = Tally()
        t.add_case(case["medicines"], ParseResult(rows, []), ref, 1)
        assert t.wrong_confident == 0 and t.missed == 0, case["id"]
        assert t.field_ok["name"] == len(case["medicines"]) and t.field_ok["schedule"] == len(case["medicines"]), case["id"]


def test_consensus_flags_what_two_engines_do_not_agree_on():
    a = ParseResult([row("Dolo 650", "650 mg", None, "1-0-1", "PC", 5), row("Pan 40", "40 mg", None, "1-0-0", "AC", 7)], [])
    b = ParseResult([row("Dolo 650", "650 mg", None, "1-0-1", "PC", 5), row("Pan 40", "40 mg", None, "1-0-0", "AC", 1)], [])
    merged = consensus.merge(a, b)
    assert [r.status for r in merged.rows] == ["ok", "needs_check"] and "engines_disagree:duration_days" in merged.rows[1].reasons


def test_the_pipeline_turns_a_text_pdf_into_cards_for_the_existing_flow(ref):
    need_engine("pdf_text")
    response = pipeline.read_sync("pdf_text", (CORPUS / "pdf_text_02.pdf").read_bytes(), ref)
    cards = cards_from_response(response)
    assert [c.fields["brand"].value for c in cards] == ["Paracetamol", "Azithromycin", "Ondansetron", "Atorvastatin"]
    assert cards[0].fields["pattern"].value.lower() == "bd"


def test_the_default_leaves_the_vision_provider_path_unchanged():
    assert Settings().nadi_ocr_engine == ""
    assert pipeline.AUTO in pipeline.valid_names()
