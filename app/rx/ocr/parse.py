"""Deterministic prescription parser: OCR text lines -> medicine rows. No VLM, no LLM, no network.

Everything here is a rule or a lookup in reference data:
  * medicine names: the closed-world matcher over data/drugs.csv (rapidfuzz + metaphone, app.rx.matcher);
  * pattern / food / duration vocabulary: data/shorthand.json and data/lexicon.json (English, Hindi, Hinglish),
    validated with app.schedule.patterns (parse_pattern, parse_food, parse_duration, parse_dose_count);
  * layout: anchored regexes for numbered lines, "Tab./T./Cap." prefixes, a name line followed by the
    instruction line beneath it, header/footer/advice filtering, a few OCR-noise repairs.

Every field carries a confidence = OCR line confidence x how sure the rule or match is. Anything unmatched,
ambiguous or below `threshold` makes the row `needs_check` and keeps the raw text: a value is never guessed,
and a name that is not in drugs.csv is never replaced by its nearest neighbour (candidates are listed only).

`ParseResult.to_response()` returns the same shape as a Document AI extract response
({"result": {"medicines": [...]}, "annotations": {"medicines": [{field: {"confidence": c}}]}}), which is
what app.samples.cards_from_response and so the existing confirmation flow already consume.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from app.refdata.loader import ReferenceData
from app.rx.matcher import BrandMatcher, Match, normalise_brand
from app.rx.ocr.base import Line, group_rows, join_row
from app.schedule.patterns import parse_dose_count, parse_duration, parse_food, parse_pattern

FIELDS = ("brand", "strength", "form", "dose_count", "pattern", "food", "duration_days")
THRESHOLD = 0.70  # a present field below this makes its row needs_check
NOISE_PENALTY = 0.9  # confidence factor when an OCR-noise repair was needed

_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_DASHES = str.maketrans({"–": "-", "—": "-", "−": "-", "‐": "-", "‑": "-", "•": " ", "·": " ", "●": " ", "▪": " "})

# -- line classes -------------------------------------------------------------------------------------------

_HEADER = re.compile(
    r"""(?ix)
    ^\W*(?:patient|name\b|age\b|sex\b|gender|date\b|dr\b|dr\.|doctor|reg\b|reg\.|regd|registration|mbbs|m\.?d\b|
        signature|address|phone|ph\b|ph\.|tel\b|mob\b|mobile|email|e-mail|uhid|weight|wt\b|bp\b|opd\b|diagnosis|dx\b|
        c/o\b|id\b|time\b|rx\W*$|℞|ℝ)
    |\b(?:clinic|hospital|nursing\s+home|polyclinic|pharmacy|diagnostic|medical\s+centre|health\s+centre)\b
    |\b(?:road|rd\.|street|nagar|sector|bengaluru|bangalore|mumbai|delhi|chennai|kolkata|pune|hyderabad|pin\s*code)\b
    |\b\d{6}\b
    |\+?\d[\d\s-]{8,}\d
    |\b(?:reg\.?\s*no|regn|licen[cs]e|kmc|mci|nmc)\b
    |www\.|@
    """
)
_ADVICE_START = re.compile(r"(?i)^\W*(?:advice|instructions?|notes?|follow[\s-]?up|review\s+(?:after|in|on)|next\s+visit|diet|avoid|rest\b|drink\b)")
_PREFIX = re.compile(
    r"""(?ix)^\s*
    (?:(?P<num>\d{1,2}|[lI|])\s*[.)\]:,;]\s*)?
    (?:(?P<form>tablets?|tabs?|capsules?|caps?|syrup|syp|syr|inj|injection|drops?|t|c)\s*[.:]\s*|
       (?P<form2>tablets?|tabs?|capsules?|caps?|syrup|syp|inj)\s+)?
    """
)
_FORM_NAMES = {
    "tab": "tablet", "tabs": "tablet", "tablet": "tablet", "tablets": "tablet", "t": "tablet",
    "cap": "capsule", "caps": "capsule", "capsule": "capsule", "capsules": "capsule", "c": "capsule",
    "syrup": "syrup", "syp": "syrup", "syr": "syrup", "drops": "drops", "drop": "drops",
    "inj": "injection", "injection": "injection",
}  # fmt: skip

_UNIT_WORDS = frozenset({"mg", "mcg", "g", "ml", "iu", "tab", "tabs", "tablet", "tablets", "cap", "caps", "capsule", "capsules", "goli", "गोली", "kaplet"})
_CUE_WORDS = frozenset(
    {"take", "bd", "od", "tds", "qid", "hs", "sos", "bid", "tid", "daily", "after", "before", "twice", "thrice", "once", "at", "for",
     "every", "if", "as", "x", "sig", "morning", "night", "evening", "ac", "pc", "with", "लें", "सुबह", "शाम", "रात", "दिन", "खाने"}
)  # fmt: skip
_BRAND_MAX_TOKENS = 6

_STRENGTH = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(mg|mcg|µg|ug|g|ml|iu)(?![a-z])", re.IGNORECASE)
_NOISY_STRENGTH = re.compile(
    r"(?<![A-Za-z0-9])([0-9OoIl|]*[0-9][0-9OoIl|]*|[Oo0Il|]{2,})\s*(m[gq9]|rn[gq]|mcg|mcq|ml|m1)(?![A-Za-z])"
)
_DIGIT_FIX = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1"})
_UNIT_FIX = {"mq": "mg", "m9": "mg", "rng": "mg", "rnq": "mg", "mcq": "mcg", "m1": "ml"}
_NOISY_POSITIONAL = re.compile(r"(?<![\w.])([0-3OIl|])\s*-\s*([0-3OIl|])\s*-\s*([0-3OIl|])(?:\s*-\s*([0-3OIl|]))?(?![\d.])")
_POSITIONAL = re.compile(r"(?<![\w.])(\d(?:\.5)?(?:\s*-\s*\d(?:\.5)?){2,3})(?![\d.])")
_HOURS = re.compile(r"(?i)\bevery\s+\d+(?:\s*-\s*\d+)?\s*(?:hours?|hrs?|h)\b|\bq\d+h\b")
_DOSE = re.compile(
    r"(?ix)(?<![\w.])(?:take\s+)?(?P<n>\d(?:\.\d)?\s*(?:½|1/2)?|½|[lI|/]|one|two|three|half|ek|do|एक|दो|आधी|आधा)\s*(?:x\s*)?"
    r"(?:tab(?:let)?s?|cap(?:sule)?s?|goli|गोली|pill)s?(?![a-z])"
)
_DOSE_WORDS = {"one": 1, "two": 2, "three": 3, "half": 0.5, "ek": 1, "do": 2, "एक": 1, "दो": 2, "आधी": 0.5, "आधा": 0.5, "½": 0.5}
_NUMBERED_MARK = re.compile(r"(?:(?<=\s)|^)\d{1,2}\s*[.)]\s*(?=[A-Za-z])")
_LEAD_JUNK = re.compile(r"^(?:[^\w\s]{0,2}[A-Za-z]{0,3}[^\w\s]{0,2}\s+)(?=\d{1,2}\s*[.)]\s*[A-Za-z]{3,})")
_FORM_MARK = re.compile(r"(?:(?<=\s)|^)(?:tab|cap|tablet|capsule)\s*\.(?=\s*[A-Za-z])", re.IGNORECASE)


def normalise_text(text: str) -> str:
    out = unicodedata.normalize("NFKC", text).translate(_DEVANAGARI_DIGITS).translate(_DASHES)
    return re.sub(r"[ \t]+", " ", out).strip()


# -- result shapes ------------------------------------------------------------------------------------------


@dataclass
class ParsedField:
    value: Any = None
    confidence: float | None = None
    how: str = ""  # which rule produced it (explainability)


@dataclass
class ParsedRow:
    fields: dict[str, ParsedField]
    status: str  # "ok" | "needs_check"
    reasons: list[str] = field(default_factory=list)  # why the row is needs_check
    questions: list[str] = field(default_factory=list)  # gaps the confirmation flow asks about (not OCR doubt)
    raw: str = ""  # the text of the lines this row was built from
    candidates: tuple[str, ...] = ()  # near matches, listed never chosen
    sound_alike: tuple[str, ...] = ()
    family: str | None = None

    def value(self, name: str) -> Any:
        return self.fields[name].value

    def flow_confidences(self) -> dict[str, float]:
        """Per-field confidence for the confirmation flow: the fields a needs_check reason points at are capped
        below its doubt threshold (0.8), so the flow asks about them instead of reading them out as fact."""
        capped: set[str] = set()
        for reason in self.reasons:
            if reason.startswith("brand_") or reason in ("strength_not_in_list", "strength_missing"):
                capped.add("brand" if reason.startswith("brand_") else "strength")
            elif reason.startswith("pattern_"):
                capped.add("pattern")
            elif reason == "food_conflict":
                capped.add("food")
            elif reason in ("layout_columns", "unreadable_line", "orphan_instruction"):
                capped.update(FIELDS)
        return {
            name: min(self.fields[name].confidence or 0.0, 0.4) if name in capped else (self.fields[name].confidence or 0.0)
            for name in FIELDS
        }

    def as_item(self) -> dict[str, Any]:
        return {name: self.fields[name].value for name in FIELDS}


@dataclass
class ParseResult:
    rows: list[ParsedRow]
    ignored: list[str]
    warnings: list[str] = field(default_factory=list)  # e.g. "numbered lines missing: [1]": a medicine may not have been read

    @property
    def needs_check(self) -> list[ParsedRow]:
        return [row for row in self.rows if row.status == "needs_check"]

    def to_response(self) -> dict[str, Any]:
        return {
            "result": {"medicines": [row.as_item() for row in self.rows]},
            "annotations": {
                "medicines": [{name: {"confidence": c} for name, c in row.flow_confidences().items()} for row in self.rows]
            },
        }


# -- small helpers ------------------------------------------------------------------------------------------


def _find_alias(text: str, aliases: list[str]) -> tuple[str, tuple[int, int]] | None:
    """The longest alias present as whole words in text (case-insensitive), with its span."""
    lowered = text.lower()
    for alias in sorted({a for a in aliases if a.strip()}, key=len, reverse=True):
        pattern = rf"(?<![^\W\d_]){re.escape(alias.lower())}(?![^\W\d_])"
        found = re.search(pattern, lowered)
        if found:
            return alias, found.span()
    return None


def _fix_strength_noise(text: str) -> tuple[str, bool]:
    changed = False

    def repl(match: re.Match[str]) -> str:
        nonlocal changed
        number = match.group(1).translate(_DIGIT_FIX)
        unit = _UNIT_FIX.get(match.group(2).lower(), match.group(2))
        if number != match.group(1) or unit != match.group(2):
            changed = True
        return f"{number} {unit}"

    return _NOISY_STRENGTH.sub(repl, text), changed


def _fix_positional_noise(text: str) -> tuple[str, bool]:
    changed = False

    def repl(match: re.Match[str]) -> str:
        nonlocal changed
        parts = [g for g in match.groups() if g is not None]
        fixed = [p.translate(_DIGIT_FIX) for p in parts]
        if fixed != parts:
            changed = True
        return "-".join(fixed)

    return _NOISY_POSITIONAL.sub(repl, text), changed


_VARIANT_RULES = (("rn", "m"), ("m", "rn"), ("0", "o"), ("1", "l"), ("1", "i"), ("5", "s"), ("8", "b"), ("vv", "w"), ("|", "l"), ("cl", "d"), ("ii", "u"))


def _noise_variants(base: str) -> list[str]:
    out: list[str] = []
    for old, new in _VARIANT_RULES:
        if old in base:
            out.append(base.replace(old, new))
    return out


def _is_alpha_word(token: str) -> bool:
    return sum(ch.isalpha() for ch in token) >= 2


# -- the parser ---------------------------------------------------------------------------------------------


class RxParser:
    def __init__(self, ref: ReferenceData, matcher: BrandMatcher | None = None, *, threshold: float = THRESHOLD) -> None:
        self.ref = ref
        self.matcher = matcher or BrandMatcher(ref)
        self.threshold = threshold
        shorthand = ref.shorthand
        self._pattern_aliases = {
            code: [code, *entry.get("aliases", [])] for code, entry in shorthand.get("patterns", {}).items()
        }
        self._food_aliases: dict[str, list[str]] = {}
        for code, entry in shorthand.get("food", {}).items():
            self._food_aliases.setdefault(code, []).extend([code, *entry.get("aliases", [])])
        for code, words in ref.lexicon.get("food", {}).items():
            self._food_aliases.setdefault(code, []).extend(words)
        units = ref.lexicon.get("duration_units", {})
        self._duration_words = sorted({w.lower() for words in units.values() for w in words}, key=len, reverse=True)
        self._duration_factor = {w.lower(): int(f) for f, words in units.items() for w in words}
        self._ongoing = [*shorthand.get("ongoing", []), *ref.lexicon.get("ongoing", [])]
        self._sos_aliases = self._pattern_aliases.get("SOS", [])

    # ---- public
    def parse(self, lines: list[Line] | list[str]) -> ParseResult:
        items = [line if isinstance(line, Line) else Line(str(line), None, 1.0) for line in lines]
        segments = self._segments(self._layout(items))
        rows: list[ParsedRow] = []
        ignored: list[str] = []
        current: dict[str, Any] | None = None
        in_advice = False
        numbers: list[int] = []

        def close() -> None:
            nonlocal current
            if current is not None:
                rows.append(self._build(current))
                current = None

        for text, conf, split in segments:
            prefix = _PREFIX.match(text)
            explicit = bool(prefix and (prefix.group("form") or prefix.group("form2")))
            if in_advice:
                head = self._head(text, conf, split) if prefix and (prefix.group("num") or explicit) else None
                if head is None or head["match"].tier == "none":
                    ignored.append(text)
                    continue
                in_advice = False
            if _ADVICE_START.match(text) and not explicit:
                close()
                in_advice = True
                ignored.append(text)
                continue
            if _HEADER.search(text) and not explicit:
                close()
                ignored.append(text)
                continue
            head = self._head(text, conf, split)
            if head is not None:
                close()
                current = head
                if prefix and prefix.group("num") and prefix.group("num").isdigit():
                    numbers.append(int(prefix.group("num")))
                continue
            if current is not None and self._is_instruction(text):
                if self._cues(text) & self._cues(" ".join([current["tail"], *[t for t, _ in current["cont"]]])):
                    # it repeats a field the row already has: it belongs to another medicine whose name was not read
                    close()
                    rows.append(self._orphan(text, conf, "orphan_instruction"))
                else:
                    current["cont"].append((text, conf))
                continue
            if current is not None:
                close()
            if _STRENGTH.search(text) or _NOISY_STRENGTH.search(text):
                # looks like a medicine (a strength with a unit) but is not a readable line: surfaced, never dropped
                rows.append(self._orphan(text, conf, "unreadable_line"))
            elif self._is_instruction(text):
                rows.append(self._orphan(text, conf, "orphan_instruction"))
            else:
                ignored.append(text)
        close()
        warnings: list[str] = []
        if numbers:
            missing = sorted(set(range(1, max(numbers) + 1)) - set(numbers))
            if missing:
                warnings.append(f"numbered lines missing: {missing}")
        return ParseResult(rows, ignored, warnings)

    def _cues(self, text: str) -> set[str]:
        fixed, _ = _fix_positional_noise(text)
        found: set[str] = set()
        if _POSITIONAL.search(fixed) or self._pattern_alias(fixed) or _HOURS.search(fixed):
            found.add("pattern")
        if self._food(fixed)[0]:
            found.add("food")
        if self._duration(fixed)[0] is not None:
            found.add("duration")
        if _DOSE.search(fixed):
            found.add("dose")
        return found

    def _orphan(self, text: str, conf: float, reason: str) -> ParsedRow:
        fields = {name: ParsedField() for name in FIELDS}
        fixed, _ = _fix_strength_noise(text)
        found = _STRENGTH.search(fixed)
        if found:
            fields["strength"] = ParsedField(f"{found.group(1)} {found.group(2).lower()}", conf * 0.5, "strength seen on an unreadable line")
        fields["brand"] = ParsedField(text, 0.0, "raw line")
        return ParsedRow(fields, "needs_check", [reason], raw=text)

    # ---- layout: runs -> rows, or columns when two medicines start on one visual row
    def _layout(self, items: list[Line]) -> list[Line]:
        boxed = [line for line in items if line.bbox is not None]
        if not boxed or len(boxed) < 0.8 * len(items):
            return items
        rows = group_rows(boxed)
        head_like = re.compile(r"^\W{0,3}(?:\d{1,2}\s*[.)]|(?:tab|cap|tablet|capsule)\s*\.)", re.IGNORECASE)

        def heads(row: list[Line]) -> list[Line]:
            return [run for run in row if head_like.match(normalise_text(run.text))]

        multi = [row for row in rows if len(heads(row)) >= 2]
        if not multi:
            return [join_row(row) for row in rows]
        first = multi[0]
        starts = sorted(run.bbox[0] for run in heads(first))  # type: ignore[index]
        top = min(run.bbox[1] for run in first)  # type: ignore[index]
        width = max(line.bbox[2] for line in boxed)  # type: ignore[index]
        tolerance = 0.04 * width
        out = [join_row(row) for row in rows if max(run.bbox[3] for run in row) < top]  # type: ignore[index]
        columns: list[list[Line]] = [[] for _ in starts]
        for row in rows:
            if max(run.bbox[3] for run in row) < top:  # type: ignore[index]
                continue
            for run in row:
                index = max((i for i, start in enumerate(starts) if start <= run.bbox[0] + tolerance), default=0)  # type: ignore[index]
                columns[index].append(run)
        for column in columns:
            out.extend(column)
        return out

    # ---- segmentation: one segment per medicine-ish line; a text-only line with two medicines is split and marked
    def _segments(self, items: list[Line]) -> list[tuple[str, float, bool]]:
        out: list[tuple[str, float, bool]] = []
        for item in items:
            text = normalise_text(item.text)
            text = _LEAD_JUNK.sub("", text, count=1)
            if not text:
                continue
            parts = [text]
            for splitter in (_NUMBERED_MARK, _FORM_MARK):
                marks = [m.start() for m in splitter.finditer(text)]
                if len(marks) >= 2:  # two medicines on one visual row (a two-column page): split before the 2nd, 3rd ...
                    cuts = [0, *marks[1:], len(text)]
                    parts = [text[a:b] for a, b in zip(cuts, cuts[1:])]
                    break
            out.extend((part.strip(), item.conf, len(parts) > 1) for part in parts if part.strip())
        return out

    # ---- head line (a medicine name)
    def _head(self, text: str, conf: float, split: bool = False) -> dict[str, Any] | None:
        prefix = _PREFIX.match(text)
        assert prefix is not None
        form_word = (prefix.group("form") or prefix.group("form2") or "").lower().rstrip(".")
        numbered = prefix.group("num") is not None
        rest = text[prefix.end():].strip()
        explicit = numbered or bool(form_word)
        # A bare leading "1" / "l" is only a list number when a dot or bracket followed (the regex says so).
        tokens = rest.split()
        brand_tokens: list[str] = []
        index = 0
        while index < len(tokens) and len(brand_tokens) < _BRAND_MAX_TOKENS:
            token = tokens[index]
            low = token.lower().strip(".,;:()")
            if token in {"-", "–", "—", "|"} or token.startswith("("):
                break
            if low in _CUE_WORDS or low in _UNIT_WORDS or re.match(r"[0-3OIl|]-[0-3OIl|]-[0-3OIl|]", token):
                break
            if re.fullmatch(r"\d+(?:\.\d+)?", token):
                nxt = tokens[index + 1].lower().strip(".,;:()") if index + 1 < len(tokens) else ""
                if nxt in _UNIT_WORDS or not brand_tokens:
                    break
                if re.fullmatch(r"\d", token) and (nxt in _CUE_WORDS or _POSITIONAL.fullmatch(nxt)):
                    break  # one digit before a schedule word is a count, not part of the name
            elif re.fullmatch(r"[\d.]*[A-Za-z]+[\d.]*|[A-Za-z]+-[A-Za-z]+|[A-Za-z0-9]+", token) is None and not _is_alpha_word(token):
                break
            if re.fullmatch(r"[0-9OoIl|]+", token) and re.fullmatch(r"[0-9OoIl|]+", (tokens[index + 1] if index + 1 < len(tokens) else "")) is None:
                nxt = tokens[index + 1].lower() if index + 1 < len(tokens) else ""
                if nxt.strip(".,;:()") in {"mg", "mq", "m9", "rng", "mcg", "ml"}:
                    break  # a noisy strength such as 5OO mg
            brand_tokens.append(token.strip(",;:"))
            index += 1
        brand_text = " ".join(brand_tokens).strip()
        if not brand_text or sum(ch.isalpha() for ch in brand_text) < 3:
            return None
        tail = " ".join(tokens[index:])
        match = self.matcher.match(brand_text, None)
        noise = False
        query = brand_text
        if match.tier != "exact":
            base = normalise_brand(brand_text)[0]
            numbers = " ".join(normalise_brand(brand_text)[1])
            for variant in _noise_variants(base):
                try_match = self.matcher.match(f"{variant} {numbers}".strip(), None)
                if try_match.tier == "exact":
                    match, noise, query = try_match, True, f"{variant} {numbers}".strip()
                    break
        if not explicit:
            # Without Tab./number the line must be a known or near-known name that also carries a medicine cue.
            has_cue = bool(_STRENGTH.search(rest) or _NOISY_STRENGTH.search(rest) or self._has_schedule_cue(tail))
            if match.tier == "none" or not has_cue:
                return None
        else:
            has_cue = bool(_STRENGTH.search(rest) or _NOISY_STRENGTH.search(rest) or self._has_schedule_cue(tail) or form_word)
            if match.tier == "none" and not has_cue:
                return None
        return {
            "text": text, "rest": rest, "tail": tail, "brand_text": brand_text, "conf": conf, "form_word": form_word,
            "match": match, "noise": noise, "query": query, "split": split, "cont": [],
        }  # fmt: skip

    def _has_schedule_cue(self, text: str) -> bool:
        fixed, _ = _fix_positional_noise(text)
        return bool(
            _POSITIONAL.search(fixed)
            or self._pattern_alias(fixed)
            or self._food(fixed)[0]
            or self._duration(fixed)[0] is not None
            or _DOSE.search(fixed)
            or _HOURS.search(fixed)
        )

    def _is_instruction(self, text: str) -> bool:
        return self._has_schedule_cue(text)

    # ---- field extractors (each returns value, how)
    def _pattern_alias(self, text: str) -> tuple[str, str] | None:
        found: tuple[str, tuple[int, int]] | None = None
        best_code = ""
        for code, aliases in self._pattern_aliases.items():
            hit = _find_alias(text, aliases)
            if hit and (found is None or len(hit[0]) > len(found[0])):
                found, best_code = hit, code
        return (found[0], best_code) if found else None

    def _food(self, text: str) -> tuple[str | None, str]:
        hits: dict[str, str] = {}
        for code, aliases in self._food_aliases.items():
            hit = _find_alias(text, aliases)
            if hit:
                hits[code] = hit[0]
        if len(hits) == 1:
            code = next(iter(hits))
            return code, hits[code]
        if len(hits) > 1:
            return "conflict", "/".join(hits.values())
        return None, ""

    def _duration(self, text: str) -> tuple[int | str | None, str]:
        ongoing = _find_alias(text, self._ongoing)
        words = "|".join(re.escape(w) for w in self._duration_words)
        found = re.search(rf"(?i)(?:x|×|for|\bfor)?\s*(\d{{1,3}})\s*(days?|d|wks?|weeks?|w|{words})(?![a-z])", text)
        if found and not re.search(r"(?i)hours?|hrs?", text[found.start(): found.end() + 6]):
            unit = found.group(2).lower()
            factor = 1 if unit.startswith("d") else 7 if unit.startswith("w") else self._duration_factor.get(unit, 1)
            days = int(found.group(1)) * factor
            value = parse_duration(days, self.ref.shorthand)
            if value is not None:
                return value, found.group(0).strip()
        if ongoing:
            return "ongoing", ongoing[0]
        return None, ""

    def _dose(self, text: str) -> tuple[float | None, str, bool]:
        found = _DOSE.search(text)
        if not found:
            return None, "", False
        raw = found.group("n").strip()
        noisy = raw in ("l", "I", "|", "/")
        number: Any = 1 if noisy else _DOSE_WORDS.get(raw.lower(), raw)
        value = parse_dose_count(number if not isinstance(number, str) else number.replace(" ", ""))
        return value, found.group(0).strip(), noisy

    # ---- build one row
    def _build(self, cur: dict[str, Any]) -> ParsedRow:
        match: Match = cur["match"]
        head_conf: float = cur["conf"]
        texts = [(cur["tail"], head_conf), *cur["cont"]]
        raw = " / ".join([cur["text"], *[t for t, _ in cur["cont"]]])
        reasons: list[str] = []
        questions: list[str] = []
        fields: dict[str, ParsedField] = {name: ParsedField() for name in FIELDS}
        noise_penalty = NOISE_PENALTY if cur["noise"] else 1.0

        # strength: first look at the head line (name + strength), then continuation lines
        strength_value, strength_conf, strength_how = None, None, ""
        search_texts = [(cur["rest"], head_conf)] + list(cur["cont"])
        for text, conf in search_texts:
            fixed, noisy = _fix_strength_noise(text)
            parts = list(_STRENGTH.finditer(fixed))
            if parts:
                chain = [f"{p.group(1)} {p.group(2).lower()}" for p in parts[:3]]
                # keep a "+" combination only when the written text joins them with "+"
                joined = re.search(rf"{re.escape(parts[0].group(0))}\s*\+\s*{re.escape(parts[1].group(0))}", fixed) if len(parts) > 1 else None
                strength_value = " + ".join(chain[:2]) if joined else chain[0]
                strength_conf = conf * (NOISE_PENALTY if noisy else 1.0)
                strength_how = "written with unit" + (" (OCR-noise repaired)" if noisy else "")
                break
        match = self.matcher.match(cur["query"], strength_value)  # the written strength picks the row of a family
        if cur["noise"] and match.tier != "exact":
            match = cur["match"]
        # brand
        if match.tier == "exact":
            score = match.score / 100.0
            fields["brand"] = ParsedField(match.label, head_conf * score * noise_penalty, "exact match in drugs.csv" + (" after OCR-noise repair" if cur["noise"] else ""))
        else:
            score = match.score / 100.0
            fields["brand"] = ParsedField(cur["brand_text"], head_conf * score * (0.6 if match.tier == "near" else 0.3), f"{match.tier} match: raw text kept")
            reasons.append("brand_not_matched" if match.tier == "none" else "brand_near_match")

        written_numbers = set(normalise_brand(cur["brand_text"])[1])
        if strength_value is None and match.tier == "exact":
            hit = [row for row in match.rows if self.matcher.strength_label(row) in written_numbers]
            if len(hit) == 1 and written_numbers:
                first = _STRENGTH.search(hit[0].strength)
                strength_value = f"{first.group(1)} {first.group(2).lower()}" if first else hit[0].strength
                strength_conf = head_conf * 0.9 * noise_penalty
                strength_how = "number in the name, unit from drugs.csv"
            elif written_numbers and not hit and len(match.rows) > 1:
                strength_value = sorted(written_numbers)[0]  # written, but no row of this family has it: kept raw
                strength_conf = head_conf * 0.5
                strength_how = "number in the name that no drugs.csv row has"
        if strength_value is not None:
            fields["strength"] = ParsedField(strength_value, strength_conf, strength_how)
            if match.tier == "exact":
                known = {float(n) for row in match.rows for t in (row.brand, row.strength) for n in normalise_brand(t)[1]}
                written = {float(n) for n in normalise_brand(strength_value)[1]}
                if written and not written <= known:
                    reasons.append("strength_not_in_list")
        elif match.tier == "exact" and match.drug is None and len(match.rows) > 1:
            reasons.append("strength_missing")
        if match.tier == "exact" and match.sound_alike:
            reasons.append("sound_alike")

        if cur["split"]:
            # two medicines shared one text line and nothing says which instruction belongs to which: never guessed
            reasons.append("layout_columns")

        # form
        if cur["form_word"]:
            form = _FORM_NAMES.get(cur["form_word"])
            if form:
                fields["form"] = ParsedField(form, head_conf, "Tab./Cap. prefix")

        # pattern (head tail first, then continuation lines)
        pattern_done = False
        for text, conf in texts:
            fixed, noisy = _fix_positional_noise(text)
            factor = NOISE_PENALTY if noisy else 1.0
            positional = _POSITIONAL.search(fixed)
            sos = _find_alias(fixed, self._sos_aliases)
            hours = _HOURS.search(fixed)
            value, how, c = None, "", 1.0
            if sos:
                value, how = _with_context(fixed, sos[0].removesuffix(" for")), "as-needed alias"
            elif hours:
                value, how = hours.group(0), "hour gap (not a meal pattern)"
            elif positional:
                value, how = re.sub(r"\s+", "", positional.group(1)), "positional code"
            else:
                alias = self._pattern_alias(fixed)
                if alias:
                    value, how, c = alias[0], "named pattern alias", 0.95
            if value is not None:
                status = parse_pattern(value, self.ref.shorthand)
                fields["pattern"] = ParsedField(value, conf * factor * c, how)
                if status.status not in ("ok", "sos"):
                    reasons.append(f"pattern_{status.reason or status.status}")
                pattern_done = True
                break
        if not pattern_done:
            reasons.append("pattern_missing")

        # food, duration, dose
        for text, conf in texts:
            food, how = self._food(text)
            if food == "conflict":
                fields["food"] = ParsedField(None, 0.0, f"conflicting food words: {how}")
                reasons.append("food_conflict")
                break
            if food:
                if parse_food(food, self.ref.shorthand) == food:
                    fields["food"] = ParsedField(food, conf * 0.95, f"food alias '{how}'")
                break
        for text, conf in texts:
            days, how = self._duration(text)
            if days is not None:
                fields["duration_days"] = ParsedField(days, conf * 0.95, f"duration '{how}'")
                break
        if fields["duration_days"].value is None:
            questions.append("duration_days")  # the flow asks a missing duration; nothing is assumed
        for text, conf in texts:
            count, how, noisy = self._dose(text)
            if count is not None:
                fields["dose_count"] = ParsedField(count, conf * 0.95 * (NOISE_PENALTY if noisy else 1.0), f"dose '{how}'" + (" (I read as 1)" if noisy else ""))
                break

        # a letter pattern needs a dose count; the flow asks, here it is only noted
        pattern = fields["pattern"].value
        if pattern is not None and fields["dose_count"].value is None:
            parsed = parse_pattern(str(pattern), self.ref.shorthand)
            if parsed.status == "ok" and any(count is None for _meal, count in parsed.slots):
                questions.append("dose_count")  # tablets per dose is not written: the confirmation flow asks, nothing is assumed

        low = [name for name in FIELDS if fields[name].value is not None and (fields[name].confidence or 0.0) < self.threshold]
        reasons.extend(f"low_confidence:{name}" for name in low)
        # one ordered set of reasons
        reasons = list(dict.fromkeys(reasons))
        status = "needs_check" if reasons else "ok"
        return ParsedRow(
            fields=fields,
            status=status,
            reasons=reasons,
            questions=questions,
            raw=raw,
            candidates=tuple(match.candidates),
            sound_alike=tuple(match.sound_alike),
            family=match.family,
        )


def _with_context(text: str, alias: str) -> str:
    """The as-needed phrase with an hour gap if one sits next to it ("every 6-8 hours as needed")."""
    hours = _HOURS.search(text)
    return f"{hours.group(0)} {alias}" if hours else alias


def parse_lines(lines: list[Line] | list[str], ref: ReferenceData, matcher: BrandMatcher | None = None) -> ParseResult:
    return RxParser(ref, matcher).parse(lines)
