"""Photo upload and the background reading, through the API (plan 02-11: RX-01, RX-02, D-10, T-02-27, T-02-28).

Document AI is played by httpx.MockTransport (or a fake provider): no network, no key. The vision provider is
swapped into the running app, so the app itself stays in demo mode and no live TTS is ever reached.
"""

import asyncio
import dataclasses
import io
import json
import time
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.db.connection import connect
from app.main import create_app
from app.providers.base import ProviderUnavailable
from app.providers.sarvam.adapters import SarvamVisionProvider
from app.rx import store, vision_job
from app.rx.photo import MAX_PHOTO_BYTES, UNUSABLE_MESSAGE
from app.rx.vision_job import run_extraction

from tests.test_photo_prep import GPS_IFD, encode, gif_bytes, jpeg_with_exif, png_header_only

RESULTS = {
    "result": {
        "medicines": [
            {"brand": "Dolo 650", "strength": "650", "form": "tablet", "dose_count": 1, "pattern": "1-0-1", "food": "PC", "duration_days": 5},
            {"brand": "Pan 40", "strength": "40 mg", "form": "tablet", "dose_count": 1, "pattern": "1-0-0", "food": "AC", "duration_days": 14},
        ]
    },
    "annotations": {
        "medicines": [
            {name: {"confidence": 0.9} for name in ("brand", "strength", "form", "dose_count", "pattern", "food", "duration_days")},
            {name: {"confidence": 0.8} for name in ("brand", "strength", "form", "dose_count", "pattern", "food", "duration_days")},
        ]
    },
}


class DocAI:
    """Plays the Document AI job API: submit, one 'completed' status, results. Records every request."""

    def __init__(self, results=RESULTS):
        self.results = results
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if request.method == "POST" and path == "/doc-ai/v1/job/extract":
            return httpx.Response(200, json={"job_id": "job-1", "status": "pending"})
        if path.endswith("/status"):
            return httpx.Response(200, json={"job_id": "job-1", "status": "completed"})
        if path.endswith("/results"):
            return httpx.Response(200, json=self.results)
        return httpx.Response(404, json={"error": {"message": "not found"}})


class FakeVision:
    """A live provider that records what it was given and then answers, fails or sleeps."""

    name = "fake-live"
    live = True

    def __init__(self, *, response=RESULTS, error=None, delay=0.0):
        self.response, self.error, self.delay = response, error, delay
        self.calls: list[bytes] = []

    async def extract(self, *, sample_id=None, image_bytes=None):
        self.calls.append(image_bytes)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return self.response


def swap_vision(client, provider):
    client.app.state.providers = dataclasses.replace(client.app.state.providers, vision=provider)
    return provider


def upload(client, data, name="rx.jpg", type_="image/jpeg"):
    return client.post("/api/rx/upload", files={"photo": (name, data, type_)})


def wait_until_settled(client, rx_id, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get(f"/api/rx/{rx_id}/extraction").json()
        if body["state"] != "running":
            return body
        time.sleep(0.05)
    raise AssertionError("the extraction never settled")


def uploads_dir(env):
    return env.nadi_runtime_dir / "uploads"


def stored_photos(env):
    folder = uploads_dir(env)
    return sorted(folder.glob("*")) if folder.is_dir() else []


def row_of(env, rx_id):
    conn = connect(env.db_path)
    try:
        return dict(conn.execute("SELECT * FROM prescriptions WHERE id = ?", (rx_id,)).fetchone())
    finally:
        conn.close()


@pytest.fixture
def live_env(rx_env):
    return rx_env.model_copy(update={"sarvam_api_key": "sk-test"})


@pytest.fixture
def docai_client(rx_open, live_env):
    """A client whose vision provider is the real SarvamVisionProvider over a mocked Document AI."""
    client = rx_open()
    mock = DocAI()
    swap_vision(client, SarvamVisionProvider(live_env, transport=httpx.MockTransport(mock.handler)))
    client.docai = mock
    return client


# -- the tracer: photo in, confirmation flow out --------------------------------------------------


def test_upload_to_confirmation_with_document_ai(docai_client, rx_env):
    client = docai_client
    res = upload(client, jpeg_with_exif())
    assert res.status_code == 202, res.text
    body = res.json()
    rx_id = body["prescription_id"]
    assert body["status"] == "extracting"
    assert [s["phrase_id"] for s in body["say"]] == ["reading_photo"]
    assert body["say"][0]["text"] == "I'm reading the prescription, this takes about a minute."
    assert "audio_url" in body["say"][0]

    settled = wait_until_settled(client, rx_id)
    assert settled["state"] == "done" and settled["status"] == "confirming" and settled["error"] is None

    turn = client.get(f"/api/rx/{rx_id}")
    assert turn.status_code == 200, turn.text
    turn = turn.json()
    assert turn["status"] == "confirming" and turn["awaiting"] is not None
    assert [m["title"] for m in turn["view"]["medicines"]] == ["Dolo 650", "Pan 40"]
    assert turn["view"]["provenance_line"] == "Read by Sarvam Document AI from your photo"
    assert turn["view"]["photo_url"] == f"/api/rx/{rx_id}/photo"
    assert client.get(turn["view"]["photo_url"]).headers["content-type"] == "image/jpeg"
    row = row_of(rx_env, rx_id)
    assert row["source"] == "upload" and row["provenance_kind"] == "live" and row["status"] == "confirming"

    # Document AI got the cleaned photo: one submit, a status poll, the results (no other call).
    assert [(r.method, r.url.path) for r in client.docai.requests] == [
        ("POST", "/doc-ai/v1/job/extract"),
        ("GET", "/doc-ai/v1/job/job-1/status"),
        ("GET", "/doc-ai/v1/job/job-1/results"),
    ]

    # The same flow as a sample from here on: the page finds it again after a reload.
    active = client.get("/api/rx/active")
    assert active.status_code == 200 and active.json()["prescription_id"] == rx_id


def test_every_field_keeps_its_confidence(docai_client):
    client = docai_client
    rx_id = upload(client, jpeg_with_exif()).json()["prescription_id"]
    wait_until_settled(client, rx_id)
    first = client.get(f"/api/rx/{rx_id}").json()["view"]["medicines"][0]
    assert first["fields"]["brand"]["value"] == "Dolo 650"
    assert first["fields"]["brand"]["confidence"] == 0.9


def test_the_stored_photo_has_no_exif_and_is_at_most_2000_px(docai_client, rx_env):
    source = jpeg_with_exif()
    assert dict(Image.open(io.BytesIO(source)).getexif().get_ifd(GPS_IFD))
    rx_id = upload(docai_client, source).json()["prescription_id"]
    wait_until_settled(docai_client, rx_id)
    path = store.photo_path(rx_env, rx_id)
    stored = path.read_bytes()
    image = Image.open(io.BytesIO(stored))
    assert image.format == "JPEG" and max(image.size) <= 2000 and image.size == (1333, 2000)
    assert len(image.getexif()) == 0 and b"Exif" not in stored
    assert stored != source  # the original bytes are never what is stored
    assert stored == docai_client.get(f"/api/rx/{rx_id}/photo").content


def test_what_document_ai_receives_is_the_cleaned_photo(rx_open, live_env, rx_env):
    client = rx_open()
    fake = swap_vision(client, FakeVision())
    rx_id = upload(client, jpeg_with_exif()).json()["prescription_id"]
    wait_until_settled(client, rx_id)
    assert len(fake.calls) == 1
    assert fake.calls[0] == store.photo_path(rx_env, rx_id).read_bytes()
    assert len(Image.open(io.BytesIO(fake.calls[0])).getexif()) == 0


def test_a_failed_read_ends_failed_with_the_vision_failed_line(rx_open):
    client = rx_open()
    swap_vision(client, FakeVision(error=ProviderUnavailable("no")))
    rx_id = upload(client, jpeg_with_exif()).json()["prescription_id"]
    settled = wait_until_settled(client, rx_id)
    assert settled["state"] == "failed" and settled["error"] == "unreadable"  # D-18: after the one retry
    assert [s["phrase_id"] for s in settled["say"]] == ["vision_failed"]
    assert [o["id"] for o in settled["options"]] == ["retake", "type"]
    assert [o["label"] for o in settled["options"]] == ["Retake photo", "Type the medicines"]
    # The page can still show something sensible for it.
    view = client.get(f"/api/rx/{rx_id}").json()
    assert view["status"] == "failed" and view["awaiting"] is None


@pytest.mark.parametrize(
    "response",
    [{}, {"result": {"medicines": []}}, {"result": {"medicines": [{"brand": None}, {"brand": "  "}]}}, "not json"],
    ids=["empty", "no-medicines", "no-brand", "garbage"],
)
def test_nothing_readable_ends_failed_unreadable(rx_open, response):
    client = rx_open()
    swap_vision(client, FakeVision(response=response))
    rx_id = upload(client, jpeg_with_exif()).json()["prescription_id"]
    settled = wait_until_settled(client, rx_id)
    assert settled["state"] == "failed" and settled["error"] == "unreadable"


def test_a_brandless_row_is_dropped_but_the_rest_are_kept(rx_open):
    client = rx_open()
    rows = [{"brand": None, "pattern": "1-0-1"}, *RESULTS["result"]["medicines"]]
    swap_vision(client, FakeVision(response={"result": {"medicines": rows}}))
    rx_id = upload(client, jpeg_with_exif()).json()["prescription_id"]
    wait_until_settled(client, rx_id)
    assert [m["title"] for m in client.get(f"/api/rx/{rx_id}").json()["view"]["medicines"]] == ["Dolo 650", "Pan 40"]


# -- after a failed reading: Retake photo / Type the medicines (D-09, D-18) -------------------------


def failed_upload(client, error=None):
    swap_vision(client, FakeVision(error=error or ProviderUnavailable("no")))
    rx_id = upload(client, jpeg_with_exif()).json()["prescription_id"]
    assert wait_until_settled(client, rx_id)["state"] == "failed"
    return rx_id


def test_a_running_or_finished_reading_offers_no_failure_options(rx_open):
    client = rx_open()
    swap_vision(client, FakeVision())
    rx_id = upload(client, jpeg_with_exif()).json()["prescription_id"]
    assert wait_until_settled(client, rx_id)["options"] == []


def test_the_failed_reading_is_tried_exactly_twice_before_the_choices(rx_open):
    client = rx_open()
    fake = swap_vision(client, FakeVision(error=ProviderUnavailable("no")))
    rx_id = upload(client, jpeg_with_exif()).json()["prescription_id"]
    settled = wait_until_settled(client, rx_id)
    assert len(fake.calls) == 2 and settled["error"] == "unreadable"


def test_type_instead_starts_a_confirming_session_with_one_empty_caregiver_card(rx_open, rx_env):
    client = rx_open()
    rx_id = failed_upload(client)
    res = client.post(f"/api/rx/{rx_id}/type-instead")
    assert res.status_code == 200, res.text
    turn = res.json()
    cards = turn["view"]["medicines"]
    assert len(cards) == 1 and cards[0]["added_label"] == "Added by caregiver"
    assert cards[0]["origin_label"] == "Added by you" and cards[0]["source"] == "caregiver"
    assert turn["awaiting"]["kind"] == "edit"  # the blank card waits for the typed form
    assert turn["view"]["photo_url"] == f"/api/rx/{rx_id}/photo"  # the photo is still shown
    assert store.photo_path(rx_env, rx_id).is_file()
    row = row_of(rx_env, rx_id)
    assert row["status"] == "confirming" and row["extraction_error"] is None
    # And the page can resume it like any other confirmation.
    assert client.get(f"/api/rx/{rx_id}").json()["awaiting"]["kind"] == "edit"


def test_type_instead_is_a_normal_confirmation_flow(rx_open, rx_env):
    client = rx_open()
    rx_id = failed_upload(client)
    turn = client.post(f"/api/rx/{rx_id}/type-instead").json()
    med = turn["view"]["medicines"][0]["id"]
    typed = client.post(
        f"/api/rx/{rx_id}/medicines/{med}/edit",
        json={"fields": {"brand": "Dolo 650", "pattern": "1-0-1", "food": "PC", "duration": "5"}, "expected_version": turn["version"]},
    )
    assert typed.status_code == 200, typed.text


def test_type_instead_keeps_the_photo_until_start_over_deletes_it(rx_open, rx_env):
    client = rx_open()
    rx_id = failed_upload(client)
    client.post(f"/api/rx/{rx_id}/type-instead")
    assert store.photo_path(rx_env, rx_id).is_file()
    assert client.post(f"/api/rx/{rx_id}/abandon").status_code == 200
    assert not store.photo_path(rx_env, rx_id).exists()


@pytest.mark.parametrize("state", ["running", "done"])
def test_type_instead_is_a_409_unless_the_reading_failed(rx_open, state):
    client = rx_open()
    swap_vision(client, FakeVision(delay=5) if state == "running" else FakeVision())
    rx_id = upload(client, jpeg_with_exif()).json()["prescription_id"]
    if state == "done":
        wait_until_settled(client, rx_id)
    assert client.post(f"/api/rx/{rx_id}/type-instead").status_code == 409


def test_type_instead_twice_is_a_409_the_second_time(rx_open):
    client = rx_open()
    rx_id = failed_upload(client)
    assert client.post(f"/api/rx/{rx_id}/type-instead").status_code == 200
    assert client.post(f"/api/rx/{rx_id}/type-instead").status_code == 409


def test_type_instead_checks_the_id_and_needs_a_known_prescription(rx_open):
    client = rx_open()
    assert client.post("/api/rx/not-an-id/type-instead").status_code == 404
    assert client.post(f"/api/rx/{'c' * 32}/type-instead").status_code == 404


def test_retake_abandons_the_failed_upload_and_deletes_its_photo(rx_open, rx_env):
    client = rx_open()
    first = failed_upload(client)
    assert store.photo_path(rx_env, first).is_file()
    swap_vision(client, FakeVision())
    second = upload(client, jpeg_with_exif()).json()["prescription_id"]
    assert row_of(rx_env, first)["status"] == "abandoned"
    assert not store.photo_path(rx_env, first).exists()
    assert wait_until_settled(client, second)["state"] == "done"
    assert client.get(f"/api/rx/{first}/extraction").json()["state"] == "abandoned"


# -- the 90 second hard timeout (D-10) -----------------------------------------------------------


def test_the_hard_timeout_is_90_seconds_and_polling_is_2_5():
    assert vision_job.HARD_TIMEOUT_SECONDS == 90
    import inspect

    from app.providers.sarvam.docai import run_extract

    assert inspect.signature(run_extract).parameters["poll_seconds"].default == 2.5
    assert inspect.signature(run_extract).parameters["timeout_seconds"].default == 90


def test_a_provider_slower_than_the_budget_ends_failed_timeout(rx_open, monkeypatch):
    monkeypatch.setattr(vision_job, "HARD_TIMEOUT_SECONDS", 0.3)  # the 90 s mark, shrunk for the test
    client = rx_open()
    slow = swap_vision(client, FakeVision(delay=30))
    started = time.monotonic()
    rx_id = upload(client, jpeg_with_exif()).json()["prescription_id"]
    settled = wait_until_settled(client, rx_id)
    assert settled["state"] == "failed" and settled["error"] == "timeout"
    assert time.monotonic() - started < 5  # the provider was cut off, not waited for
    assert len(slow.calls) == 1  # and never retried after the timeout
    assert [s["phrase_id"] for s in settled["say"]] == ["vision_failed"]


def test_the_budget_counts_from_the_upload_not_from_the_job_start(rx_open, rx_env):
    client = rx_open()
    fake = swap_vision(client, FakeVision())
    state = client.app.state
    rx_id = "a" * 32
    store.photo_path(rx_env, rx_id).parent.mkdir(parents=True, exist_ok=True)
    store.photo_path(rx_env, rx_id).write_bytes(encode(Image.new("RGB", (30, 30)), "JPEG"))
    conn = connect(rx_env.db_path)
    try:
        created = (state.clock.now() - timedelta(seconds=100)).isoformat()  # already past 90 s
        store.create_extracting(conn, rx_id=rx_id, patient_id=1, photo_name=f"{rx_id}.jpg", now_iso=created)
    finally:
        conn.close()
    asyncio.run(run_extraction(state, rx_id))
    assert fake.calls == []  # no budget left: Document AI was never asked
    assert row_of(rx_env, rx_id)["status"] == "failed" and row_of(rx_env, rx_id)["extraction_error"] == "timeout"


def test_a_result_for_an_abandoned_prescription_is_discarded(rx_open, rx_env):
    client = rx_open()
    swap_vision(client, FakeVision(delay=0.5))
    rx_id = upload(client, jpeg_with_exif()).json()["prescription_id"]
    assert client.post(f"/api/rx/{rx_id}/abandon").status_code == 200
    time.sleep(1.0)
    row = row_of(rx_env, rx_id)
    assert row["status"] == "abandoned" and row["session_json"] is None
    assert not store.photo_path(rx_env, rx_id).exists()


def test_a_new_upload_abandons_the_one_still_being_read(rx_open, rx_env):
    client = rx_open()
    swap_vision(client, FakeVision(delay=0.3))
    first = upload(client, jpeg_with_exif()).json()["prescription_id"]
    second = upload(client, jpeg_with_exif()).json()["prescription_id"]
    assert row_of(rx_env, first)["status"] == "abandoned"
    assert not store.photo_path(rx_env, first).exists()
    assert wait_until_settled(client, second)["state"] == "done"
    assert client.get(f"/api/rx/{first}/extraction").json()["state"] == "abandoned"


def test_confirming_deletes_the_uploaded_photo(rx_open, rx_env, rx_walk):
    client = rx_open()
    swap_vision(client, FakeVision())
    rx_id = upload(client, jpeg_with_exif()).json()["prescription_id"]
    wait_until_settled(client, rx_id)
    assert store.photo_path(rx_env, rx_id).is_file()
    turn = rx_walk(client, client.get(f"/api/rx/{rx_id}").json())
    assert client.post(f"/api/rx/{rx_id}/confirm", json={"expected_version": turn["version"]}).status_code == 200
    assert not store.photo_path(rx_env, rx_id).exists()
    assert row_of(rx_env, rx_id)["photo_deleted_at"] is not None


# -- the gates: demo mode, profile, size, type (Task 2) --------------------------------------------


DEMO_UPLOAD_MESSAGE = "Reading new photos needs a Sarvam key — try one of the 3 sample prescriptions."


def prescription_count(env):
    conn = connect(env.db_path)
    try:
        return conn.execute("SELECT COUNT(*) FROM prescriptions").fetchone()[0]
    finally:
        conn.close()


def test_demo_mode_stores_and_reads_nothing(rx_open, rx_env):
    client = rx_open()  # RecordedVisionProvider: not live
    res = upload(client, jpeg_with_exif())
    assert res.status_code == 200
    assert res.json() == {"status": "demo", "message": DEMO_UPLOAD_MESSAGE}
    assert stored_photos(rx_env) == []
    assert prescription_count(rx_env) == 0  # no prescription row either


@pytest.mark.parametrize("data", [b"", b"not an image", jpeg_with_exif()], ids=["empty", "text", "jpeg"])
def test_demo_mode_says_the_same_thing_for_any_bytes(rx_open, rx_env, data):
    client = rx_open()
    res = upload(client, data)
    assert res.status_code == 200 and res.json()["message"] == DEMO_UPLOAD_MESSAGE
    assert stored_photos(rx_env) == [] and prescription_count(rx_env) == 0


def test_demo_mode_never_calls_prepare_photo_or_the_vision_provider(rx_open, monkeypatch):
    import app.api.rx_upload as route

    def boom(*_a, **_k):
        raise AssertionError("demo mode must not read or clean a photo")

    monkeypatch.setattr(route, "prepare_photo", boom)
    client = rx_open()
    assert upload(client, jpeg_with_exif()).json()["status"] == "demo"


def test_demo_mode_keeps_an_open_prescription(rx_open, rx_env):
    client = rx_open()
    started = client.post("/api/rx/sample/printed").json()["prescription_id"]
    assert upload(client, jpeg_with_exif()).json()["status"] == "demo"
    assert row_of(rx_env, started)["status"] == "confirming"  # a message, not a new setup


def _record_hash(rx_env, sample_id, data):
    import hashlib

    path = rx_env.nadi_data_dir / "samples" / "fixtures" / f"{sample_id}.json"
    fixture = json.loads(path.read_text(encoding="utf-8"))
    fixture["provenance"]["image_sha256"] = hashlib.sha256(data).hexdigest()
    path.write_text(json.dumps(fixture), encoding="utf-8")


def test_the_exact_bytes_of_a_recorded_sample_photo_start_that_sample(rx_open, rx_env):
    photo = jpeg_with_exif((60, 40), orientation=1)
    _record_hash(rx_env, "printed", photo)
    client = rx_open()
    res = upload(client, photo)
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "sample" and body["sample_id"] == "printed"
    turn = body["turn"]
    assert turn["awaiting"] is not None and turn["view"]["medicines"]
    row = row_of(rx_env, turn["prescription_id"])
    assert row["sample_id"] == "printed" and row["source"] == "sample" and row["status"] == "confirming"
    # The same session a tap on the tile starts: same medicines, same provenance line.
    tile = client.post("/api/rx/sample/printed").json()
    assert [m["title"] for m in tile["view"]["medicines"]] == [m["title"] for m in turn["view"]["medicines"]]
    assert tile["view"]["provenance_line"] == turn["view"]["provenance_line"]


def test_a_different_photo_never_matches_a_sample_with_a_recorded_hash(rx_open, rx_env):
    _record_hash(rx_env, "printed", jpeg_with_exif((60, 40), orientation=1))
    client = rx_open()
    res = upload(client, jpeg_with_exif((61, 40), orientation=1))  # one pixel wider
    assert res.json() == {"status": "demo", "message": DEMO_UPLOAD_MESSAGE}
    assert prescription_count(rx_env) == 0


def test_a_hand_written_fixture_without_a_hash_never_matches(rx_open, rx_env):
    # As shipped: the fixtures hand-written for the demo record no image_sha256, so no photo maps to them.
    client = rx_open()
    for data in (jpeg_with_exif(), jpeg_with_exif((60, 40), orientation=1)):
        assert upload(client, data).json()["status"] == "demo"
    assert prescription_count(rx_env) == 0


def test_the_recorded_provider_gives_no_canned_output_for_an_arbitrary_image(rx_open):
    from app.providers.base import ProviderUnavailable  # noqa: F401
    from app.providers.demo_vision import NotASampleError

    client = rx_open()
    with pytest.raises(NotASampleError):
        asyncio.run(client.app.state.providers.vision.extract(image_bytes=jpeg_with_exif()))


def test_no_profile_is_a_409(rx_env):
    with TestClient(create_app(rx_env)) as client:
        swap_vision(client, FakeVision())
        assert upload(client, jpeg_with_exif()).status_code == 409
    assert stored_photos(rx_env) == []


@pytest.mark.parametrize(
    "data",
    [b"", b"just some text", gif_bytes(), b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 64, png_header_only(9000, 9000)],
    ids=["empty", "text", "gif", "heic", "pixel-bomb"],
)
def test_unusable_uploads_are_415_and_nothing_is_written(rx_open, rx_env, data):
    client = rx_open()
    fake = swap_vision(client, FakeVision())
    res = upload(client, data, name="rx.jpg", type_="image/jpeg")  # the declared type is never trusted
    assert res.status_code == 415
    assert res.json()["detail"] == UNUSABLE_MESSAGE == "Please use a JPEG or PNG photo"
    assert stored_photos(rx_env) == [] and fake.calls == []


def test_a_bad_upload_does_not_abandon_the_open_prescription(rx_open, rx_env):
    client = rx_open()
    swap_vision(client, FakeVision())
    good = upload(client, jpeg_with_exif()).json()["prescription_id"]
    wait_until_settled(client, good)
    assert upload(client, b"not a photo").status_code == 415
    assert row_of(rx_env, good)["status"] == "confirming" and store.photo_path(rx_env, good).is_file()


def test_a_png_is_accepted_and_stored_as_jpeg(rx_open, rx_env):
    client = rx_open()
    swap_vision(client, FakeVision())
    png = encode(Image.new("RGB", (300, 200), (120, 130, 140)), "PNG")
    res = upload(client, png, name="rx.png", type_="image/png")
    assert res.status_code == 202
    stored = store.photo_path(rx_env, res.json()["prescription_id"]).read_bytes()
    assert stored[:2] == b"\xff\xd8" and Image.open(io.BytesIO(stored)).format == "JPEG"


def test_a_missing_content_length_is_411(rx_open, rx_env):
    client = rx_open()
    swap_vision(client, FakeVision())
    res = client.post("/api/rx/upload", content=iter([b"--x\r\n", b"--x--\r\n"]), headers={"content-type": "multipart/form-data; boundary=x"})
    assert res.status_code == 411
    assert stored_photos(rx_env) == []


def test_an_oversized_declared_body_is_413_before_the_form_is_parsed(rx_open, rx_env, monkeypatch):
    client = rx_open()
    fake = swap_vision(client, FakeVision())

    async def never(self, *args, **kwargs):
        raise AssertionError("the form must not be parsed for an oversized body")

    monkeypatch.setattr("starlette.requests.Request.form", never)
    res = client.post(
        "/api/rx/upload",
        content=b"x",
        headers={"content-type": "multipart/form-data; boundary=x", "content-length": str(MAX_PHOTO_BYTES + 64 * 1024 + 1)},
    )
    assert res.status_code == 413
    assert stored_photos(rx_env) == [] and fake.calls == []


def test_an_oversized_photo_part_is_413(rx_open, rx_env):
    client = rx_open()
    swap_vision(client, FakeVision())
    res = upload(client, b"\xff\xd8" + b"0" * (MAX_PHOTO_BYTES + 10))
    assert res.status_code == 413
    assert stored_photos(rx_env) == []


def test_the_photo_field_is_required(rx_open):
    client = rx_open()
    swap_vision(client, FakeVision())
    res = client.post("/api/rx/upload", files={"other": ("a.jpg", b"x", "image/jpeg")})
    assert res.status_code == 422


def test_the_extraction_route_checks_the_id(rx_open):
    client = rx_open()
    assert client.get("/api/rx/not-an-id/extraction").status_code == 404
    assert client.get(f"/api/rx/{'b' * 32}/extraction").status_code == 404


def test_nothing_about_the_response_is_stored(rx_open, rx_env):
    client = rx_open()
    swap_vision(client, FakeVision())
    rx_id = upload(client, jpeg_with_exif()).json()["prescription_id"]
    wait_until_settled(client, rx_id)
    row = row_of(rx_env, rx_id)
    assert "annotations" not in json.dumps(row)  # the session holds fields, never the raw provider response


# -- IN-04: a failed upload never costs the caregiver the setup in progress --------------------------------------


def test_a_failed_upload_create_keeps_the_earlier_setup_and_its_photo(rx_open, rx_env, monkeypatch):
    from app.api import rx_upload

    client = rx_open()
    first = client.post("/api/rx/sample/printed").json()
    swap_vision(client, FakeVision())

    def boom(*_args, **_kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(rx_upload.store, "create_extracting", boom)
    with pytest.raises(RuntimeError):
        upload(client, encode(Image.new("RGB", (60, 80), (210, 200, 190)), "JPEG"))
    monkeypatch.undo()
    conn = connect(rx_env.db_path)
    try:
        states = {r["id"]: r["status"] for r in conn.execute("SELECT id, status FROM prescriptions")}
    finally:
        conn.close()
    assert states == {first["prescription_id"]: "confirming"}
    assert [p.name for p in stored_photos(rx_env)] == [f"{first['prescription_id']}.jpg"]


def test_a_failed_photo_write_drops_the_new_upload_and_keeps_the_earlier_setup(rx_open, rx_env, monkeypatch):
    from pathlib import Path

    client = rx_open()
    first = client.post("/api/rx/sample/printed").json()
    swap_vision(client, FakeVision())
    real = Path.write_bytes

    def flaky(self, data):
        if self.parent.name == "uploads" and self.name != f"{first['prescription_id']}.jpg":
            raise OSError("no space left")
        return real(self, data)

    monkeypatch.setattr(Path, "write_bytes", flaky)
    with pytest.raises(OSError):
        upload(client, encode(Image.new("RGB", (60, 80), (210, 200, 190)), "JPEG"))
    monkeypatch.undo()
    conn = connect(rx_env.db_path)
    try:
        states = {r["id"]: r["status"] for r in conn.execute("SELECT id, status FROM prescriptions")}
    finally:
        conn.close()
    assert states.pop(first["prescription_id"]) == "confirming"
    assert list(states.values()) == ["abandoned"]


def test_the_upload_route_imports_nothing_it_does_not_use():
    """IN-01: pyflakes found `import hashlib` unused here (the sha256 match lives in RecordedVisionProvider)."""
    import ast
    from pathlib import Path

    source = Path("app/api/rx_upload.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update((alias.asname or alias.name).split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.update(alias.asname or alias.name for alias in node.names)
    used = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} | {
        node.value.id for node in ast.walk(tree) if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
    }
    assert "hashlib" not in imported
    assert imported <= used | {"annotations"}, sorted(imported - used)


# -- WR-04: a failed reading also sweeps ------------------------------------------------------------------------


def test_a_failed_reading_sweeps_orphan_copies_and_keeps_its_own_photo(rx_open, rx_env):
    client = rx_open()
    folder = uploads_dir(rx_env)
    folder.mkdir(parents=True, exist_ok=True)
    orphan = folder / ("c" * 32 + ".jpg")
    orphan.write_bytes(b"left behind")
    swap_vision(client, FakeVision(error=ProviderUnavailable("no")))
    rx_id = upload(client, encode(Image.new("RGB", (60, 80), (210, 200, 190)), "JPEG")).json()["prescription_id"]
    assert wait_until_settled(client, rx_id)["state"] == "failed"
    assert not orphan.exists()
    assert [p.name for p in stored_photos(rx_env)] == [f"{rx_id}.jpg"]  # kept for Retake or Type the medicines
