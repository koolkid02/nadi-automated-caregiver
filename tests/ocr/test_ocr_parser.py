"""The deterministic parser: lines in, medicine rows out. No OCR engine, no model, no network."""

from app.rx.ocr.base import Line
from app.rx.ocr.parse import FIELDS
from app.samples import cards_from_response

SAMPLE = [
    "CityCare Clinic  12, MG Road, Bengaluru - 560001",
    "General Medicine & Family Care  +91 80 4567 8900",
    "Patient Name:  Rohan Mehta  Date:  24 Jan 2025",
    "Age / Sex:  32 years / Male  Patient ID:  CC10458",
    "Rx  1. Paracetamol 500 mg  (5 days)",
    "Take 1 tablet every 6-8 hours as needed for fever",
    "2. Amoxicillin 500 mg  (5 days)",
    "Take 1 tablet twice daily after food",
    "3. Cetirizine 10 mg  (5 days)",
    "Take 1 tablet at night",
    "Advice:",
    "Rest and maintain adequate hydration.",
    "Follow up if symptoms persist beyond 5 days.",
    "Dr. Ananya Rao  MBBS, MD (Internal Medicine)",
    "Reg. No. KMC 98765",
]


def values(row):
    return {name: row.fields[name].value for name in FIELDS}


def test_the_letterhead_sample_gives_three_rows_and_no_header_or_advice_rows(parser):
    result = parser.parse(SAMPLE)
    assert [r.fields["brand"].value for r in result.rows] == ["Paracetamol", "Amoxicillin", "Cetirizine 10"]
    first, second, third = result.rows
    assert values(first)["strength"] == "500 mg" and values(first)["duration_days"] == 5 and values(first)["dose_count"] == 1.0
    assert "as needed" in values(first)["pattern"]
    assert values(second)["pattern"] == "twice daily" and values(second)["food"] == "PC"
    assert values(third)["pattern"] == "at night" and values(third)["strength"] == "10 mg"
    assert all(r.status == "ok" for r in result.rows)
    assert result.warnings == []


def test_the_instruction_line_beneath_joins_its_medicine_even_when_ocr_reads_one_as_a_pipe(parser):
    result = parser.parse(["1. Amoxicillin 500 mg (5 days)", "Take | tablet twice daily after food"])
    row = result.rows[0]
    assert row.fields["dose_count"].value == 1.0 and "(I read as 1)" in row.fields["dose_count"].how


def test_shorthand_and_noise_repairs(parser):
    result = parser.parse(["1. Tab. Dolo 650 1-O-1 x 3 days", "2. Tab. Paracetarnol 5OO mg BD pc 5 din"])
    dolo, para = result.rows
    assert values(dolo)["pattern"] == "1-0-1" and values(dolo)["strength"] == "650 mg" and values(dolo)["duration_days"] == 3
    assert values(para)["brand"] == "Paracetamol" and values(para)["strength"] == "500 mg"  # rn -> m, 5OO -> 500
    assert values(para)["food"] == "PC" and values(para)["duration_days"] == 5
    assert para.fields["brand"].confidence < 1.0  # a repaired name is less sure than a clean one


def test_a_name_not_in_drugs_csv_is_kept_raw_and_needs_check(parser):
    row = parser.parse(["1. Tab. Zyxorplan 500 mg BD x 5 days"]).rows[0]
    assert row.status == "needs_check" and "brand_not_matched" in row.reasons
    assert row.fields["brand"].value == "Zyxorplan"  # the raw text, never a neighbour
    assert row.family is None


def test_a_near_miss_is_listed_as_a_candidate_but_never_chosen(parser):
    row = parser.parse(["1. Tab. Paracetamel 500 mg BD x 5 days"]).rows[0]
    assert row.status == "needs_check"
    assert row.fields["brand"].value != "Paracetamol"


def test_a_strength_no_row_has_is_flagged_not_mapped(parser):
    row = parser.parse(["Tab. Dolo 550 1-0-1"]).rows[0]
    assert row.status == "needs_check" and "strength_not_in_list" in row.reasons


def test_sound_alike_names_are_always_flagged(parser):
    row = parser.parse(["Tab. Pan 40 1-0-0 x 7 days"]).rows[0]
    assert row.status == "needs_check" and "sound_alike" in row.reasons


def test_a_letter_pattern_without_a_dose_is_a_question_for_the_flow_not_a_guess(parser):
    row = parser.parse(["Tab. Metformin 500 mg BD after food x 30 days"]).rows[0]
    assert row.fields["dose_count"].value is None and "dose_count" in row.questions and row.status == "ok"


def test_hindi_instruction_lines(parser):
    row = parser.parse(["Tab. Dolo 650 सुबह शाम खाने के बाद 5 दिन"]).rows[0]
    assert values(row)["pattern"] == "सुबह शाम" and values(row)["food"] == "PC" and values(row)["duration_days"] == 5
    weeks = parser.parse(["Tab. Limcee 500 सुबह शाम 2 हफ्ते"]).rows[0]
    assert weeks.fields["duration_days"].value == 14


def test_devanagari_digits_are_read(parser):
    row = parser.parse(["Tab. Dolo 650 1-0-1 ५ दिन"]).rows[0]
    assert row.fields["duration_days"].value == 5


def test_header_footer_and_advice_lines_never_become_medicines(parser):
    result = parser.parse(
        ["Greenview Clinic, 45 Lake Road, Pune", "Patient: Asha Verma Age: 58", "Rx", "Advice:", "Drink 2 litres of water", "Follow up after 7 days", "Dr. Meera Nair", "Reg. No. MMC 45120"]
    )
    assert result.rows == []


def test_two_medicines_on_one_text_line_without_boxes_are_flagged_not_paired(parser):
    result = parser.parse(["1. Tab. Dolo 650 2. Tab. Cetzine 10", "1-0-1 after food x 5 days 0-0-1 x 5 days"])
    assert len(result.rows) >= 2
    assert all(r.status == "needs_check" for r in result.rows)


def test_two_columns_are_separated_by_box_positions(parser):
    def run(text, x, y):
        return Line(text, (x, y, x + 400, y + 40), 0.95)

    lines = [
        run("Rx", 70, 150),
        run("1. Tab. Dolo 650", 70, 240), run("2. Tab. Cetzine 10", 800, 240),
        run("1-0-1 after food x 5 days", 110, 295), run("0-0-1 x 7 days", 840, 295),
    ]  # fmt: skip
    first, second = parser.parse(lines).rows
    assert values(first)["pattern"] == "1-0-1" and values(first)["food"] == "PC" and values(first)["duration_days"] == 5
    assert values(second)["pattern"] == "0-0-1" and values(second)["duration_days"] == 7


def test_an_instruction_that_repeats_a_field_does_not_join_the_row_above(parser):
    result = parser.parse(["1. Tab. Dolo 650 1-0-1 x 5 days", "BD after meals x 3 days"])
    assert result.rows[0].fields["food"].value is None
    assert result.rows[1].status == "needs_check" and "orphan_instruction" in result.rows[1].reasons


def test_a_missing_numbered_line_is_warned_about(parser):
    result = parser.parse(["2. Tab. Dolo 650 1-0-1 x 5 days", "3. Tab. Cetzine 10 0-0-1 x 5 days"])
    assert result.warnings and "[1]" in result.warnings[0]


def test_a_line_with_a_strength_but_no_readable_name_is_surfaced(parser):
    result = parser.parse(["Rx |. lbuprofen 400 mg (3 daue)"])
    assert result.rows and result.rows[0].status == "needs_check"


def test_low_confidence_flags_the_row(parser):
    row = parser.parse([Line("1. Paracetamol 500 mg", None, 0.55), Line("Take 1 tablet twice daily", None, 0.55)]).rows[0]
    assert row.status == "needs_check" and any(r.startswith("low_confidence") for r in row.reasons)


def test_the_response_has_the_shape_the_existing_flow_reads_and_flagged_fields_are_capped(parser):
    result = parser.parse([*SAMPLE[:10], "4. Tab. Zyxorplan 500 mg BD x 5 days", *SAMPLE[10:]])
    cards = cards_from_response(result.to_response())
    assert [c.fields["brand"].value for c in cards][:3] == ["Paracetamol", "Amoxicillin", "Cetirizine 10"]
    assert cards[3].fields["brand"].confidence <= 0.4  # below the flow's 0.8 doubt line: it will be asked
    assert cards[0].fields["strength"].confidence >= 0.8
