"""Engines report availability at runtime; tests skip cleanly when a binary, package or key is missing."""

import httpx
import pytest
from tests.ocr.conftest import CORPUS, need_engine  # noqa: F401

from app.rx.ocr import ENGINE_CLASSES, OcrUnavailable, available_engines, engine_statuses, get_engine
from app.rx.ocr.base import Line, group_rows, merge_rows
from app.rx.ocr.sarvam_parse import SarvamParseEngine, collect_text, lines_from_text


def test_every_engine_reports_availability_without_raising():
    statuses = engine_statuses()
    assert {s.name for s in statuses} == set(ENGINE_CLASSES)
    assert all(s.available or s.reason for s in statuses)
    assert [e.name for e in available_engines()] == [s.name for s in statuses if s.available]


def test_an_unknown_engine_name_is_refused():
    with pytest.raises(ValueError):
        get_engine("nope")


def test_group_rows_joins_runs_on_one_visual_row_left_to_right():
    runs = [Line("(5 days)", (900, 100, 1000, 140), 0.9), Line("1. Paracetamol", (50, 102, 400, 142), 0.95), Line("next", (50, 200, 200, 240), 1.0)]
    merged = merge_rows(runs)
    assert merged[0].text == "1. Paracetamol  (5 days)" and merged[0].conf == 0.9 and merged[1].text == "next"
    assert len(group_rows(runs)) == 2


def test_sarvam_parse_is_skipped_without_a_key():
    engine = SarvamParseEngine(api_key="")
    assert engine.available()[0] is False
    with pytest.raises(OcrUnavailable):
        engine.read(b"x")


def test_collect_text_and_lines_from_markdown():
    body = {"output": {"pages": [{"markdown": "# Rx\n| 1. Dolo 650 | 5 days |\n|---|---|\nTake 1 tablet"}]}}
    lines = [row.text for text in collect_text(body) for row in lines_from_text(text)]
    assert lines == ["Rx", "1. Dolo 650  5 days", "Take 1 tablet"]


def test_sarvam_parse_runs_the_job_against_a_fake_transport():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path.endswith("/job/parse"):
            return httpx.Response(200, json={"job_id": "j1", "status": "pending"})
        if path.endswith("/status"):
            return httpx.Response(200, json={"status": "completed"})
        if path.endswith("/results"):
            return httpx.Response(200, json={"markdown": "1. Tab. Dolo 650 1-0-1 x 5 days"})
        return httpx.Response(404)

    engine = SarvamParseEngine(api_key="test-key", transport=httpx.MockTransport(handler), poll_seconds=0)
    result = engine.read(b"\xff\xd8\xff fake jpeg")
    assert [line.text for line in result.lines] == ["1. Tab. Dolo 650 1-0-1 x 5 days"] and result.engine == "sarvam_parse"


def test_pdf_text_reads_the_text_layer_exactly(parser):
    engine = need_engine("pdf_text")
    result = engine.read((CORPUS / "pdf_text_01.pdf").read_bytes())
    assert result.engine == "pdf_text" and any("Paracetamol" in line.text for line in result.lines)
    rows = parser.parse(result.lines).rows
    assert [r.fields["brand"].value for r in rows] == ["Paracetamol", "Pantoprazole 40", "Cetirizine 10", "Metformin"]
    assert all(r.status == "ok" for r in rows)


def test_pdf_text_refuses_an_image():
    engine = need_engine("pdf_text")
    with pytest.raises(OcrUnavailable):
        engine.read((CORPUS / "print_01.png").read_bytes())


def test_tesseract_reads_a_printed_list(parser):
    engine = need_engine("tesseract")
    result = engine.read((CORPUS / "print_01.png").read_bytes())
    rows = parser.parse(result.lines).rows
    assert len(rows) == 4
    assert [r.fields["brand"].value for r in rows][:2] == ["Paracetamol", "Pantoprazole 40"]


def test_tesseract_renders_and_reads_a_scanned_pdf():
    engine = need_engine("tesseract")
    result = engine.read((CORPUS / "pdf_scan_01.pdf").read_bytes())
    assert any("Metformin" in line.text for line in result.lines)


def test_rapidocr_reads_a_printed_list(parser):
    engine = need_engine("rapidocr")
    rows = parser.parse(engine.read((CORPUS / "print_02.png").read_bytes()).lines).rows
    assert len(rows) >= 2
