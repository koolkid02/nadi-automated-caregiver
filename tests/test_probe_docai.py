"""The Day-1 Document AI probe, driven end to end against a mock Document AI.

No live calls: httpx.MockTransport plays Sarvam, sleep is a no-op, the key is a
fake string, and every output goes to tmp_path.
"""

import json
from pathlib import Path

import httpx
import pytest
from PIL import Image

from app.providers.sarvam.docai import MEDICINE_SCHEMA_ARRAY, medicine_schema_flat
from scripts.probes import probe_docai

KEY = "test-key-123"

RESULTS = {
    "job_id": "job-1",
    "result": {
        "medicines": [
            {
                "brand": "Dolo 650",
                "strength": "650 mg",
                "form": "tablet",
                "dose_count": 1,
                "pattern": "1-0-1",
                "food": "PC",
                "duration_days": 5,
            }
        ]
    },
    "annotations": {
        "medicines": [{"brand": {"confidence": 0.93, "sources": [{"page_num": 1}]}}]
    },
}


async def _no_sleep(_seconds: float) -> None:
    return None


def _make_jpeg(path: Path) -> None:
    Image.new("RGB", (40, 30), "white").save(path, "JPEG")


@pytest.fixture
def dirs(tmp_path):
    samples = tmp_path / "samples"
    samples.mkdir()
    _make_jpeg(samples / "printed.jpg")
    return {
        "samples": samples,
        "fixtures": tmp_path / "fixtures",
        "probes": tmp_path / "planning" / "01-PROBES.md",
    }


@pytest.fixture
def with_key(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", KEY)


def _argv(dirs, *extra):
    return [
        "--samples", "printed",
        "--samples-dir", str(dirs["samples"]),
        "--fixtures-dir", str(dirs["fixtures"]),
        "--probes-file", str(dirs["probes"]),
        *extra,
    ]


class MockDocAI:
    """Plays the Document AI job API and records every request."""

    def __init__(self, *, polls_before_done=1, never_done=False, reject_non_zip=False, fail_submit_once=None):
        self.requests: list[httpx.Request] = []
        self.polls_before_done = polls_before_done
        self.never_done = never_done
        self.reject_non_zip = reject_non_zip
        self.fail_submit_once = fail_submit_once
        self._polls = 0
        self._submit_failed = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if request.method == "POST" and path == "/doc-ai/v1/job/extract":
            if self.fail_submit_once and not self._submit_failed:
                self._submit_failed = True
                return httpx.Response(
                    self.fail_submit_once, headers={"retry-after": "0"}, json={"error": {"message": "slow down"}}
                )
            if self.reject_non_zip and b'filename="printed.zip"' not in request.content:
                return httpx.Response(
                    400, json={"error": {"message": "unsupported file type", "code": "bad_file"}}
                )
            return httpx.Response(200, json={"job_id": "job-1", "status": "pending"})
        if request.method == "GET" and path.endswith("/status"):
            self._polls += 1
            if self.never_done or self._polls <= self.polls_before_done:
                return httpx.Response(200, json={"job_id": "job-1", "status": "running"})
            return httpx.Response(200, json={"job_id": "job-1", "status": "completed"})
        if request.method == "GET" and path.endswith("/results"):
            return httpx.Response(200, json=RESULTS)
        return httpx.Response(404, json={"error": {"message": "not found"}})

    @property
    def transport(self):
        return httpx.MockTransport(self.handler)


def _run(dirs, mock, *extra):
    return probe_docai.main(_argv(dirs, *extra), transport=mock.transport, sleep=_no_sleep)


def _fixture(dirs):
    return json.loads((dirs["fixtures"] / "printed.json").read_text(encoding="utf-8"))


def test_happy_path_writes_recorded_fixture_and_go_block(dirs, with_key):
    mock = MockDocAI()
    assert _run(dirs, mock) == 0

    fixture = _fixture(dirs)
    prov = fixture["provenance"]
    assert fixture["fixture_version"] == 1
    assert fixture["sample_id"] == "printed"
    assert prov["kind"] == "recorded"
    assert prov["provider"] == "sarvam-docai"
    assert prov["job_status"] == "completed"
    assert isinstance(prov["latency_ms"], int)
    assert prov["upload"] == "image" and prov["schema_variant"] == "array"
    assert len(prov["image_sha256"]) == 64
    assert fixture["response"]["result"]["medicines"][0]["brand"] == "Dolo 650"
    assert fixture["error"] is None

    probes = dirs["probes"].read_text(encoding="utf-8")
    assert probes.startswith("# Phase 1")
    assert "<!-- probe:docai:start -->" in probes and "<!-- probe:docai:end -->" in probes
    assert "GO" in probes and "FALLBACK" not in probes
    assert "yes (0.93-0.93)" in probes  # per-field confidence found in annotations


def test_one_429_on_submit_still_succeeds(dirs, with_key):
    mock = MockDocAI(fail_submit_once=429)
    assert _run(dirs, mock) == 0
    assert _fixture(dirs)["provenance"]["job_status"] == "completed"
    submits = [r for r in mock.requests if r.method == "POST"]
    assert len(submits) == 2


def test_400_on_image_upload_falls_back_to_zip(dirs, with_key):
    mock = MockDocAI(reject_non_zip=True)
    assert _run(dirs, mock) == 0
    prov = _fixture(dirs)["provenance"]
    assert prov["upload"] == "zip"
    assert prov["job_status"] == "completed"


def test_no_auto_fallback_keeps_the_error(dirs, with_key):
    mock = MockDocAI(reject_non_zip=True)
    _run(dirs, mock, "--no-auto-fallback")
    fixture = _fixture(dirs)
    assert fixture["response"] is None
    assert fixture["error"]["status"] == 400
    assert "FALLBACK" in dirs["probes"].read_text(encoding="utf-8")


def test_job_that_never_finishes_records_error_and_falls_back(dirs, with_key):
    mock = MockDocAI(never_done=True)
    assert _run(dirs, mock) == 0
    fixture = _fixture(dirs)
    assert fixture["provenance"]["job_status"] == "error"
    assert fixture["response"] is None
    assert "not finished" in fixture["error"]["message"]
    probes = dirs["probes"].read_text(encoding="utf-8")
    assert "FALLBACK" in probes and "GO" not in probes.replace("GO or", "")


def test_no_key_exits_2_and_writes_nothing(dirs, capsys):
    mock = MockDocAI()
    code = _run(dirs, mock)
    out = capsys.readouterr()
    assert code == 2
    assert "SARVAM_API_KEY is not set" in out.err
    assert "Sarvam key present: no" in out.out
    assert mock.requests == []
    # No live call happened, so no fixture and no PROBES file may exist (RX-03 prohibition).
    assert not dirs["fixtures"].exists()
    assert not dirs["probes"].exists()


def test_key_never_appears_in_output_fixtures_or_probes(dirs, with_key, capsys):
    mock = MockDocAI(reject_non_zip=True)
    _run(dirs, mock, "--no-auto-fallback")
    _run(dirs, MockDocAI())
    out = capsys.readouterr()
    assert KEY not in out.out and KEY not in out.err
    assert "Sarvam key present: yes" in out.out
    for f in dirs["fixtures"].glob("*.json"):
        assert KEY not in f.read_text(encoding="utf-8")
    assert KEY not in dirs["probes"].read_text(encoding="utf-8")


def test_submit_sends_schema_language_and_output_format(dirs, with_key):
    mock = MockDocAI()
    _run(dirs, mock)
    submit = next(r for r in mock.requests if r.method == "POST")
    body = submit.content
    assert submit.headers["api-subscription-key"] == KEY
    assert b'name="schema"' in body
    assert b'name="language"' in body and b"en-IN" in body
    assert b'name="output_format"' in body and b"json" in body
    assert b'name="file"' in body
    # The schema field is a JSON string, not a nested object.
    start = body.index(b'name="schema"')
    payload = body[start:].split(b"\r\n\r\n", 1)[1].split(b"\r\n--", 1)[0]
    assert json.loads(payload) == MEDICINE_SCHEMA_ARRAY


def test_missing_image_is_skipped_without_a_fixture(dirs, with_key, capsys):
    mock = MockDocAI()
    _run(dirs, mock, "--samples", "neat")  # later --samples wins in argparse
    out = capsys.readouterr().out
    assert "neat: not found" in out
    assert not (dirs["fixtures"] / "neat.json").exists()
    assert "FALLBACK" in dirs["probes"].read_text(encoding="utf-8")


def test_write_probe_block_replaces_only_its_block(tmp_path):
    path = tmp_path / "PROBES.md"
    probe_docai.write_probe_block(path, "docai", "first")
    path.write_text(path.read_text(encoding="utf-8") + "\nOTHER SECTION\n", encoding="utf-8")
    probe_docai.write_probe_block(path, "docai", "second")
    text = path.read_text(encoding="utf-8")
    assert "second" in text and "first" not in text
    assert "OTHER SECTION" in text
    assert text.count("probe:docai:start") == 1


def test_flat_schema_has_six_slots_of_seven_fields():
    flat = medicine_schema_flat()
    assert len(flat["properties"]) == 42
    assert "m1_brand" in flat["properties"] and "m6_duration_days" in flat["properties"]
