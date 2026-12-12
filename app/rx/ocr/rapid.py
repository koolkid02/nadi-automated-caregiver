"""RapidOCR (PaddleOCR models on onnxruntime, CPU only, no paddle/torch stack).

Pure pip: `rapidocr-onnxruntime` brings its det/cls/rec models in the wheel (about 15 MB) plus onnxruntime
and opencv. The bundled recogniser is Chinese+English: it reads Latin script, not Devanagari.
"""

from __future__ import annotations

import time
from typing import Any

from app.rx.ocr.base import Line, OcrEngine, OcrResult, OcrUnavailable, is_pdf, open_image


class RapidOcrEngine(OcrEngine):
    name = "rapidocr"
    _engine: Any = None

    def available(self) -> tuple[bool, str]:
        try:
            import rapidocr_onnxruntime  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            return False, f"rapidocr-onnxruntime is not installed ({type(exc).__name__})"
        return True, ""

    def _get(self) -> Any:
        if RapidOcrEngine._engine is None:
            from rapidocr_onnxruntime import RapidOCR

            RapidOcrEngine._engine = RapidOCR()
        return RapidOcrEngine._engine

    def read(self, data: bytes) -> OcrResult:
        ok, why = self.available()
        if not ok:
            raise OcrUnavailable(why)
        import numpy as np

        started = time.perf_counter()
        if is_pdf(data):
            from app.rx.ocr.pdf_text import render_pdf_pages

            pages = render_pdf_pages(data)
        else:
            pages = [data]
        engine = self._get()
        lines: list[Line] = []
        for raw in pages:
            image = open_image(raw)
            found, _elapse = engine(np.array(image)[:, :, ::-1])  # BGR
            boxes: list[Line] = []
            for box, text, score in found or []:
                xs = [point[0] for point in box]
                ys = [point[1] for point in box]
                boxes.append(Line(str(text).strip(), (min(xs), min(ys), max(xs), max(ys)), float(score)))
            lines.extend(boxes)  # runs, not rows: the parser decides rows and columns from the boxes
        return OcrResult(lines, self.name, int((time.perf_counter() - started) * 1000), "det+rec, one line per text run", "en")
