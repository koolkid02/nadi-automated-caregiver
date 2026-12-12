"""Scoring for the OCR bench: align parsed rows to ground truth, count what is right, flagged or dangerously wrong.

Definitions (rows are medicine rows; "truth rows" is the denominator for every percentage):
  exact            all six fields right: name, strength, dose, schedule, food, days (a null in the truth must be null)
  confident        the parser returned the row with status "ok" (no needs_check)
  wrong_confident  confident but not exact: the dangerous case (a caregiver would not be asked)
  spurious_ok      a confident row that matches no truth row (an invented medicine)
  flagged          the row came back needs_check, or every wrong field is a gap the confirmation flow asks about
                   anyway (a missing dose or duration)
  missed           no returned row lines up with the truth row
Alignment is greedy by name similarity (rapidfuzz ratio >= 55 on the base names).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz

from app.refdata.loader import ReferenceData
from app.rx.matcher import normalise_brand
from app.rx.ocr.base import OcrEngine, OcrResult, OcrUnavailable
from app.rx.ocr.parse import ParsedRow, ParseResult, RxParser
from app.schedule.patterns import parse_pattern

SCORED = ("name", "strength", "dose", "schedule", "food", "days")


def _numbers(value: Any) -> tuple[str, ...]:
    return tuple(sorted(normalise_brand(str(value))[1])) if value not in (None, "") else ()


def _schedule(value: Any, ref: ReferenceData) -> tuple[str, str | None]:
    parsed = parse_pattern(None if value in (None, "") else str(value), ref.shorthand)
    return parsed.status, parsed.code


def field_correct(truth: dict[str, Any], row: ParsedRow, ref: ReferenceData) -> dict[str, bool]:
    got = row.as_item()
    dose_truth, dose_got = truth.get("dose_count"), got.get("dose_count")
    return {
        "name": normalise_brand(str(truth["brand"]))[0] == normalise_brand(str(got["brand"] or ""))[0],
        "strength": _numbers(truth.get("strength")) == _numbers(got.get("strength")),
        "dose": (dose_truth is None and dose_got is None) or (dose_truth is not None and dose_got is not None and float(dose_truth) == float(dose_got)),
        "schedule": _schedule(truth.get("pattern"), ref) == _schedule(got.get("pattern"), ref),
        "food": (truth.get("food") or "none") == (got.get("food") or "none"),
        "days": truth.get("duration_days") == got.get("duration_days"),
    }  # fmt: skip


def align(truth_rows: list[dict[str, Any]], rows: list[ParsedRow]) -> dict[int, int]:
    """truth index -> parsed index, greedy by name similarity."""
    pairs = []
    for i, t in enumerate(truth_rows):
        tb = normalise_brand(str(t["brand"]))[0]
        for j, r in enumerate(rows):
            rb = normalise_brand(str(r.fields["brand"].value or ""))[0]
            score = fuzz.ratio(tb, rb)
            if score >= 55:
                pairs.append((score, -abs(i - j), i, j))
    pairs.sort(reverse=True)
    out: dict[int, int] = {}
    used: set[int] = set()
    for _score, _pos, i, j in pairs:
        if i not in out and j not in used:
            out[i] = j
            used.add(j)
    return out


@dataclass
class Tally:
    cases: int = 0
    truth_rows: int = 0
    returned_rows: int = 0
    field_ok: dict[str, int] = field(default_factory=lambda: {k: 0 for k in SCORED})
    exact: int = 0
    exact_ok: int = 0
    exact_flagged: int = 0
    wrong_flagged: int = 0
    wrong_confident: int = 0
    missed: int = 0
    spurious_ok: int = 0
    spurious_flagged: int = 0
    ms: list[int] = field(default_factory=list)

    def pct(self, n: int) -> float:
        return 100.0 * n / self.truth_rows if self.truth_rows else 0.0

    def add_case(self, truth_rows: list[dict[str, Any]], result: ParseResult, ref: ReferenceData, ms: int) -> None:
        self.cases += 1
        self.ms.append(ms)
        self.truth_rows += len(truth_rows)
        self.returned_rows += len(result.rows)
        mapping = align(truth_rows, result.rows)
        for i, truth in enumerate(truth_rows):
            if i not in mapping:
                self.missed += 1
                continue
            row = result.rows[mapping[i]]
            ok = field_correct(truth, row, ref)
            for name in SCORED:
                self.field_ok[name] += ok[name]
            exact = all(ok.values())
            asked = {{"dose_count": "dose", "duration_days": "days"}.get(q, q) for q in row.questions}
            wrong = [name for name, good in ok.items() if not good]
            # needs_check, or every wrong field is one the confirmation flow asks about anyway (missing dose / duration)
            flagged = row.status == "needs_check" or (bool(wrong) and all(name in asked for name in wrong))
            self.exact += exact
            if exact and not flagged:
                self.exact_ok += 1
            elif exact:
                self.exact_flagged += 1
            elif flagged:
                self.wrong_flagged += 1
            else:
                self.wrong_confident += 1
        for j, row in enumerate(result.rows):
            if j not in mapping.values():
                if row.status == "ok":
                    self.spurious_ok += 1
                else:
                    self.spurious_flagged += 1

    @property
    def dangerous(self) -> int:
        return self.wrong_confident + self.spurious_ok


def load_corpus(directory: Path) -> list[dict[str, Any]]:
    cases = []
    for path in sorted(directory.glob("*.json")):
        truth = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(truth, dict) and "medicines" in truth and "file" in truth:
            truth["_path"] = str(directory / truth["file"])
            cases.append(truth)
    return cases


def run_engine_on_case(engine: OcrEngine, parser: RxParser, case: dict[str, Any]) -> tuple[OcrResult, ParseResult, int]:
    data = Path(case["_path"]).read_bytes()
    started = time.perf_counter()
    ocr = engine.read(data)
    result = parser.parse(ocr.lines)
    return ocr, result, int((time.perf_counter() - started) * 1000)


def applicable(engine: OcrEngine, case: dict[str, Any]) -> bool:
    """pdf_text reads a text layer only: it is run on PDFs, and on nothing else."""
    return engine.name != "pdf_text" or str(case["file"]).endswith(".pdf")


__all__ = ["OcrUnavailable", "Tally", "align", "applicable", "field_correct", "load_corpus", "run_engine_on_case"]
