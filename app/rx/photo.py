"""Clean a caregiver's prescription photo before anything stores or sends it (RX-01, T-02-27, T-02-28).

`prepare_photo` is the only way bytes from an upload become a stored file: it decodes the image,
applies the EXIF rotation, flattens to RGB, shrinks the long edge to 2000 px and re-encodes a JPEG
at quality 85 with no metadata, so EXIF (including GPS) is dropped and the original bytes are never
kept. Only JPEG and PNG are accepted. HEIC is refused rather than converted (no pillow-heif).
"""

import io
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_PHOTO_BYTES = 12 * 1024 * 1024
MAX_PIXELS = 50_000_000
JPEG_QUALITY = 85
UNUSABLE_MESSAGE = "Please use a JPEG or PNG photo"

# Pillow warns above this and raises above twice this; prepare_photo refuses both.
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


class UnusablePhoto(Exception):
    """The bytes are not a JPEG or PNG photo we can read."""

    def __init__(self) -> None:
        super().__init__(UNUSABLE_MESSAGE)
        self.message = UNUSABLE_MESSAGE


def prepare_photo(raw: bytes, *, max_edge: int = 2000) -> bytes:
    """A metadata-free JPEG, long edge at most `max_edge`, from JPEG or PNG bytes; UnusablePhoto otherwise."""
    if not raw:
        raise UnusablePhoto()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(io.BytesIO(raw), formats=("JPEG", "PNG"))
            width, height = image.size
            if width < 1 or height < 1 or width * height > MAX_PIXELS:
                raise UnusablePhoto()
            image.load()
        image = ImageOps.exif_transpose(image)
        if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
            rgba = image.convert("RGBA")
            flat = Image.new("RGB", rgba.size, (255, 255, 255))  # transparent pixels become white, not black
            flat.paste(rgba, mask=rgba.getchannel("A"))
            image = flat
        else:
            image = image.convert("RGB")
        image.thumbnail((max_edge, max_edge))
        out = io.BytesIO()
        image.save(out, "JPEG", quality=JPEG_QUALITY)  # no exif argument: EXIF and GPS are not written
    except UnusablePhoto:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise UnusablePhoto() from None
    return out.getvalue()
