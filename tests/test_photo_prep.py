"""prepare_photo: only clean, bounded JPEGs come out of an upload (plan 02-11, RX-01, T-02-27, T-02-28)."""

import io
import struct
import zlib

import pytest
from PIL import Image

from app.rx.photo import MAX_PIXELS, UNUSABLE_MESSAGE, UnusablePhoto, prepare_photo

GPS_IFD = 0x8825
ORIENTATION = 0x0112


def jpeg_with_exif(size=(3000, 2000), orientation=6):
    exif = Image.Exif()
    exif[ORIENTATION] = orientation
    gps = exif.get_ifd(GPS_IFD)
    gps[1] = "N"
    gps[2] = (12.0, 58.0, 0.0)
    gps[3] = "E"
    gps[4] = (77.0, 35.0, 0.0)
    buffer = io.BytesIO()
    Image.new("RGB", size, (190, 170, 140)).save(buffer, "JPEG", exif=exif)
    return buffer.getvalue()


def encode(image, fmt):
    buffer = io.BytesIO()
    image.save(buffer, fmt)
    return buffer.getvalue()


def png_header_only(width, height):
    """A PNG that declares a huge size but carries no pixels (a decompression bomb header)."""

    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", b"") + chunk(b"IEND", b"")


def test_the_fixture_really_carries_orientation_and_gps():
    source = Image.open(io.BytesIO(jpeg_with_exif()))
    exif = source.getexif()
    assert exif[ORIENTATION] == 6
    assert dict(exif.get_ifd(GPS_IFD))  # a guard on the test itself: the metadata we claim to drop is there


def test_rotates_shrinks_and_drops_every_exif_block():
    out = prepare_photo(jpeg_with_exif())
    image = Image.open(io.BytesIO(out))
    assert image.format == "JPEG"
    assert image.size == (1333, 2000)  # orientation 6 turned the 3000x2000 frame upright, then the long edge is 2000
    exif = image.getexif()
    assert len(exif) == 0 and not dict(exif.get_ifd(GPS_IFD))
    assert b"Exif" not in out and b"GPS" not in out


def test_a_small_photo_is_not_enlarged():
    out = prepare_photo(encode(Image.new("RGB", (400, 300), (10, 20, 30)), "JPEG"))
    assert Image.open(io.BytesIO(out)).size == (400, 300)


def test_png_becomes_jpeg_and_transparency_is_white():
    rgba = Image.new("RGBA", (50, 50), (255, 0, 0, 0))  # fully transparent
    image = Image.open(io.BytesIO(prepare_photo(encode(rgba, "PNG"))))
    assert image.format == "JPEG"
    assert min(image.getpixel((25, 25))) > 240  # white, not black


def test_the_edge_limit_is_a_parameter():
    out = prepare_photo(encode(Image.new("RGB", (800, 400)), "JPEG"), max_edge=200)
    assert Image.open(io.BytesIO(out)).size == (200, 100)


def gif_bytes():
    return encode(Image.new("P", (20, 20)), "GIF")


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"hello, this is not a photo",
        gif_bytes(),
        b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 64,  # HEIC is refused, never converted
        b"\xff\xd8\xff\xe0" + b"\x00" * 10,  # a JPEG header with nothing behind it
        encode(Image.new("RGB", (20, 20)), "JPEG")[:60],  # truncated
    ],
    ids=["empty", "text", "gif", "heic", "bare-jpeg-header", "truncated"],
)
def test_unusable_inputs_raise_one_plain_message(raw):
    with pytest.raises(UnusablePhoto) as caught:
        prepare_photo(raw)
    assert str(caught.value) == UNUSABLE_MESSAGE == "Please use a JPEG or PNG photo"


def test_a_header_over_the_pixel_cap_is_refused_without_decoding():
    side = int(MAX_PIXELS**0.5) + 100
    with pytest.raises(UnusablePhoto):
        prepare_photo(png_header_only(side, side))
    with pytest.raises(UnusablePhoto):
        prepare_photo(png_header_only(60000, 60000))  # well past Pillow's own hard limit too
