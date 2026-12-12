"""From photo bytes to the Document-AI-shaped response the confirmation flow already reads, with no VLM or LLM.

Used when NADI_OCR_ENGINE names an engine: app.rx.vision_job calls `read_prescription` instead of the vision
provider. The reference data and matcher are the same ones the rest of the app uses.
"""

from __future__ import annotations

import asyncio
from typing import Any

from app.refdata.loader import ReferenceData
from app.rx.matcher import BrandMatcher
from app.rx.ocr import ENGINE_CLASSES, OcrUnavailable, get_engine
from app.rx.ocr.parse import RxParser

AUTO = "auto"  # tesseract if it is installed, else rapidocr
PROVENANCE_LINE = "Read from your photo by on-device text recognition and fixed rules (no AI model)"


def valid_names() -> list[str]:
    return [AUTO, *ENGINE_CLASSES]


def resolve(name: str):
    if name == AUTO:
        for candidate in ("tesseract", "rapidocr"):
            engine = get_engine(candidate)
            if engine.available()[0]:
                return engine
        raise OcrUnavailable("no OCR engine is installed (tesseract-ocr or rapidocr-onnxruntime)")
    return get_engine(name)


def read_sync(name: str, data: bytes, ref: ReferenceData, matcher: BrandMatcher | None = None) -> dict[str, Any]:
    engine = resolve(name)
    ocr = engine.read(data)
    return RxParser(ref, matcher).parse(ocr.lines).to_response()


async def read_prescription(name: str, data: bytes, ref: ReferenceData, matcher: BrandMatcher | None = None) -> dict[str, Any]:
    """Runs the (blocking, CPU-bound) OCR in a worker thread so the event loop keeps serving."""
    return await asyncio.to_thread(read_sync, name, data, ref, matcher)
