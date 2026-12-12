"""OCR engine interface: bytes in, positioned text lines out.

An engine only reads text. It never interprets it: turning lines into medicines is the deterministic
parser in app.rx.ocr.parse (no VLM, no LLM). Engines report at runtime whether they can run here
(a binary, a package or a key may be missing), so callers and tests skip cleanly instead of failing.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field

BBox = tuple[float, float, float, float]  # x0, y0, x1, y1 in image pixels (PDF text layer: points)


@dataclass(frozen=True)
class Line:
    text: str
    bbox: BBox | None = None
    conf: float = 1.0  # 0..1; engines with no score report 1.0 for a text layer and 0.8 otherwise


@dataclass
class OcrResult:
    lines: list[Line]
    engine: str
    ms: int
    note: str = ""  # e.g. "text layer", "scanned page, rendered then tesseract"
    languages: str = ""

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)


class OcrUnavailable(RuntimeError):
    """The engine cannot run in this environment (missing binary, package, language pack or key)."""


class OcrEngine:
    name = "base"

    def available(self) -> tuple[bool, str]:
        """(True, "") when usable, else (False, why)."""
        raise NotImplementedError

    def read(self, data: bytes) -> OcrResult:
        """Read an image (PNG/JPEG/...) or a PDF. Raises OcrUnavailable when the engine cannot run."""
        raise NotImplementedError


def is_pdf(data: bytes) -> bool:
    return data[:5] == b"%PDF-"


def open_image(data: bytes):
    """A PIL image, EXIF-rotated, RGB."""
    from PIL import Image, ImageOps

    image = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    return image.convert("RGB")


def group_rows(lines: list[Line], *, y_tolerance: float = 0.6) -> list[list[Line]]:
    """Group boxed runs that sit on one visual row (vertical centres within y_tolerance x the smaller height).

    Rows come back top to bottom, runs inside a row left to right. Lines without a box are ignored here.
    """
    boxed = [line for line in lines if line.bbox is not None]
    rows: list[list[Line]] = []
    for line in sorted(boxed, key=lambda item: (item.bbox[1] + item.bbox[3]) / 2):  # type: ignore[index]
        x0, y0, x1, y1 = line.bbox  # type: ignore[misc]
        centre, height = (y0 + y1) / 2, max(1.0, y1 - y0)
        for row in rows:
            rx0, ry0, rx1, ry1 = row[0].bbox  # type: ignore[misc]
            if abs((ry0 + ry1) / 2 - centre) < y_tolerance * min(height, max(1.0, ry1 - ry0)):
                row.append(line)
                break
        else:
            rows.append([line])
    for row in rows:
        row.sort(key=lambda item: item.bbox[0])  # type: ignore[index]
    return rows


def join_row(row: list[Line]) -> Line:
    xs0 = min(item.bbox[0] for item in row)  # type: ignore[index]
    ys0 = min(item.bbox[1] for item in row)  # type: ignore[index]
    xs1 = max(item.bbox[2] for item in row)  # type: ignore[index]
    ys1 = max(item.bbox[3] for item in row)  # type: ignore[index]
    text = "  ".join(item.text for item in row if item.text.strip())
    return Line(text, (xs0, ys0, xs1, ys1), min(item.conf for item in row))


def merge_rows(lines: list[Line], *, y_tolerance: float = 0.6) -> list[Line]:
    """One line per visual row, runs joined left to right with two spaces (loose lines without a box go last)."""
    return [join_row(row) for row in group_rows(lines, y_tolerance=y_tolerance)] + [l for l in lines if l.bbox is None]


@dataclass
class EngineStatus:
    name: str
    available: bool
    reason: str = ""
    languages: str = field(default="")
