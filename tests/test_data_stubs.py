"""The Phase 1 data stubs cover exactly the medicines in the sample prescriptions."""

import csv
import json
import re
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"

DRUG_COLUMNS = [
    "brand", "generic_ingredients", "strength", "form",
    "patient_purpose", "sensitivity", "source", "verified_by",
]
SOUND_ALIKE_COLUMNS = ["brand_a", "brand_b", "kind", "note", "source"]

SAMPLE_PATTERNS = ["1-0-1", "1-0-0", "0-0-1", "1-1-1", "BD", "OD", "HS", "SOS"]
SAMPLE_FOOD = ["AC", "PC"]


def _csv(name):
    with (DATA / name).open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        return reader.fieldnames, list(reader)


def _script_brands():
    text = (DATA / "samples" / "SAMPLE_SCRIPTS.md").read_text(encoding="utf-8")
    return re.findall(r"^\d\. (?:Tab|Cap)\. (.+?) - ", text, flags=re.MULTILINE)


def test_drugs_csv_has_the_right_columns_and_at_least_the_phase_one_rows():
    fields, rows = _csv("drugs.csv")
    assert fields == DRUG_COLUMNS
    assert 45 <= len(rows) <= 300
    for row in rows:
        assert row["brand"] and row["generic_ingredients"] and row["source"]
        assert row["sensitivity"] in {"none", "sensitive"}
        assert row["verified_by"] == ""  # no clinician has reviewed these


def test_every_sample_brand_appears_exactly_once_in_drugs_csv():
    brands = _script_brands()
    assert len(brands) == 9
    _, rows = _csv("drugs.csv")
    names = [r["brand"] for r in rows]
    for brand in brands:
        assert names.count(brand) == 1, brand
    assert "Glucobay 50" in names  # sound-alike partner of Glycomet 500


def test_fdc_rows_list_both_ingredients():
    _, rows = _csv("drugs.csv")
    by = {r["brand"]: r for r in rows}
    assert "ibuprofen" in by["Combiflam"]["generic_ingredients"]
    assert " + " in by["Combiflam"]["generic_ingredients"]
    assert "paracetamol" in by["Combiflam"]["generic_ingredients"]
    assert "paracetamol" in by["Dolo 650"]["generic_ingredients"]


def test_sound_alike_pairs_exist_in_drugs_csv():
    fields, pairs = _csv("sound_alike.csv")
    assert fields == SOUND_ALIKE_COLUMNS
    names = {r["brand"] for r in _csv("drugs.csv")[1]}
    assert len(pairs) >= 2
    for pair in pairs:
        assert pair["brand_a"] in names and pair["brand_b"] in names
    assert {("Glycomet 500", "Glucobay 50"), ("Pan 40", "Pan-D")} <= {
        (p["brand_a"], p["brand_b"]) for p in pairs
    }


def test_shorthand_covers_every_sample_token():
    data = json.loads((DATA / "shorthand.json").read_text(encoding="utf-8"))
    assert "_meta" in data
    for token in SAMPLE_PATTERNS:
        assert token in data["patterns"], token
        assert data["patterns"][token]["meaning_en"]
        assert isinstance(data["patterns"][token]["aliases"], list)
    for token in SAMPLE_FOOD:
        assert token in data["food"], token
    assert data["forms"]["Tab."] == "tablet" and data["forms"]["Cap."] == "capsule"


def test_printable_sheet_matches_sample_one():
    html = (DATA / "samples" / "printable_printed.html").read_text(encoding="utf-8")
    for needle in ("Sunrise Family Clinic", "Dolo 650", "Pan 40", "Combiflam", "Fictional sample for the Nadi demo"):
        assert needle in html


def test_drugs_csv_never_claims_clinical_review():
    _, rows = _csv("drugs.csv")
    for row in rows:
        assert "not clinically reviewed" in row["source"], row["brand"]
        assert row["verified_by"] == ""


def test_no_data_or_page_file_claims_clinical_review():
    paths = [p for p in DATA.rglob("*") if p.is_file() and p.suffix in {".json", ".csv", ".md", ".html"}]
    paths += [p for p in (DATA.parent / "app" / "web").rglob("*") if p.is_file() and p.suffix in {".html", ".js", ".css"}]
    assert paths
    for path in paths:
        text = path.read_text(encoding="utf-8").casefold()
        stripped = text.replace("not clinically reviewed", "")
        assert "clinically reviewed" not in stripped, path


def test_family_pairs_exist_in_sound_alike_csv():
    _, pairs = _csv("sound_alike.csv")
    assert len(pairs) >= 7
    got = {frozenset((p["brand_a"], p["brand_b"])) for p in pairs}
    for a, b in [
        ("Zerodol", "Zerodol P"),
        ("Zerodol P", "Zerodol SP"),
        ("Telma 40", "Telma H"),
        ("Ecosprin 75", "Ecosprin AV 75"),
    ]:
        assert frozenset((a, b)) in got, (a, b)


def test_one_row_per_strength_for_the_dolo_family():
    _, rows = _csv("drugs.csv")
    names = {r["brand"] for r in rows}
    assert {"Dolo 500", "Dolo 650"} <= names


def test_paracetamol_has_one_canonical_name():
    text = (DATA / "drugs.csv").read_text(encoding="utf-8").casefold()
    assert "acetaminophen" not in text
