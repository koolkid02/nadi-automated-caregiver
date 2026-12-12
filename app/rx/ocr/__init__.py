"""Pluggable OCR engines plus the deterministic prescription parser (no VLM, no LLM in this path)."""

from app.rx.ocr.base import EngineStatus, Line, OcrEngine, OcrResult, OcrUnavailable
from app.rx.ocr.pdf_text import PdfTextEngine
from app.rx.ocr.rapid import RapidOcrEngine
from app.rx.ocr.sarvam_parse import SarvamParseEngine
from app.rx.ocr.tesseract import TesseractEngine

ENGINE_CLASSES: dict[str, type[OcrEngine]] = {
    "pdf_text": PdfTextEngine,
    "tesseract": TesseractEngine,
    "rapidocr": RapidOcrEngine,
    "sarvam_parse": SarvamParseEngine,
}


def get_engine(name: str) -> OcrEngine:
    try:
        return ENGINE_CLASSES[name]()
    except KeyError:
        raise ValueError(f"unknown OCR engine {name!r}; choose one of {sorted(ENGINE_CLASSES)}") from None


def engine_statuses() -> list[EngineStatus]:
    """Runtime availability of every engine (what can run in this environment right now)."""
    out: list[EngineStatus] = []
    for name in ENGINE_CLASSES:
        engine = get_engine(name)
        ok, why = engine.available()
        langs = engine.languages() if ok and isinstance(engine, TesseractEngine) else ""
        out.append(EngineStatus(name, ok, why, langs))
    return out


def available_engines() -> list[OcrEngine]:
    return [get_engine(s.name) for s in engine_statuses() if s.available]


__all__ = [
    "ENGINE_CLASSES",
    "EngineStatus",
    "Line",
    "OcrEngine",
    "OcrResult",
    "OcrUnavailable",
    "available_engines",
    "engine_statuses",
    "get_engine",
]
