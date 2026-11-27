import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.samples import (
    FIELDS,
    SAMPLES,
    UnknownSampleError,
    list_samples,
    load_fixture,
    normalize_fixture,
)

SYNTHETIC = Path(__file__).parent / "fixtures" / "docai_extract_synthetic.json"
HAND_WRITTEN = "Hand-written fixture (not recorded output)"
RECORDED = "Recorded Sarvam Document AI output"


@pytest.fixture
def data_dir(tmp_path):
    path = tmp_path / "data"
    (path / "samples" / "fixtures").mkdir(parents=True)
    return path


@pytest.fixture
def api(tmp_path, data_dir):
    # No `with`: the lifespan would load reference data from the empty tmp dir,
    # and these routes only need app.state.settings.
    settings = Settings(
        nadi_data_dir=data_dir,
        nadi_runtime_dir=tmp_path / "runtime",
        sarvam_api_key="",
        nadi_scheduler_enabled=False,
    )
    return TestClient(create_app(settings))


def _install(data_dir, sample_id="printed", mutate=None):
    fixture = json.loads(SYNTHETIC.read_text(encoding="utf-8"))
    fixture["sample_id"] = sample_id
    if mutate:
        mutate(fixture)
    (data_dir / "samples" / "fixtures" / f"{sample_id}.json").write_text(json.dumps(fixture), encoding="utf-8")
    return fixture


def test_list_returns_exactly_the_three_samples_in_order(api):
    body = api.get("/api/samples").json()
    assert [s["id"] for s in body["samples"]] == ["printed", "neat", "messy"]
    assert [s["label"] for s in body["samples"]] == ["Printed", "Neat handwriting", "Messy handwriting"]
    assert body["note"] == "Demo mode: sample prescriptions only"
    assert all(s["has_image"] is False and s["has_fixture"] is False for s in body["samples"])
    assert body["samples"][0]["image_url"] == "/api/samples/printed/image"


def test_list_reports_which_files_exist(data_dir):
    _install(data_dir, "neat")
    (data_dir / "samples" / "messy.jpg").write_bytes(b"\xff\xd8\xff")
    tiles = {t.id: t for t in list_samples(data_dir)}
    assert tiles["neat"].has_fixture and not tiles["neat"].has_image
    assert tiles["messy"].has_image and not tiles["messy"].has_fixture
    assert [t.id for t in list_samples(data_dir)] == [s[0] for s in SAMPLES]


def test_missing_fixture_says_not_available_and_shows_nothing_else(api):
    body = api.get("/api/samples/printed").json()
    assert body["status"] == "missing"
    assert body["message"] == "Recorded output not available yet — run the Document AI probe"
    assert body["medicines"] == []
    assert body["provenance"] is None


def test_synthetic_fixture_gives_three_cards_in_prescription_order(api, data_dir):
    _install(data_dir)
    body = api.get("/api/samples/printed").json()
    assert body["status"] == "ok"
    assert [m["title"] for m in body["medicines"]] == ["Dolo 650", "Pan 40", "Combiflam"]
    assert [m["position"] for m in body["medicines"]] == [1, 2, 3]
    assert list(body["medicines"][0]["fields"]) == list(FIELDS)


def test_cards_carry_confidence_levels_and_not_read(api, data_dir):
    _install(data_dir)
    medicines = api.get("/api/samples/printed").json()["medicines"]
    dolo, pan, combiflam = medicines
    assert dolo["fields"]["brand"]["level"] == "high"
    assert dolo["fields"]["brand"]["confidence"] == 0.93
    assert pan["fields"]["brand"]["level"] == "medium"
    assert combiflam["fields"]["brand"]["level"] == "low"
    assert combiflam["fields"]["strength"]["display"] == "not read"
    assert combiflam["fields"]["strength"]["value"] is None
    assert dolo["summary"] == "1-0-1 · PC · 5 days"
    assert combiflam["summary"] == "SOS · PC"


def test_provenance_is_hand_written_for_the_synthetic_fixture(api, data_dir):
    _install(data_dir)
    prov = api.get("/api/samples/printed").json()["provenance"]
    assert prov["label"] == HAND_WRITTEN
    assert prov["line"] == HAND_WRITTEN
    assert prov["kind"] == "hand_written"


def test_provenance_is_recorded_only_when_kind_is_recorded(data_dir):
    def to_recorded(fixture):
        fixture["provenance"]["kind"] = "recorded"
        fixture["provenance"]["provider"] = "sarvam-docai"

    fixture = _install(data_dir, mutate=to_recorded)
    prov = normalize_fixture(fixture).provenance
    assert prov.label == RECORDED
    assert prov.line == f"{RECORDED} · 27 Nov 2026 · 8.4 s"


@pytest.mark.parametrize("kind", ["hand_written", "synthetic", "unknown", ""])
def test_any_other_kind_keeps_the_hand_written_label(data_dir, kind):
    def set_kind(fixture):
        fixture["provenance"]["kind"] = kind
        fixture["provenance"]["provider"] = "sarvam-docai"

    prov = normalize_fixture(_install(data_dir, mutate=set_kind)).provenance
    assert prov.line == HAND_WRITTEN


def test_unknown_sample_id_is_a_404(api):
    res = api.get("/api/samples/other")
    assert res.status_code == 404
    assert res.json() == {"detail": "unknown sample"}
    assert api.get("/api/samples/other/image").status_code == 404


def test_traversal_style_ids_never_reach_the_filesystem(api, data_dir):
    (data_dir / "secret.jpg").write_bytes(b"nope")
    for sample_id in ("..%2Fsecret", "printed.json", "%2e%2e", "Printed"):
        assert api.get(f"/api/samples/{sample_id}/image").status_code == 404
        assert api.get(f"/api/samples/{sample_id}").status_code == 404
    with pytest.raises(UnknownSampleError):
        load_fixture(data_dir, "../secret")


def test_image_is_404_without_a_jpg_and_served_with_one(api, data_dir):
    assert api.get("/api/samples/printed/image").status_code == 404
    (data_dir / "samples" / "printed.jpg").write_bytes(b"\xff\xd8\xff\xe0jpegbytes")
    res = api.get("/api/samples/printed/image")
    assert res.status_code == 200
    assert res.headers["content-type"] == "image/jpeg"
    assert res.content == b"\xff\xd8\xff\xe0jpegbytes"


def test_unreadable_fixture_file_is_an_error_view_not_a_crash(api, data_dir):
    (data_dir / "samples" / "fixtures" / "printed.json").write_text("{not json", encoding="utf-8")
    body = api.get("/api/samples/printed").json()
    assert body["status"] == "error"
    assert body["medicines"] == []
