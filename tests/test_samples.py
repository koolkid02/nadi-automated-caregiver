import asyncio
import copy
import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.samples import (
    FIELDS,
    SAMPLES,
    UnknownSampleError,
    cards_from_response,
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


# -- Task 2: every recorded shape, and the demo Vision provider ---------------

DEMO_MESSAGE = "Demo mode: pick one of the sample prescriptions, or add an API key to read your own."


def _confidences(view):
    return [{name: f.confidence for name, f in card.fields.items()} for card in view.medicines]


def _array_fixture_with_annotations(annotations):
    fixture = json.loads(SYNTHETIC.read_text(encoding="utf-8"))
    fixture["response"]["annotations"] = annotations
    return fixture


def _dotted(prefix_fmt):
    nested = json.loads(SYNTHETIC.read_text(encoding="utf-8"))["response"]["annotations"]["medicines"]
    return {
        prefix_fmt.format(i=i, name=name): spec
        for i, medicine in enumerate(nested)
        for name, spec in medicine.items()
    }


@pytest.mark.parametrize("fmt", ["medicines[{i}].{name}", "medicines.{i}.{name}"])
def test_dotted_annotation_keys_give_the_same_confidences_as_nested(fmt):
    nested = normalize_fixture(json.loads(SYNTHETIC.read_text(encoding="utf-8")))
    dotted = normalize_fixture(_array_fixture_with_annotations(_dotted(fmt)))
    assert _confidences(dotted) == _confidences(nested)
    assert dotted.medicines[0].fields["brand"].level == "high"


def _flat_fixture(annotations):
    result = {}
    slots = [
        ("Dolo 650", "650", "tablet", 1, "1-0-1", "PC", 5),
        ("Pan 40", "40 mg", "tablet", 1, "1-0-0", "AC", 14),
        (None, None, None, None, None, None, None),
        ("Combiflam", None, "tablet", 1, "SOS", "PC", None),
    ]
    for number, values in enumerate(slots, start=1):
        for name, value in zip(FIELDS, values):
            result[f"m{number}_{name}"] = value
    return {
        "fixture_version": 1,
        "sample_id": "neat",
        "provenance": {"kind": "recorded", "provider": "sarvam-docai", "schema_variant": "flat"},
        "response": {"result": result, "annotations": annotations},
        "error": None,
    }


def test_flat_schema_gives_one_card_per_non_empty_slot_in_slot_order():
    annotations = {
        "m1_brand": {"confidence": 0.9, "sources": []},
        "m2_brand": 0.55,  # a bare number is accepted too
        "m4_brand": {"confidence": 0.2},
        "m4_strength": {"confidence": 0},
    }
    view = normalize_fixture(_flat_fixture(annotations))
    assert [c.title for c in view.medicines] == ["Dolo 650", "Pan 40", "Combiflam"]
    assert [c.position for c in view.medicines] == [1, 2, 3]
    assert view.medicines[0].fields["brand"].level == "high"
    assert view.medicines[1].fields["brand"].confidence == 0.55
    assert view.medicines[2].fields["brand"].level == "low"
    assert view.medicines[2].fields["strength"].display == "not read"
    assert view.medicines[0].fields["pattern"].level == "none"  # no annotation for it: not invented


def test_flat_schema_is_detected_from_m1_keys_when_variant_is_not_recorded():
    fixture = _flat_fixture({})
    del fixture["provenance"]["schema_variant"]
    assert len(normalize_fixture(fixture).medicines) == 3


def test_recorded_error_becomes_an_error_view_with_no_cards():
    fixture = _array_fixture_with_annotations({})
    fixture["response"] = None
    fixture["error"] = {"status": 400, "message": "Unsupported file"}
    view = normalize_fixture(fixture)
    assert view.status == "error"
    assert view.message == "Recorded result: extraction failed (HTTP 400: Unsupported file)"
    assert view.medicines == []


def test_recorded_error_without_http_status_still_reads_honestly():
    fixture = _array_fixture_with_annotations({})
    fixture["response"] = None
    fixture["error"] = {"status": None, "message": "Document AI job job-1 not finished after 90s"}
    view = normalize_fixture(fixture)
    assert view.status == "error"
    assert "Document AI job job-1 not finished after 90s" in view.message
    assert "HTTP None" not in view.message


def test_error_view_is_served_by_the_api(api, data_dir):
    def make_error(fixture):
        fixture["response"] = None
        fixture["error"] = {"status": 400, "message": "Unsupported file"}

    _install(data_dir, mutate=make_error)
    body = api.get("/api/samples/printed").json()
    assert body["status"] == "error"
    assert body["message"] == "Recorded result: extraction failed (HTTP 400: Unsupported file)"
    assert body["medicines"] == []


def test_no_annotations_means_every_level_is_none_and_nothing_is_invented():
    fixture = json.loads(SYNTHETIC.read_text(encoding="utf-8"))
    del fixture["response"]["annotations"]
    view = normalize_fixture(fixture)
    assert len(view.medicines) == 3
    for card in view.medicines:
        for field in card.fields.values():
            assert field.level == "none"
            assert field.confidence is None


@pytest.mark.parametrize("bad", [1.7, -0.2, True, "0.9", None, {"confidence": "high"}])
def test_a_confidence_that_is_not_a_zero_to_one_number_is_not_given(bad):
    fixture = json.loads(SYNTHETIC.read_text(encoding="utf-8"))
    fixture["response"]["annotations"]["medicines"][0]["brand"] = bad
    assert normalize_fixture(fixture).medicines[0].fields["brand"].level == "none"


def test_fixture_values_are_never_corrected():
    fixture = json.loads(SYNTHETIC.read_text(encoding="utf-8"))
    fixture["response"]["result"]["medicines"][0]["brand"] = "Dolo 65O"  # an OCR slip stays as recorded
    view = normalize_fixture(fixture)
    assert view.medicines[0].fields["brand"].value == "Dolo 65O"
    assert view.medicines[0].fields["brand"].display == "Dolo 65O"


def test_medicine_order_is_the_arrays_order_not_sorted():
    fixture = json.loads(SYNTHETIC.read_text(encoding="utf-8"))
    fixture["response"]["result"]["medicines"].reverse()
    fixture["response"]["annotations"]["medicines"].reverse()
    assert [c.title for c in normalize_fixture(fixture).medicines] == ["Combiflam", "Pan 40", "Dolo 650"]


# RecordedVisionProvider: canned output for the three samples only (T-01-22).


def _demo():
    # Imported on use so the viewer tests above still run if the provider module is broken.
    from app.providers import demo_vision

    return demo_vision


def _provider_for(data_dir, with_hash=None):
    def add_hash(fixture):
        if with_hash:
            fixture["provenance"]["image_sha256"] = hashlib.sha256(with_hash).hexdigest()

    fixture = _install(data_dir, "printed", mutate=add_hash)
    return _demo().RecordedVisionProvider(data_dir), fixture


def test_provider_returns_the_recorded_response_for_a_sample_id(data_dir):
    provider, fixture = _provider_for(data_dir)
    assert provider.name == "recorded"
    assert asyncio.run(provider.extract(sample_id="printed")) == fixture["response"]


def test_provider_refuses_an_unknown_sample_id(data_dir):
    provider, _ = _provider_for(data_dir)
    with pytest.raises(_demo().NotASampleError) as err:
        asyncio.run(provider.extract(sample_id="other"))
    assert str(err.value) == DEMO_MESSAGE


def test_provider_refuses_a_sample_that_has_no_fixture_yet(data_dir):
    provider, _ = _provider_for(data_dir)
    with pytest.raises(_demo().NotASampleError):
        asyncio.run(provider.extract(sample_id="neat"))


def test_provider_matches_exact_image_bytes_by_sha256(data_dir):
    photo = b"\xff\xd8 the printed sample photo"
    provider, fixture = _provider_for(data_dir, with_hash=photo)
    assert asyncio.run(provider.extract(image_bytes=photo)) == fixture["response"]


def test_provider_refuses_any_other_bytes(data_dir):
    photo = b"\xff\xd8 the printed sample photo"
    provider, _ = _provider_for(data_dir, with_hash=photo)
    for other in (photo + b"x", b"", b"someone's own prescription"):
        with pytest.raises(_demo().NotASampleError) as err:
            asyncio.run(provider.extract(image_bytes=other))
        assert str(err.value) == DEMO_MESSAGE


def test_provider_refuses_when_nothing_is_given_or_no_hash_is_recorded(data_dir):
    provider, _ = _provider_for(data_dir)  # synthetic fixture carries no image_sha256
    with pytest.raises(_demo().NotASampleError):
        asyncio.run(provider.extract())
    with pytest.raises(_demo().NotASampleError):
        asyncio.run(provider.extract(image_bytes=b"anything"))


def test_provider_never_returns_a_recorded_error_as_output(data_dir):
    def make_error(fixture):
        fixture["response"] = None
        fixture["error"] = {"status": 400, "message": "Unsupported file"}

    _install(data_dir, "printed", mutate=make_error)
    with pytest.raises(_demo().NotASampleError):
        asyncio.run(_demo().RecordedVisionProvider(data_dir).extract(sample_id="printed"))


def test_viewer_js_has_zoom_overlay_that_closes_on_tap_or_escape(client):
    js = client.get("/static/js/samples.js").text
    assert "overlay" in js
    assert "Escape" in js
    assert "innerHTML" not in js


# ---- the vision detail claims only what is on disk (review WR-04) ----------------


def _vision_detail(api):
    return api.get("/api/capabilities").json()["capabilities"]["vision"]["detail"]


def test_vision_detail_claims_no_recorded_output_when_none_is_on_disk(api, data_dir):
    detail = _vision_detail(api)
    assert detail == "Sample prescriptions: recorded output not yet available"
    assert "Recorded output for" not in detail


def _as_recorded(fixture):
    fixture["provenance"]["kind"] = "recorded"
    fixture["provenance"]["provider"] = "sarvam-docai"


def test_vision_detail_counts_recorded_fixtures_on_disk(api, data_dir):
    _install(data_dir, "printed", mutate=_as_recorded)
    assert _vision_detail(api) == "Recorded output for 1 of 3 sample prescriptions"
    _install(data_dir, "neat", mutate=_as_recorded)
    _install(data_dir, "messy", mutate=_as_recorded)
    assert _vision_detail(api) == "Recorded output for 3 of 3 sample prescriptions"


def test_hand_written_fixtures_are_never_counted_as_recorded_output(api, data_dir):
    _install(data_dir, "printed")  # the synthetic fixture is kind hand_written
    detail = _vision_detail(api)
    assert detail == "Hand-written fixtures for 1 of 3 sample prescriptions (not recorded output)"
    assert "Recorded output for" not in detail
    _install(data_dir, "neat")
    _install(data_dir, "messy")
    detail = _vision_detail(api)
    assert detail == "Hand-written fixtures for 3 of 3 sample prescriptions (not recorded output)"
    assert "Recorded output for" not in detail


def test_mixed_recorded_and_hand_written_fixtures_are_each_counted_honestly(api, data_dir):
    _install(data_dir, "printed", mutate=_as_recorded)
    _install(data_dir, "neat")
    _install(data_dir, "messy")
    assert _vision_detail(api) == (
        "Recorded output for 1 of 3 sample prescriptions; hand-written fixtures for 2 (not recorded output)"
    )


def test_counts_only_look_at_the_kind_not_the_provider(data_dir):
    from app.samples import hand_written_count, recorded_count

    def odd(fixture):
        fixture["provenance"]["kind"] = "synthetic"
        fixture["provenance"]["provider"] = "sarvam-docai"

    _install(data_dir, "printed", mutate=odd)
    assert recorded_count(data_dir) == 0
    assert hand_written_count(data_dir) == 1


def test_a_recorded_error_or_unreadable_fixture_is_not_counted(api, data_dir):
    _install(data_dir, "printed", mutate=lambda f: f.update(error={"status": 500, "message": "boom"}))
    (data_dir / "samples" / "fixtures" / "neat.json").write_text("not json", encoding="utf-8")
    assert _vision_detail(api) == "Sample prescriptions: recorded output not yet available"


# -- the committed hand-written fixtures, through the real data dir (D-16) ---------


@pytest.fixture
def real_api(tmp_path):
    settings = Settings(
        nadi_data_dir=Path("data"),
        nadi_runtime_dir=tmp_path / "runtime",
        sarvam_api_key="",
        nadi_scheduler_enabled=False,
    )
    return TestClient(create_app(settings))


def test_real_printed_sample_has_three_labelled_hand_written_cards(real_api):
    body = real_api.get("/api/samples/printed").json()
    assert body["status"] == "ok"
    assert [m["title"] for m in body["medicines"]] == ["Dolo 650", "Pan 40", "Combiflam"]
    assert body["provenance"]["label"] == HAND_WRITTEN
    assert body["provenance"]["kind"] == "hand_written"
    dolo = body["medicines"][0]["fields"]
    assert dolo["strength"]["level"] == "medium" and dolo["strength"]["confidence"] == 0.55


def test_real_samples_carry_the_deliberate_doubt_from_the_sample_scripts(real_api):
    neat = real_api.get("/api/samples/neat").json()["medicines"]
    assert [m["title"] for m in neat] == ["Glucomet 500", "Telma 40", "Atorva 10"]
    assert neat[0]["fields"]["brand"]["level"] == "medium"  # the Glucomet misread
    assert neat[1]["fields"]["food"]["value"] is None  # food-independent: nothing written
    assert neat[2]["fields"]["duration_days"]["value"] is None  # missing Atorva duration
    messy = real_api.get("/api/samples/messy").json()["medicines"]
    assert [m["title"] for m in messy] == ["Augmentin 625 Duo", "Pan-D 40", "Shelcal 500"]
    assert messy[0]["fields"]["pattern"]["level"] == "low"
    assert messy[1]["fields"]["food"]["level"] == "medium"
    assert all(f["level"] == "high" for f in messy[2]["fields"].values())
    printed = real_api.get("/api/samples/printed").json()["medicines"]
    assert printed[2]["fields"]["pattern"]["value"] == "SOS"
    assert printed[2]["fields"]["duration_days"]["value"] is None


@pytest.mark.parametrize("sample_id", ["printed", "neat", "messy"])
def test_every_real_field_has_a_confidence_level(real_api, sample_id):
    for card in real_api.get(f"/api/samples/{sample_id}").json()["medicines"]:
        assert list(card["fields"]) == list(FIELDS)
        assert all(f["confidence"] is not None and f["level"] != "none" for f in card["fields"].values())


def test_real_capabilities_never_call_the_hand_written_fixtures_recorded(real_api):
    detail = real_api.get("/api/capabilities").json()["capabilities"]["vision"]["detail"]
    assert detail == "Hand-written fixtures for 3 of 3 sample prescriptions (not recorded output)"
    assert "Recorded output for" not in detail


def test_recorded_provider_still_answers_only_for_the_sample_ids(data_dir):
    import shutil

    shutil.copytree(Path("data") / "samples" / "fixtures", data_dir / "samples" / "fixtures", dirs_exist_ok=True)
    provider = _demo().RecordedVisionProvider(data_dir)
    assert asyncio.run(provider.extract(sample_id="printed"))["result"]["medicines"][0]["brand"] == "Dolo 650"
    with pytest.raises(_demo().NotASampleError):
        asyncio.run(provider.extract(sample_id="other"))
    # no image_sha256 in a hand-written fixture, so no photo can ever match
    with pytest.raises(_demo().NotASampleError):
        asyncio.run(provider.extract(image_bytes=b"someone's own prescription"))


# -- cards_from_response: the one normaliser (D-12) ---------------------------------


def test_cards_from_response_equals_the_fixture_view_for_the_synthetic_fixture():
    synthetic = json.loads(SYNTHETIC.read_text(encoding="utf-8"))
    assert cards_from_response(synthetic["response"]) == normalize_fixture(synthetic).medicines
    assert len(cards_from_response(synthetic["response"])) == 3


def test_cards_from_response_reads_a_flat_response_without_a_schema_variant():
    fixture = _flat_fixture({"m1_brand": {"confidence": 0.9}})
    cards = cards_from_response(fixture["response"])
    assert [c.title for c in cards] == ["Dolo 650", "Pan 40", "Combiflam"]
    assert cards[0].fields["brand"].level == "high"
    assert cards == cards_from_response(fixture["response"], schema_variant="flat")


def test_cards_from_response_reads_dotted_annotations():
    response = _array_fixture_with_annotations(_dotted("medicines[{i}].{name}"))["response"]
    assert cards_from_response(response)[0].fields["brand"].confidence == 0.93


@pytest.mark.parametrize("unreadable", [None, [], ["Dolo 650"], "Dolo 650", 7, {}, {"result": "x"}, {"result": {"medicines": "x"}}])
def test_cards_from_response_gives_an_empty_list_for_any_shape_it_cannot_read(unreadable):
    assert cards_from_response(unreadable) == []


def test_cards_from_response_skips_non_object_medicines_and_invents_nothing():
    cards = cards_from_response({"result": {"medicines": ["junk", {"brand": "Dolo 650"}]}})
    assert [c.title for c in cards] == ["Dolo 650"]
    assert all(f.confidence is None and f.level == "none" for f in cards[0].fields.values())
    assert cards[0].fields["strength"].display == "not read"
