"""Text-layer PDFs: pdfplumber reads the embedded text exactly, with no recognition error and no model."""

from __future__ import annotations

import time

from app.rx.ocr.base import Line, OcrEngine, OcrResult, OcrUnavailable, is_pdf


class PdfTextEngine(OcrEngine):
    name = "pdf_text"

    def available(self) -> tuple[bool, str]:
        try:
            import pdfplumber  # noqa: F401
        except ImportError:
            return False, "pdfplumber is not installed"
        return True, ""

    def read(self, data: bytes) -> OcrResult:
        ok, why = self.available()
        if not ok:
            raise OcrUnavailable(why)
        if not is_pdf(data):
            raise OcrUnavailable("not a PDF (this engine reads a text layer only)")
        import io

        import pdfplumber

        started = time.perf_counter()
        lines: list[Line] = []
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for page in pdf.pages:
                for row in page.extract_text_lines(layout=False, strip=True):
                    text = str(row.get("text", "")).strip()
                    if text:
                        lines.append(Line(text, (row["x0"], row["top"], row["x1"], row["bottom"]), 1.0))
        note = "text layer" if lines else "no text layer (a scanned PDF: render the page and use an image engine)"
        return OcrResult(lines, self.name, int((time.perf_counter() - started) * 1000), note)


def render_pdf_pages(data: bytes, *, dpi: int = 200) -> list[bytes]:
    """PNG bytes of every page, for a PDF with no text layer (pdfplumber renders through pypdfium2)."""
    import io

    import pdfplumber

    out: list[bytes] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            buffer = io.BytesIO()
            page.to_image(resolution=dpi).original.convert("RGB").save(buffer, "PNG")
            out.append(buffer.getvalue())
    return out
