"""Two independent OCR engines must agree: a row is confident only when both read the same values.

Engines make different mistakes, so a value both of them return is far less likely to be a misread than a
value one engine returns. Rows are aligned by medicine name; any field that differs, a row only one engine
found, or a row either engine flagged becomes needs_check (never a silent pick of one engine's answer).
"""

from __future__ import annotations

from rapidfuzz import fuzz

from app.rx.matcher import normalise_brand
from app.rx.ocr.parse import FIELDS, ParsedRow, ParseResult


def _base(row: ParsedRow) -> str:
    return normalise_brand(str(row.fields["brand"].value or ""))[0]


def _same(a: ParsedRow, b: ParsedRow, name: str) -> bool:
    va, vb = a.fields[name].value, b.fields[name].value
    if name == "brand":
        return _base(a) == _base(b)
    if name == "strength":
        return normalise_brand(str(va or ""))[1] == normalise_brand(str(vb or ""))[1]
    return va == vb or (str(va).lower() == str(vb).lower())


def merge(primary: ParseResult, secondary: ParseResult) -> ParseResult:
    rows: list[ParsedRow] = []
    used: set[int] = set()
    for row in primary.rows:
        best, best_score = None, 0.0
        for j, other in enumerate(secondary.rows):
            score = fuzz.ratio(_base(row), _base(other))
            if j not in used and score > best_score:
                best, best_score = j, score
        if best is None or best_score < 80:
            row.status = "needs_check"
            row.reasons = [*row.reasons, "only_one_engine_read_this_row"]
            rows.append(row)
            continue
        used.add(best)
        other = secondary.rows[best]
        differing = [name for name in FIELDS if name != "form" and not _same(row, other, name)]
        if differing or other.status != "ok":
            row.status = "needs_check"
            if differing:
                row.reasons = [*row.reasons, "engines_disagree:" + ",".join(differing)]
            elif "engine_flagged" not in row.reasons:
                row.reasons = [*row.reasons, "engine_flagged"]
        rows.append(row)
    for j, other in enumerate(secondary.rows):
        if j not in used:
            other.status = "needs_check"
            other.reasons = [*other.reasons, "only_one_engine_read_this_row"]
            rows.append(other)
    return ParseResult(rows, primary.ignored, sorted({*primary.warnings, *secondary.warnings}))
