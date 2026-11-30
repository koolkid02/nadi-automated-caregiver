"""Remove personal identifiers before any text reaches an external LLM (SAFE-02, D-13, threats T-02-22, T-02-24).

`Scrubber.scrub` works in this order, and each step is a fixed rule, never a model:

1. Normalise: NFKC, and every Unicode decimal digit (Devanagari, Arabic-Indic, ...) to ASCII, so a number said
   in Hindi digits cannot slip past a pattern written for 0-9.
2. Presidio with the no-op NLP engine (no spaCy model, nothing downloaded): IN_AADHAAR (checksum plus any 12-digit
   pattern), IN_PAN, a custom IN_ABHA (14-digit number and name@abdm address) and a custom IN_MOBILE (bare 10-digit,
   spaced or with +91). Each found span becomes <AADHAAR>, <PAN>, <ABHA> or <MOBILE>.
3. The strings the caller says must not leave the app (the patient's and caregiver's names and both stored phone
   numbers) are replaced directly. A phone number is matched digits-only; a name is replaced whole and token by token
   (3+ characters), as a plain case-insensitive substring so Devanagari names work (a word boundary is unreliable
   around combining marks).
4. Fail closed: separators between digit groups (space, . , / - and the dash and bracket look-alikes) are removed
   for the check only, and if a run of 8 or more digits is then there, the result is `refused` and the caller must
   not send it. "98765.43210", "1234 5678 9012" and "0987 6543 2109" are refused (or removed by a pattern), never sent.

Known limit, stated honestly: an identifier spoken as number words ("nine eight seven six ...") is not detected.
The mitigations are the closed response schema (the model can only return an operation and a value for one
medicine), the fail-closed digit rule, and sending only the one correction utterance plus the canonical medicine name.

Nothing here logs the text, the redact list or what was found beyond the entity names.
"""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer, RecognizerRegistry
from presidio_analyzer.nlp_engine import NoOpNlpEngine
from presidio_analyzer.predefined_recognizers import InAadhaarRecognizer, InPanRecognizer

from app.providers.base import LLMProvider, ProviderUnavailable

__all__ = ["Scrubber", "ScrubResult", "ScrubbedLLM", "build_analyzer"]

SCORE_THRESHOLD = 0.05  # InPanRecognizer scores only 0.1 on a bare PAN
ENTITIES = ("IN_AADHAAR", "IN_PAN", "IN_ABHA", "IN_MOBILE")
_PLACEHOLDER = {"IN_AADHAAR": "<AADHAAR>", "IN_PAN": "<PAN>", "IN_ABHA": "<ABHA>", "IN_MOBILE": "<MOBILE>"}
_LABEL = {"IN_AADHAAR": "aadhaar", "IN_PAN": "pan", "IN_ABHA": "abha", "IN_MOBILE": "mobile"}
_DIGIT_RUN = re.compile(r"\d{8,}")
# What may sit between the digit groups of an identifier: spaces, . , / - _ (), the Unicode dashes (WR-03).
_SEP = r"[\s.,/_()\u2010-\u2015\u2212-]"
_BETWEEN_DIGITS = re.compile(rf"(?<=\d){_SEP}+(?=\d)")
_MIN_PHONE_DIGITS = 7
_MIN_NAME_TOKEN = 3


def build_analyzer() -> AnalyzerEngine:
    """The Presidio analyzer: India recognizers (disabled by default in Presidio) added by hand, no spaCy model."""
    registry = RecognizerRegistry(supported_languages=["en"])
    registry.add_recognizer(InAadhaarRecognizer(supported_language="en"))  # checksum, score 1.0
    registry.add_recognizer(InPanRecognizer(supported_language="en"))  # base score only 0.1
    registry.add_recognizer(
        PatternRecognizer(  # no checksum: a made-up 12-digit number is still removed
            supported_entity="IN_AADHAAR",
            supported_language="en",
            patterns=[Pattern("any12", rf"(?<!\d)[2-9]\d{{3}}{_SEP}?\d{{4}}{_SEP}?\d{{4}}(?!\d)", 0.5)],
        )
    )
    registry.add_recognizer(
        PatternRecognizer(
            supported_entity="IN_ABHA",
            supported_language="en",
            patterns=[
                Pattern("abha14", rf"\b\d{{2}}{_SEP}?\d{{4}}{_SEP}?\d{{4}}{_SEP}?\d{{4}}\b", 0.85),
                Pattern("abha_addr", r"\b[\w.]+@(?:abdm|sbx)\b", 0.8),
            ],
            context=["abha", "health id", "ayushman"],
        )
    )
    registry.add_recognizer(
        PatternRecognizer(
            supported_entity="IN_MOBILE",
            supported_language="en",
            # 10 digits starting 6-9, with a +91 or 0 prefix and any single separator between digits.
            patterns=[Pattern("in_mobile", rf"(?<!\d)(?:\+?91{_SEP}?|0)?[6-9](?:{_SEP}?\d){{9}}(?!\d)", 0.6)],
        )
    )
    engine = NoOpNlpEngine(models=[{"lang_code": "en", "model_name": "none"}])
    engine.load()
    return AnalyzerEngine(registry=registry, nlp_engine=engine, supported_languages=["en"])


@lru_cache(maxsize=1)
def _analyzer() -> AnalyzerEngine:
    return build_analyzer()


def _digit_run_left(text: str) -> bool:
    """True when 8 or more digits are in a row once the separators between digit groups are ignored (fail closed)."""
    return _DIGIT_RUN.search(_BETWEEN_DIGITS.sub("", text)) is not None


def _ascii_digits(text: str) -> str:
    """NFKC, then every decimal digit of any script to its ASCII digit."""
    text = unicodedata.normalize("NFKC", text)
    return "".join(str(unicodedata.decimal(ch)) if ch.isdecimal() else ch for ch in text)


@dataclass(frozen=True)
class ScrubResult:
    """The scrubbed text, which kinds of identifier were removed (names only, never values) and whether to refuse."""

    text: str
    found: tuple[str, ...]
    refused: bool


def _merge(spans: list[tuple[int, int, str]]) -> list[tuple[int, int, str]]:
    """Overlapping spans become one; the entity of the span that starts first (then the longer) names it."""
    merged: list[tuple[int, int, str]] = []
    for start, end, entity in sorted(spans, key=lambda s: (s[0], -(s[1] - s[0]))):
        if merged and start < merged[-1][1]:
            last = merged[-1]
            merged[-1] = (last[0], max(last[1], end), last[2])
        else:
            merged.append((start, end, entity))
    return merged


def _phone_digits(value: str) -> str | None:
    """The 10 digits of a stored phone number (+91 and 0 prefixes dropped), or None when `value` is not a phone number."""
    digits = re.sub(r"\D", "", value)
    if len(digits) < _MIN_PHONE_DIGITS:
        return None
    if len(digits) > 10 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) > 10 and digits.startswith("0"):
        digits = digits[1:]
    return digits


class Scrubber:
    """Strips identifiers from one utterance (see the module docstring for the order)."""

    def __init__(self, analyzer: AnalyzerEngine | None = None) -> None:
        self._analyzer_override = analyzer

    def _engine(self) -> AnalyzerEngine:
        return self._analyzer_override or _analyzer()

    def scrub(self, text: str, *, redact: Sequence[str] = ()) -> ScrubResult:
        text = _ascii_digits(text)
        found: list[str] = []

        results = self._engine().analyze(
            text=text, language="en", entities=list(ENTITIES), score_threshold=SCORE_THRESHOLD
        )
        spans = [(r.start, r.end, r.entity_type) for r in results]
        for start, end, entity in reversed(_merge(spans)):
            text = text[:start] + _PLACEHOLDER[entity] + text[end:]
            found.append(_LABEL[entity])

        for value in redact:
            text = self._redact(text, _ascii_digits(str(value or "")).strip(), found)

        refused = _digit_run_left(text)
        return ScrubResult(text=text, found=tuple(dict.fromkeys(found)), refused=refused)

    @staticmethod
    def _redact(text: str, value: str, found: list[str]) -> str:
        if not value:
            return text
        digits = _phone_digits(value)
        if digits is not None:
            separated = f"{_SEP}?".join(digits)
            pattern = re.compile(rf"(?<!\d)(?:\+?91[\s-]?|0)?{separated}(?!\d)")
            text, count = pattern.subn("<MOBILE>", text)
            if count:
                found.append("phone")
            return text
        before = text
        tokens = [value, *(t for t in re.split(r"\s+", value) if len(t) >= _MIN_NAME_TOKEN)]
        for token in tokens:
            flexible = r"\s+".join(re.escape(part) for part in token.split())
            text = re.sub(flexible, "<NAME>", text, flags=re.IGNORECASE)
        if text != before:
            found.append("name")
        return text


class ScrubbedLLM:
    """The only LLM the app ever holds when a key is present: scrub first, refuse if digits remain, then ask.

    `name` and `live` come from the wrapped provider. The system prompt is a fixed constant owned by the caller and
    carries no user data, so only `text` is scrubbed.
    """

    def __init__(self, inner: LLMProvider, scrubber: Scrubber | None = None) -> None:
        self.inner = inner
        self._scrubber = scrubber or Scrubber()
        self.name = f"scrubbed:{inner.name}"
        self.live = inner.live

    async def classify_json(
        self,
        *,
        system: str,
        text: str,
        schema: dict[str, Any],
        redact: Sequence[str] = (),
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        result = self._scrubber.scrub(text, redact=redact)
        if result.refused:
            raise ProviderUnavailable("refused: digits remain after scrubbing")
        if max_tokens is None:  # an inner provider without the keyword keeps working for every existing caller
            return await self.inner.classify_json(system=system, text=result.text, schema=schema)
        return await self.inner.classify_json(system=system, text=result.text, schema=schema, max_tokens=max_tokens)
