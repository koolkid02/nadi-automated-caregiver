"""prepare_samples: EXIF-safe, rotated, resized JPEGs from raw phone photos."""

from PIL import Image

from scripts.prepare_samples import SAMPLE_IDS, prepare

GPS_IFD = 0x8825
ORIENTATION = 0x0112


def _raw_with_exif(path, size=(3000, 2000), orientation=6):
    exif = Image.Exif()
    exif[ORIENTATION] = orientation
    gps = exif.get_ifd(GPS_IFD)
    gps[1] = "N"
    gps[2] = (12.0, 58.0, 0.0)
    gps[3] = "E"
    gps[4] = (77.0, 35.0, 0.0)
    Image.new("RGB", size, "white").save(path, "JPEG", exif=exif)


def test_sample_ids():
    assert SAMPLE_IDS == ("printed", "neat", "messy")


def test_exif_orientation_applied_gps_dropped_and_resized(tmp_path):
    raw, out = tmp_path / "raw", tmp_path / "out"
    raw.mkdir()
    _raw_with_exif(raw / "printed.jpg")
    # Sanity: the raw photo really carries GPS and a rotation flag.
    with Image.open(raw / "printed.jpg") as src:
        assert dict(src.getexif().get_ifd(GPS_IFD))
        assert src.getexif()[ORIENTATION] == 6

    results = prepare(raw, out)

    printed = next(r for r in results if r.sample_id == "printed")
    assert printed.status == "ok"
    with Image.open(out / "printed.jpg") as img:
        assert img.format == "JPEG"
        # 3000x2000 with orientation 6 becomes portrait 2000x3000, then shrinks to a 2000 px long edge.
        assert img.height == 2000 and img.width == round(2000 * 2000 / 3000)
        assert max(img.size) <= 2000
        assert len(img.getexif()) == 0
        assert "exif" not in img.info
    assert printed.size == (round(2000 * 2000 / 3000), 2000)
    assert len(printed.sha256) == 64


def test_small_image_is_not_upscaled(tmp_path):
    raw, out = tmp_path / "raw", tmp_path / "out"
    raw.mkdir()
    Image.new("RGB", (800, 600), "white").save(raw / "neat.jpg", "JPEG")
    prepare(raw, out)
    with Image.open(out / "neat.jpg") as img:
        assert img.size == (800, 600)


def test_png_input_becomes_jpeg(tmp_path):
    raw, out = tmp_path / "raw", tmp_path / "out"
    raw.mkdir()
    Image.new("RGBA", (200, 100), (255, 255, 255, 255)).save(raw / "messy.png", "PNG")
    results = prepare(raw, out)
    assert next(r for r in results if r.sample_id == "messy").status == "ok"
    with Image.open(out / "messy.jpg") as img:
        assert img.format == "JPEG" and img.mode == "RGB"


def test_heic_is_skipped_with_message(tmp_path):
    raw, out = tmp_path / "raw", tmp_path / "out"
    raw.mkdir()
    (raw / "printed.heic").write_bytes(b"not a real heic")
    results = prepare(raw, out)
    printed = next(r for r in results if r.sample_id == "printed")
    assert printed.status == "skipped"
    assert "convert to JPEG first" in printed.message
    assert not (out / "printed.jpg").exists()


def test_missing_raw_is_reported_and_others_still_prepared(tmp_path):
    raw, out = tmp_path / "raw", tmp_path / "out"
    raw.mkdir()
    Image.new("RGB", (100, 100), "white").save(raw / "neat.jpg", "JPEG")
    results = {r.sample_id: r for r in prepare(raw, out)}
    assert results["neat"].status == "ok"
    assert results["printed"].status == "missing"
    assert results["messy"].status == "missing"
    assert (out / "neat.jpg").exists()
