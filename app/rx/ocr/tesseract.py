"""Tesseract through pytesseract (CPU, no GPU, no network).

System packages (Debian/Ubuntu, what the Dockerfile installs):  tesseract-ocr tesseract-ocr-eng tesseract-ocr-hin
macOS (Homebrew): `brew install tesseract tesseract-lang` (or drop hin.traineddata into the tessdata dir).
Language is `eng+hin` when both packs exist, else `eng`; set TESSDATA_PREFIX to use a private tessdata folder.
Page segmentation is --psm 6 (a single uniform block of text), the setting that keeps a name and its
instruction line in reading order on a prescription; --psm 4 is kept as a second try for two-column pages.
A PDF page with no text layer is rendered to an image first.
"""

from __future__ import annotations

import os
import shutil
import time

from app.rx.ocr.base import Line, OcrEngine, OcrResult, OcrUnavailable, is_pdf, open_image


class TesseractEngine(OcrEngine):
    name = "tesseract"

    def __init__(self, psm: int = 6, langs: str | None = None) -> None:
        self.psm = psm
        self._langs = langs

    def _binary(self) -> str | None:
        return shutil.which("tesseract")

    def installed_languages(self) -> set[str]:
        try:
            import pytesseract

            return set(pytesseract.get_languages(config=""))
        except Exception:  # noqa: BLE001 - any failure means "not usable"
            return set()

    def available(self) -> tuple[bool, str]:
        try:
            import pytesseract  # noqa: F401
        except ImportError:
            return False, "pytesseract is not installed"
        if self._binary() is None:
            return False, "tesseract binary not found (apt-get install tesseract-ocr tesseract-ocr-eng tesseract-ocr-hin)"
        if "eng" not in self.installed_languages():
            return False, "tesseract has no eng language pack"
        return True, ""

    def languages(self) -> str:
        if self._langs:
            return self._langs
        have = self.installed_languages()
        return "eng+hin" if "hin" in have else "eng"

    def read(self, data: bytes) -> OcrResult:
        ok, why = self.available()
        if not ok:
            raise OcrUnavailable(why)
        started = time.perf_counter()
        if is_pdf(data):
            from app.rx.ocr.pdf_text import render_pdf_pages

            images = render_pdf_pages(data)
        else:
            images = [data]
        langs = self.languages()
        lines: list[Line] = []
        for raw in images:
            lines.extend(self._page(raw, langs))
        return OcrResult(
            lines, self.name, int((time.perf_counter() - started) * 1000), f"--psm {self.psm}", languages=langs
        )

    def _page(self, raw: bytes, langs: str) -> list[Line]:
        import pytesseract
        from PIL import ImageOps

        image = ImageOps.autocontrast(open_image(raw).convert("L"))
        longest = max(image.size)
        if longest < 1600:  # small photos: upscale so strokes are at least ~20 px tall
            scale = 1600 / longest
            image = image.resize((int(image.width * scale), int(image.height * scale)))
        env_prefix = os.environ.get("TESSDATA_PREFIX")
        config = f"--psm {self.psm}" + (f' --tessdata-dir "{env_prefix}"' if env_prefix else "")
        data = pytesseract.image_to_data(image, lang=langs, config=config, output_type=pytesseract.Output.DICT)
        grouped: dict[tuple[int, int, int], list[int]] = {}
        for i, text in enumerate(data["text"]):
            if not str(text).strip() or float(data["conf"][i]) < 0:
                continue
            key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
            grouped.setdefault(key, []).append(i)
        out: list[Line] = []
        for idx in grouped.values():
            words = sorted(idx, key=lambda i: data["left"][i])
            heights = sorted(data["height"][i] for i in words)
            gap_limit = 2.5 * heights[len(heights) // 2]
            run: list[int] = [words[0]]
            runs: list[list[int]] = []
            for i in words[1:]:
                previous = run[-1]
                if data["left"][i] - (data["left"][previous] + data["width"][previous]) > gap_limit:
                    runs.append(run)  # a wide gap: another column or a right-aligned note such as "(5 days)"
                    run = []
                run.append(i)
            runs.append(run)
            for members in runs:
                text = " ".join(str(data["text"][i]).strip() for i in members)
                x0 = min(data["left"][i] for i in members)
                y0 = min(data["top"][i] for i in members)
                x1 = max(data["left"][i] + data["width"][i] for i in members)
                y1 = max(data["top"][i] + data["height"][i] for i in members)
                conf = sum(float(data["conf"][i]) for i in members) / len(members) / 100.0
                out.append(Line(text, (x0, y0, x1, y1), max(0.0, min(1.0, conf))))
        out.sort(key=lambda line: ((line.bbox[1] + line.bbox[3]) / 2 if line.bbox else 0))
        return out
